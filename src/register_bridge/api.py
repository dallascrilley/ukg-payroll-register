"""FastAPI operator workbench API for the UKG <-> Toast reconciliation bridge."""

from __future__ import annotations

import csv
import io
import json
import os
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from register_bridge.models import (
    AuditTrail,
    BorrowedLaborAllocation,
    EmployeeCrosswalk,
    IngestionBatch,
    JobCodeCrosswalk,
    ReconciliationException,
    Store,
    ToastDailySale,
    ToastPunch,
    UkgEmployee,
    UkgPayrollLine,
    init_warehouse_db,
)
from register_bridge.reconcile import apply_crosswalk_override, update_exception_status

TWO_PLACES = Decimal("0.01")


def _money(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


class OverviewResponse(BaseModel):
    store_count: int
    concept_count: int
    employee_count: int
    toast_punch_count: int
    ukg_payroll_line_count: int
    periods: list[str]
    concepts: list[str]
    total_net_sales: float
    total_ukg_paid_labor: float
    total_toast_worked_labor: float
    ukg_vs_toast_variance: float
    blended_labor_pct: float
    borrowed_labor_gross: float
    borrowed_labor_net_check: float
    open_exceptions: int
    exceptions_by_severity: dict[str, int]
    exceptions_by_category: dict[str, int]
    crosswalk_tiers: dict[str, int]
    unmapped_job_codes: int


class StoreLaborRow(BaseModel):
    store_code: str
    store_name: str
    concept_name: str
    region: str
    target_labor_pct: float
    net_sales: float
    ukg_paid_labor: float
    toast_worked_labor: float
    borrowed_labor_net: float
    adjusted_labor: float
    ukg_vs_toast_variance: float
    labor_pct: float
    variance_to_target_pct: float
    worked_hours: float
    open_exceptions: int


class DailyLaborPoint(BaseModel):
    business_date: str
    period_end: str
    store_code: str
    concept_name: str
    net_sales: float
    toast_worked_labor: float
    borrowed_labor_net: float
    adjusted_labor: float
    labor_pct: float
    target_labor_pct: float


class StoreLaborResponse(BaseModel):
    stores: list[StoreLaborRow]
    daily: list[DailyLaborPoint]


class ExceptionRecord(BaseModel):
    exception_id: str
    period_end: str
    store_code: str
    concept_name: str
    category: str
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    status: Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"]
    ukg_employee_id: str | None
    toast_employee_guid: str | None
    toast_punch_id: str | None
    metric_variance: float
    dollar_impact: float
    summary: str
    details: dict[str, object]
    resolved_by: str | None
    resolution_note: str | None
    updated_at: str


class ExceptionTriageRequest(BaseModel):
    status: Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"]
    resolution_note: str | None = None
    actor: str = Field(default="operator", min_length=1, max_length=64)


class EmployeeCrosswalkRecord(BaseModel):
    toast_employee_guid: str
    ukg_employee_id: str | None
    ukg_employee_name: str | None
    home_store_code: str | None
    observed_name: str
    observed_email: str | None
    observed_payroll_id: str | None
    observed_store_code: str
    match_method: str
    confidence_tier: Literal["OVERRIDE", "HIGH", "MEDIUM", "LOW", "UNMAPPED"]
    confidence_score: float
    status: str
    resolved_by: str
    notes: str | None


class JobCodeCrosswalkRecord(BaseModel):
    toast_job_code: str
    ukg_job_code: str | None
    job_title: str
    department: str
    match_method: str
    is_mapped: bool


class UkgEmployeeOption(BaseModel):
    ukg_employee_id: str
    full_name: str
    home_store_code: str
    job_code: str
    status: str


class CrosswalkResponse(BaseModel):
    employees: list[EmployeeCrosswalkRecord]
    job_codes: list[JobCodeCrosswalkRecord]
    ukg_employee_options: list[UkgEmployeeOption]
    ukg_job_code_options: list[str]


class CrosswalkOverrideRequest(BaseModel):
    entity_type: Literal["employee", "job_code"]
    source_key: str = Field(min_length=1, max_length=64)
    target_key: str = Field(min_length=1, max_length=64)
    reason: str = Field(default="Operator crosswalk override", min_length=1, max_length=300)
    actor: str = Field(default="operator", min_length=1, max_length=64)


class CrosswalkOverrideResponse(BaseModel):
    applied: bool
    entity_type: str
    source_key: str
    target_key: str
    open_exceptions: int
    crosswalk_tiers: dict[str, int]
    unmapped_job_codes: int


class AllocationRecord(BaseModel):
    allocation_id: str
    journal_group_id: str
    period_end: str
    business_date: str
    ukg_employee_id: str
    home_store_code: str
    work_store_code: str
    entry_side: Literal["DEBIT", "CREDIT"]
    store_code: str
    signed_hours: float
    signed_amount: float
    rate_used: float


class AllocationsResponse(BaseModel):
    total_legs: int
    gross_transfer: float
    net_sum: float
    is_zero_sum: bool
    allocations: list[AllocationRecord]


class BatchRecord(BaseModel):
    batch_id: str
    source_system: str
    source_type: str
    file_name: str
    content_hash: str
    status: str
    created_count: int
    updated_count: int
    unchanged_count: int
    quarantined_count: int
    loaded_at: str


class AuditRecord(BaseModel):
    id: int
    event_type: str
    entity_type: str
    entity_key: str
    actor: str
    before_json: str | None
    after_json: str | None
    reason: str | None
    created_at: str


def _serialize_exception(row: ReconciliationException) -> ExceptionRecord:
    severity = row.severity if row.severity in ("CRITICAL", "HIGH", "MEDIUM", "LOW") else "MEDIUM"
    status = row.status if row.status in ("OPEN", "ACKNOWLEDGED", "RESOLVED") else "OPEN"
    return ExceptionRecord(
        exception_id=row.exception_id,
        period_end=row.period_end,
        store_code=row.store_code,
        concept_name=row.concept_name,
        category=row.category,
        severity=severity,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        ukg_employee_id=row.ukg_employee_id,
        toast_employee_guid=row.toast_employee_guid,
        toast_punch_id=row.toast_punch_id,
        metric_variance=float(row.metric_variance),
        dollar_impact=float(row.dollar_impact),
        summary=row.summary,
        details=json.loads(row.details_json),
        resolved_by=row.resolved_by,
        resolution_note=row.resolution_note,
        updated_at=row.updated_at.isoformat(),
    )


def create_app(db_url_or_path: Path | str | None = None) -> FastAPI:
    """Build and configure the FastAPI operator application."""
    target_db = db_url_or_path or os.environ.get("UKG_BRIDGE_DB", "/tmp/ukg_demo.sqlite")
    _engine, session_factory = init_warehouse_db(target_db)

    app = FastAPI(
        title="UKG <-> Toast HR & Labor Reconciliation Bridge",
        version="0.2.0",
        description="Synthetic multi-store hospitality payroll & labor reconciliation API.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3001",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def get_session() -> Session:
        return session_factory()

    app.state.session_factory = session_factory

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "database": str(target_db)}

    @app.get("/api/overview", response_model=OverviewResponse)
    def get_overview(
        concept: str | None = Query(default=None),
        period_end: str | None = Query(default=None),
    ) -> OverviewResponse:
        with get_session() as session:
            stores = list(session.execute(select(Store)).scalars().all())
            all_concepts = sorted({s.concept_name for s in stores})
            filtered_store_codes = {
                s.store_code for s in stores if concept is None or s.concept_name == concept
            }

            employees = list(session.execute(select(UkgEmployee)).scalars().all())
            filtered_emps = [e for e in employees if e.home_store_code in filtered_store_codes]

            sales_stmt = select(ToastDailySale)
            if period_end:
                sales_stmt = sales_stmt.where(ToastDailySale.period_end == period_end)
            sales = [s for s in session.execute(sales_stmt).scalars().all() if s.store_code in filtered_store_codes]

            all_periods = sorted({
                row[0] for row in session.execute(select(UkgPayrollLine.period_end).distinct()).all()
            })

            payroll_stmt = select(UkgPayrollLine)
            if period_end:
                payroll_stmt = payroll_stmt.where(UkgPayrollLine.period_end == period_end)
            payroll_lines = [
                p for p in session.execute(payroll_stmt).scalars().all() if p.home_store_code in filtered_store_codes
            ]

            punch_stmt = select(ToastPunch)
            if period_end:
                punch_stmt = punch_stmt.where(ToastPunch.period_end == period_end)
            punches = [
                p for p in session.execute(punch_stmt).scalars().all() if p.work_store_code in filtered_store_codes
            ]

            alloc_stmt = select(BorrowedLaborAllocation)
            if period_end:
                alloc_stmt = alloc_stmt.where(BorrowedLaborAllocation.period_end == period_end)
            all_allocs = list(session.execute(alloc_stmt).scalars().all())

            exc_stmt = select(ReconciliationException)
            if period_end:
                exc_stmt = exc_stmt.where(ReconciliationException.period_end == period_end)
            exceptions = [
                e for e in session.execute(exc_stmt).scalars().all() if e.store_code in filtered_store_codes
            ]

            crosswalks = list(session.execute(select(EmployeeCrosswalk)).scalars().all())
            job_crosswalks = list(session.execute(select(JobCodeCrosswalk)).scalars().all())

            total_net_sales = sum((s.net_sales for s in sales), Decimal("0.00"))
            total_ukg_paid = sum((p.amount for p in payroll_lines), Decimal("0.00"))
            total_toast_worked = sum(
                (
                    _money((p.regular_hours * p.hourly_rate) + (p.overtime_hours * p.hourly_rate * Decimal("1.50")))
                    for p in punches
                ),
                Decimal("0.00"),
            )
            variance = _money(total_ukg_paid - total_toast_worked)
            blended_pct = (
                _money((total_ukg_paid / total_net_sales) * Decimal("100.00"))
                if total_net_sales > Decimal("0.00")
                else Decimal("0.00")
            )

            borrowed_gross = sum(
                (a.signed_amount for a in all_allocs if a.entry_side == "DEBIT"),
                Decimal("0.00"),
            )
            borrowed_net = sum((a.signed_amount for a in all_allocs), Decimal("0.00"))

            by_sev: dict[str, int] = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
            by_cat: dict[str, int] = defaultdict(int)
            open_exc = 0
            for exc in exceptions:
                if exc.status != "RESOLVED":
                    open_exc += 1
                    by_sev[exc.severity] = by_sev.get(exc.severity, 0) + 1
                    by_cat[exc.category] += 1

            cw_tiers: dict[str, int] = {"OVERRIDE": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0, "UNMAPPED": 0}
            for cw in crosswalks:
                cw_tiers[cw.confidence_tier] = cw_tiers.get(cw.confidence_tier, 0) + 1

            return OverviewResponse(
                store_count=len(filtered_store_codes),
                concept_count=len(all_concepts) if concept is None else (1 if filtered_store_codes else 0),
                employee_count=len(filtered_emps),
                toast_punch_count=len(punches),
                ukg_payroll_line_count=len(payroll_lines),
                periods=all_periods,
                concepts=all_concepts,
                total_net_sales=float(_money(total_net_sales)),
                total_ukg_paid_labor=float(_money(total_ukg_paid)),
                total_toast_worked_labor=float(_money(total_toast_worked)),
                ukg_vs_toast_variance=float(variance),
                blended_labor_pct=float(blended_pct),
                borrowed_labor_gross=float(_money(borrowed_gross)),
                borrowed_labor_net_check=float(_money(borrowed_net)),
                open_exceptions=open_exc,
                exceptions_by_severity=by_sev,
                exceptions_by_category=dict(sorted(by_cat.items())),
                crosswalk_tiers=cw_tiers,
                unmapped_job_codes=sum(1 for j in job_crosswalks if not j.is_mapped),
            )

    @app.get("/api/stores/labor", response_model=StoreLaborResponse)
    def get_stores_labor(
        concept: str | None = Query(default=None),
        store_code: str | None = Query(default=None),
        period_end: str | None = Query(default=None),
    ) -> StoreLaborResponse:
        with get_session() as session:
            stores = list(session.execute(select(Store).order_by(Store.store_code)).scalars().all())
            stores = [
                s
                for s in stores
                if (concept is None or s.concept_name == concept)
                and (store_code is None or s.store_code == store_code)
            ]
            store_map = {s.store_code: s for s in stores}
            store_codes = set(store_map.keys())

            sales_stmt = select(ToastDailySale)
            payroll_stmt = select(UkgPayrollLine)
            punch_stmt = select(ToastPunch)
            alloc_stmt = select(BorrowedLaborAllocation)
            exc_stmt = select(ReconciliationException)
            if period_end:
                sales_stmt = sales_stmt.where(ToastDailySale.period_end == period_end)
                payroll_stmt = payroll_stmt.where(UkgPayrollLine.period_end == period_end)
                punch_stmt = punch_stmt.where(ToastPunch.period_end == period_end)
                alloc_stmt = alloc_stmt.where(BorrowedLaborAllocation.period_end == period_end)
                exc_stmt = exc_stmt.where(ReconciliationException.period_end == period_end)

            sales_by_store: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
            daily_sales: dict[tuple[str, str], tuple[str, Decimal]] = {}
            for s in session.execute(sales_stmt).scalars().all():
                if s.store_code not in store_codes:
                    continue
                sales_by_store[s.store_code] += s.net_sales
                key = (s.store_code, s.business_date)
                prev_total = daily_sales[key][1] if key in daily_sales else Decimal("0.00")
                daily_sales[key] = (s.period_end, prev_total + s.net_sales)

            ukg_by_store: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
            for p in session.execute(payroll_stmt).scalars().all():
                if p.home_store_code in store_codes:
                    ukg_by_store[p.home_store_code] += p.amount

            toast_by_store: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
            hours_by_store: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
            daily_labor: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0.00"))
            for p in session.execute(punch_stmt).scalars().all():
                if p.work_store_code not in store_codes:
                    continue
                cost = _money((p.regular_hours * p.hourly_rate) + (p.overtime_hours * p.hourly_rate * Decimal("1.50")))
                toast_by_store[p.work_store_code] += cost
                hours_by_store[p.work_store_code] += p.regular_hours + p.overtime_hours
                daily_labor[(p.work_store_code, p.business_date)] += cost

            alloc_by_store: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
            daily_alloc: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0.00"))
            for a in session.execute(alloc_stmt).scalars().all():
                if a.store_code not in store_codes:
                    continue
                alloc_by_store[a.store_code] += a.signed_amount
                daily_alloc[(a.store_code, a.business_date)] += a.signed_amount

            exc_by_store: dict[str, int] = defaultdict(int)
            for e in session.execute(exc_stmt).scalars().all():
                if e.store_code in store_codes and e.status != "RESOLVED":
                    exc_by_store[e.store_code] += 1

            store_rows: list[StoreLaborRow] = []
            for s in stores:
                net_sales = _money(sales_by_store[s.store_code])
                ukg_paid = _money(ukg_by_store[s.store_code])
                toast_worked = _money(toast_by_store[s.store_code])
                borrowed_net = _money(alloc_by_store[s.store_code])
                adjusted = _money(ukg_paid + borrowed_net)
                labor_pct = (
                    _money((adjusted / net_sales) * Decimal("100.00"))
                    if net_sales > Decimal("0.00")
                    else Decimal("0.00")
                )
                store_rows.append(
                    StoreLaborRow(
                        store_code=s.store_code,
                        store_name=s.store_name,
                        concept_name=s.concept_name,
                        region=s.region,
                        target_labor_pct=float(s.target_labor_pct),
                        net_sales=float(net_sales),
                        ukg_paid_labor=float(ukg_paid),
                        toast_worked_labor=float(toast_worked),
                        borrowed_labor_net=float(borrowed_net),
                        adjusted_labor=float(adjusted),
                        ukg_vs_toast_variance=float(_money(ukg_paid - toast_worked)),
                        labor_pct=float(labor_pct),
                        variance_to_target_pct=float(_money(labor_pct - s.target_labor_pct)),
                        worked_hours=float(_money(hours_by_store[s.store_code])),
                        open_exceptions=exc_by_store[s.store_code],
                    )
                )

            daily_points: list[DailyLaborPoint] = []
            for (sc, bdate), (p_end, ns) in sorted(daily_sales.items(), key=lambda item: (item[0][1], item[0][0])):
                s = store_map[sc]
                t_labor = _money(daily_labor[(sc, bdate)])
                b_net = _money(daily_alloc[(sc, bdate)])
                adj = _money(t_labor)
                lpct = _money((adj / ns) * Decimal("100.00")) if ns > Decimal("0.00") else Decimal("0.00")
                daily_points.append(
                    DailyLaborPoint(
                        business_date=bdate,
                        period_end=p_end,
                        store_code=sc,
                        concept_name=s.concept_name,
                        net_sales=float(_money(ns)),
                        toast_worked_labor=float(t_labor),
                        borrowed_labor_net=float(b_net),
                        adjusted_labor=float(adj),
                        labor_pct=float(lpct),
                        target_labor_pct=float(s.target_labor_pct),
                    )
                )

            return StoreLaborResponse(stores=store_rows, daily=daily_points)

    @app.get("/api/exceptions", response_model=list[ExceptionRecord])
    def list_exceptions(
        concept: str | None = Query(default=None),
        store_code: str | None = Query(default=None),
        severity: str | None = Query(default=None),
        category: str | None = Query(default=None),
        status: str | None = Query(default=None),
        period_end: str | None = Query(default=None),
    ) -> list[ExceptionRecord]:
        with get_session() as session:
            stmt = select(ReconciliationException)
            if concept:
                stmt = stmt.where(ReconciliationException.concept_name == concept)
            if store_code:
                stmt = stmt.where(ReconciliationException.store_code == store_code)
            if severity:
                stmt = stmt.where(ReconciliationException.severity == severity.upper())
            if category:
                stmt = stmt.where(ReconciliationException.category == category.upper())
            if status:
                stmt = stmt.where(ReconciliationException.status == status.upper())
            if period_end:
                stmt = stmt.where(ReconciliationException.period_end == period_end)

            rows = list(session.execute(stmt).scalars().all())
            sev_rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
            status_rank = {"OPEN": 0, "ACKNOWLEDGED": 1, "RESOLVED": 2}
            rows.sort(
                key=lambda r: (
                    status_rank.get(r.status, 9),
                    sev_rank.get(r.severity, 9),
                    -float(r.dollar_impact),
                    r.exception_id,
                )
            )
            return [_serialize_exception(r) for r in rows]

    @app.patch("/api/exceptions/{exception_id}", response_model=ExceptionRecord)
    def patch_exception(exception_id: str, payload: ExceptionTriageRequest) -> ExceptionRecord:
        with get_session() as session:
            try:
                updated = update_exception_status(
                    session,
                    exception_id=exception_id,
                    status=payload.status,
                    resolution_note=payload.resolution_note,
                    actor=payload.actor,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return _serialize_exception(updated)

    @app.get("/api/crosswalk", response_model=CrosswalkResponse)
    def get_crosswalk(
        confidence_tier: str | None = Query(default=None),
        only_unmapped: bool = Query(default=False),
    ) -> CrosswalkResponse:
        with get_session() as session:
            emps = {e.ukg_employee_id: e for e in session.execute(select(UkgEmployee)).scalars().all()}
            cw_rows = list(session.execute(select(EmployeeCrosswalk).order_by(EmployeeCrosswalk.toast_employee_guid)).scalars().all())
            if confidence_tier:
                cw_rows = [r for r in cw_rows if r.confidence_tier == confidence_tier.upper()]
            if only_unmapped:
                cw_rows = [r for r in cw_rows if r.ukg_employee_id is None]

            tier_rank = {"UNMAPPED": 0, "LOW": 1, "MEDIUM": 2, "OVERRIDE": 3, "HIGH": 4}
            cw_rows.sort(key=lambda r: (tier_rank.get(r.confidence_tier, 9), r.toast_employee_guid))

            emp_records: list[EmployeeCrosswalkRecord] = []
            for row in cw_rows:
                matched = emps.get(row.ukg_employee_id) if row.ukg_employee_id else None
                tier = (
                    row.confidence_tier
                    if row.confidence_tier in ("OVERRIDE", "HIGH", "MEDIUM", "LOW", "UNMAPPED")
                    else "UNMAPPED"
                )
                emp_records.append(
                    EmployeeCrosswalkRecord(
                        toast_employee_guid=row.toast_employee_guid,
                        ukg_employee_id=row.ukg_employee_id,
                        ukg_employee_name=f"{matched.first_name} {matched.last_name}" if matched else None,
                        home_store_code=matched.home_store_code if matched else None,
                        observed_name=row.observed_name,
                        observed_email=row.observed_email,
                        observed_payroll_id=row.observed_payroll_id,
                        observed_store_code=row.observed_store_code,
                        match_method=row.match_method,
                        confidence_tier=tier,  # type: ignore[arg-type]
                        confidence_score=float(row.confidence_score),
                        status=row.status,
                        resolved_by=row.resolved_by,
                        notes=row.notes,
                    )
                )

            job_rows = list(session.execute(select(JobCodeCrosswalk).order_by(JobCodeCrosswalk.is_mapped, JobCodeCrosswalk.toast_job_code)).scalars().all())
            job_records = [
                JobCodeCrosswalkRecord(
                    toast_job_code=j.toast_job_code,
                    ukg_job_code=j.ukg_job_code,
                    job_title=j.job_title,
                    department=j.department,
                    match_method=j.match_method,
                    is_mapped=j.is_mapped,
                )
                for j in job_rows
            ]

            emp_options = [
                UkgEmployeeOption(
                    ukg_employee_id=e.ukg_employee_id,
                    full_name=f"{e.first_name} {e.last_name}",
                    home_store_code=e.home_store_code,
                    job_code=e.job_code,
                    status=e.status,
                )
                for e in sorted(emps.values(), key=lambda x: x.ukg_employee_id)
            ]
            ukg_job_options = sorted({j.ukg_job_code for j in job_rows if j.ukg_job_code})

            return CrosswalkResponse(
                employees=emp_records,
                job_codes=job_records,
                ukg_employee_options=emp_options,
                ukg_job_code_options=ukg_job_options,
            )

    @app.post("/api/crosswalk/overrides", response_model=CrosswalkOverrideResponse)
    def post_crosswalk_override(payload: CrosswalkOverrideRequest) -> CrosswalkOverrideResponse:
        with get_session() as session:
            try:
                summary = apply_crosswalk_override(
                    session,
                    entity_type=payload.entity_type,
                    source_key=payload.source_key,
                    target_key=payload.target_key,
                    reason=payload.reason,
                    actor=payload.actor,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return CrosswalkOverrideResponse(
                applied=True,
                entity_type=payload.entity_type,
                source_key=payload.source_key,
                target_key=payload.target_key,
                open_exceptions=summary.open_exceptions,
                crosswalk_tiers=summary.employee_crosswalk_tiers,
                unmapped_job_codes=summary.unmapped_job_codes,
            )

    @app.get("/api/allocations", response_model=AllocationsResponse)
    def get_allocations(
        period_end: str | None = Query(default=None),
        store_code: str | None = Query(default=None),
    ) -> AllocationsResponse:
        with get_session() as session:
            stmt = select(BorrowedLaborAllocation).order_by(
                BorrowedLaborAllocation.period_end.desc(),
                BorrowedLaborAllocation.business_date.desc(),
                BorrowedLaborAllocation.allocation_id,
            )
            if period_end:
                stmt = stmt.where(BorrowedLaborAllocation.period_end == period_end)
            if store_code:
                stmt = stmt.where(BorrowedLaborAllocation.store_code == store_code)
            rows = list(session.execute(stmt).scalars().all())
            gross = sum((r.signed_amount for r in rows if r.entry_side == "DEBIT"), Decimal("0.00"))
            net = sum((r.signed_amount for r in rows), Decimal("0.00"))
            return AllocationsResponse(
                total_legs=len(rows),
                gross_transfer=float(_money(gross)),
                net_sum=float(_money(net)),
                is_zero_sum=(net == Decimal("0.00")) if store_code is None else True,
                allocations=[
                    AllocationRecord(
                        allocation_id=r.allocation_id,
                        journal_group_id=r.journal_group_id,
                        period_end=r.period_end,
                        business_date=r.business_date,
                        ukg_employee_id=r.ukg_employee_id,
                        home_store_code=r.home_store_code,
                        work_store_code=r.work_store_code,
                        entry_side="DEBIT" if r.entry_side == "DEBIT" else "CREDIT",
                        store_code=r.store_code,
                        signed_hours=float(r.signed_hours),
                        signed_amount=float(r.signed_amount),
                        rate_used=float(r.rate_used),
                    )
                    for r in rows
                ],
            )

    @app.get("/api/batches", response_model=list[BatchRecord])
    def list_batches() -> list[BatchRecord]:
        with get_session() as session:
            rows = list(
                session.execute(select(IngestionBatch).order_by(desc(IngestionBatch.loaded_at))).scalars().all()
            )
            return [
                BatchRecord(
                    batch_id=r.batch_id,
                    source_system=r.source_system,
                    source_type=r.source_type,
                    file_name=r.file_name,
                    content_hash=r.content_hash,
                    status=r.status,
                    created_count=r.created_count,
                    updated_count=r.updated_count,
                    unchanged_count=r.unchanged_count,
                    quarantined_count=r.quarantined_count,
                    loaded_at=r.loaded_at.isoformat(),
                )
                for r in rows
            ]

    @app.get("/api/audit", response_model=list[AuditRecord])
    def list_audit() -> list[AuditRecord]:
        with get_session() as session:
            rows = list(session.execute(select(AuditTrail).order_by(desc(AuditTrail.id)).limit(100)).scalars().all())
            return [
                AuditRecord(
                    id=r.id,
                    event_type=r.event_type,
                    entity_type=r.entity_type,
                    entity_key=r.entity_key,
                    actor=r.actor,
                    before_json=r.before_json,
                    after_json=r.after_json,
                    reason=r.reason,
                    created_at=r.created_at.isoformat(),
                )
                for r in rows
            ]

    @app.get("/api/exports/gl-adjustments.csv")
    def export_gl_adjustments(period_end: str | None = Query(default=None)) -> StreamingResponse:
        with get_session() as session:
            stmt = select(BorrowedLaborAllocation).order_by(
                BorrowedLaborAllocation.period_end,
                BorrowedLaborAllocation.business_date,
                BorrowedLaborAllocation.allocation_id,
            )
            if period_end:
                stmt = stmt.where(BorrowedLaborAllocation.period_end == period_end)
            rows = list(session.execute(stmt).scalars().all())

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "AllocationId", "JournalGroupId", "PeriodEnd", "BusinessDate", "UkgEmployeeId",
                "EntrySide", "StoreCode", "HomeStoreCode", "WorkStoreCode",
                "SignedHours", "SignedAmount", "RateUsed",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.allocation_id, r.journal_group_id, r.period_end, r.business_date, r.ukg_employee_id,
                    r.entry_side, r.store_code, r.home_store_code, r.work_store_code,
                    str(r.signed_hours), str(r.signed_amount), str(r.rate_used),
                ]
            )
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="gl-borrowed-labor-adjustments.csv"'},
        )

    @app.get("/api/exports/payroll-exceptions.csv")
    def export_payroll_exceptions(
        status: str | None = Query(default=None),
        severity: str | None = Query(default=None),
    ) -> StreamingResponse:
        with get_session() as session:
            stmt = select(ReconciliationException).order_by(ReconciliationException.exception_id)
            if status:
                stmt = stmt.where(ReconciliationException.status == status.upper())
            if severity:
                stmt = stmt.where(ReconciliationException.severity == severity.upper())
            rows = list(session.execute(stmt).scalars().all())

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "ExceptionId", "PeriodEnd", "StoreCode", "ConceptName", "Category",
                "Severity", "Status", "UkgEmployeeId", "ToastEmployeeGuid",
                "MetricVariance", "DollarImpact", "Summary", "ResolutionNote",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.exception_id, r.period_end, r.store_code, r.concept_name, r.category,
                    r.severity, r.status, r.ukg_employee_id or "", r.toast_employee_guid or "",
                    str(r.metric_variance), str(r.dollar_impact), r.summary, r.resolution_note or "",
                ]
            )
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="payroll-reconciliation-exceptions.csv"'},
        )

    return app
