"""Deterministic crosswalk resolver, zero-sum borrowed-labor allocator, and reconciliation engine."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from register_bridge.models import (
    AuditTrail,
    BorrowedLaborAllocation,
    CrosswalkOverride,
    EmployeeCrosswalk,
    JobCodeCrosswalk,
    ReconciliationException,
    Store,
    ToastDailySale,
    ToastPunch,
    UkgEmployee,
    UkgPayrollLine,
    utc_now,
)

TWO_PLACES = Decimal("0.01")
RATE_DRIFT_TOLERANCE = Decimal("0.01")
HOURS_VARIANCE_TOLERANCE = Decimal("0.25")


@dataclass(frozen=True)
class ReconciliationSummary:
    employee_crosswalk_tiers: dict[str, int]
    unmapped_job_codes: int
    borrowed_allocation_legs: int
    borrowed_gross_transfer: Decimal
    borrowed_net_sum: Decimal
    exceptions_by_category: dict[str, int]
    exceptions_by_severity: dict[str, int]
    open_exceptions: int


def _money(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _normalize_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def resolve_crosswalks(session: Session) -> dict[str, int]:
    """Deterministically resolve Toast employee GUIDs and job codes against UKG master tables."""
    employees = list(session.execute(select(UkgEmployee)).scalars().all())
    by_emp_id = {e.ukg_employee_id: e for e in employees}
    by_payroll_id = {e.payroll_id: e for e in employees}
    by_email = {e.email.lower(): e for e in employees}
    by_name_store: dict[tuple[str, str], list[UkgEmployee]] = defaultdict(list)
    for emp in employees:
        key = (_normalize_name(f"{emp.first_name} {emp.last_name}"), emp.home_store_code)
        by_name_store[key].append(emp)

    overrides = list(session.execute(select(CrosswalkOverride)).scalars().all())
    emp_overrides = {o.source_key: o for o in overrides if o.entity_type == "employee"}
    job_overrides = {o.source_key: o for o in overrides if o.entity_type == "job_code"}

    # Apply job-code overrides and register any unmapped Toast job codes observed in punches
    punches = list(session.execute(select(ToastPunch)).scalars().all())
    observed_jobs = sorted({p.toast_job_code for p in punches})
    for toast_job in observed_jobs:
        existing_job = session.get(JobCodeCrosswalk, toast_job)
        override = job_overrides.get(toast_job)
        if override is not None:
            if existing_job is None:
                session.add(
                    JobCodeCrosswalk(
                        toast_job_code=toast_job,
                        ukg_job_code=override.target_key,
                        job_title=f"Mapped ({override.target_key})",
                        department="OPS",
                        match_method="MANUAL_OVERRIDE",
                        is_mapped=True,
                        updated_at=utc_now(),
                    )
                )
            else:
                existing_job.ukg_job_code = override.target_key
                existing_job.match_method = "MANUAL_OVERRIDE"
                existing_job.is_mapped = True
                existing_job.updated_at = utc_now()
        elif existing_job is None:
            session.add(
                JobCodeCrosswalk(
                    toast_job_code=toast_job,
                    ukg_job_code=None,
                    job_title=f"Unmapped ({toast_job})",
                    department="UNMAPPED",
                    match_method="UNMAPPED",
                    is_mapped=False,
                    updated_at=utc_now(),
                )
            )

    # Group punches per Toast employee GUID (using most common work store as observed primary store)
    punches_by_guid: dict[str, list[ToastPunch]] = defaultdict(list)
    for punch in punches:
        punches_by_guid[punch.toast_employee_guid].append(punch)

    tier_counts: dict[str, int] = {
        "OVERRIDE": 0,
        "HIGH": 0,
        "MEDIUM": 0,
        "LOW": 0,
        "UNMAPPED": 0,
    }

    for guid, guid_punches in sorted(punches_by_guid.items()):
        # Sort deterministically by business_date descending to grab latest observed metadata
        guid_punches_sorted = sorted(guid_punches, key=lambda p: (p.business_date, p.toast_punch_id))
        latest = guid_punches_sorted[-1]
        store_freq: dict[str, int] = defaultdict(int)
        for p in guid_punches_sorted:
            store_freq[p.work_store_code] += 1
        primary_observed_store = sorted(store_freq.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

        payroll_id = next((p.payroll_id for p in reversed(guid_punches_sorted) if p.payroll_id), None)
        email = next((p.employee_email for p in reversed(guid_punches_sorted) if p.employee_email), None)
        obs_name = latest.employee_name

        matched_ukg_id: str | None = None
        match_method = "UNMAPPED"
        confidence_tier = "UNMAPPED"
        confidence_score = Decimal("0.00")
        status = "NEEDS_REVIEW"
        resolved_by = "system"
        notes: str | None = None

        override = emp_overrides.get(guid)
        if override is not None and override.target_key in by_emp_id:
            matched_ukg_id = override.target_key
            match_method = "MANUAL_OVERRIDE"
            confidence_tier = "OVERRIDE"
            confidence_score = Decimal("1.00")
            status = "RESOLVED"
            resolved_by = override.actor
            notes = override.reason
        elif payroll_id and payroll_id in by_payroll_id:
            matched_ukg_id = by_payroll_id[payroll_id].ukg_employee_id
            match_method = "PAYROLL_ID"
            confidence_tier = "HIGH"
            confidence_score = Decimal("0.98")
            status = "AUTO_MATCHED"
        elif email and email.lower() in by_email:
            matched_ukg_id = by_email[email.lower()].ukg_employee_id
            match_method = "EMAIL"
            confidence_tier = "MEDIUM"
            confidence_score = Decimal("0.85")
            status = "AUTO_MATCHED"
        else:
            candidates = by_name_store.get((_normalize_name(obs_name), primary_observed_store), [])
            if len(candidates) == 1:
                matched_ukg_id = candidates[0].ukg_employee_id
                match_method = "NAME_HOME_STORE"
                confidence_tier = "LOW"
                confidence_score = Decimal("0.65")
                status = "AUTO_MATCHED"
            else:
                # Try any store observed in this employee's punches
                matched_candidates: list[UkgEmployee] = []
                for store_code in sorted(store_freq.keys()):
                    matched_candidates.extend(by_name_store.get((_normalize_name(obs_name), store_code), []))
                unique_ids = {c.ukg_employee_id for c in matched_candidates}
                if len(unique_ids) == 1:
                    matched_ukg_id = next(iter(unique_ids))
                    match_method = "NAME_HOME_STORE"
                    confidence_tier = "LOW"
                    confidence_score = Decimal("0.65")
                    status = "AUTO_MATCHED"

        tier_counts[confidence_tier] += 1

        existing = session.get(EmployeeCrosswalk, guid)
        if existing is None:
            session.add(
                EmployeeCrosswalk(
                    toast_employee_guid=guid,
                    ukg_employee_id=matched_ukg_id,
                    observed_name=obs_name,
                    observed_email=email,
                    observed_payroll_id=payroll_id,
                    observed_store_code=primary_observed_store,
                    match_method=match_method,
                    confidence_tier=confidence_tier,
                    confidence_score=confidence_score,
                    status=status,
                    resolved_by=resolved_by,
                    notes=notes,
                    updated_at=utc_now(),
                )
            )
        else:
            existing.ukg_employee_id = matched_ukg_id
            existing.observed_name = obs_name
            existing.observed_email = email
            existing.observed_payroll_id = payroll_id
            existing.observed_store_code = primary_observed_store
            existing.match_method = match_method
            existing.confidence_tier = confidence_tier
            existing.confidence_score = confidence_score
            existing.status = status
            existing.resolved_by = resolved_by
            existing.notes = notes
            existing.updated_at = utc_now()

    session.commit()
    return tier_counts


def _is_post_termination_punch(emp: UkgEmployee, business_date: str) -> bool:
    """Return True if a punch falls after an employee's termination date without an active rehire."""
    if emp.termination_date is None:
        return False
    if business_date <= emp.termination_date:
        return False
    if emp.rehire_date is not None and business_date >= emp.rehire_date:
        return False
    return True


def compute_borrowed_labor_allocations(session: Session) -> tuple[int, Decimal, Decimal]:
    """Rebuild balanced zero-sum inter-store borrowed-labor journal allocations."""
    session.execute(delete(BorrowedLaborAllocation))

    employees = {e.ukg_employee_id: e for e in session.execute(select(UkgEmployee)).scalars().all()}
    crosswalk = {c.toast_employee_guid: c.ukg_employee_id for c in session.execute(select(EmployeeCrosswalk)).scalars().all()}
    punches = list(session.execute(select(ToastPunch)).scalars().all())

    # Map (ukg_employee_id, period_end) -> UKG REG effective rate for accurate costing
    reg_rates: dict[tuple[str, str], Decimal] = {}
    for line in session.execute(select(UkgPayrollLine).where(UkgPayrollLine.earning_code == "REG")).scalars().all():
        if line.effective_rate > Decimal("0.00"):
            reg_rates[(line.ukg_employee_id, line.period_end)] = line.effective_rate

    # Aggregate valid borrowed punches by (period_end, business_date, ukg_employee_id, home_store, work_store)
    grouped: dict[tuple[str, str, str, str, str], dict[str, Decimal]] = defaultdict(
        lambda: {"reg_hours": Decimal("0.00"), "ot_hours": Decimal("0.00"), "rate": Decimal("0.00")}
    )

    for punch in sorted(punches, key=lambda p: p.toast_punch_id):
        ukg_id = crosswalk.get(punch.toast_employee_guid)
        if not ukg_id or ukg_id not in employees:
            continue
        emp = employees[ukg_id]
        if _is_post_termination_punch(emp, punch.business_date):
            continue
        if punch.work_store_code == emp.home_store_code:
            continue
        rate = reg_rates.get((ukg_id, punch.period_end), emp.pay_rate)
        bucket = grouped[(punch.period_end, punch.business_date, ukg_id, emp.home_store_code, punch.work_store_code)]
        bucket["reg_hours"] += punch.regular_hours
        bucket["ot_hours"] += punch.overtime_hours
        bucket["rate"] = rate

    leg_count = 0
    gross_transfer = Decimal("0.00")
    net_sum = Decimal("0.00")

    for (period_end, business_date, ukg_id, home_store, work_store), vals in sorted(grouped.items()):
        total_hours = _money(vals["reg_hours"] + vals["ot_hours"])
        rate = vals["rate"]
        amount = _money((vals["reg_hours"] * rate) + (vals["ot_hours"] * rate * Decimal("1.50")))
        if amount <= Decimal("0.00"):
            continue

        group_id = f"BL|{period_end}|{business_date}|{ukg_id}|{home_store}->{work_store}"

        # DEBIT the working store (+amount) and CREDIT the home store (-amount)
        debit_leg = BorrowedLaborAllocation(
            allocation_id=f"{group_id}|DEBIT",
            journal_group_id=group_id,
            period_end=period_end,
            business_date=business_date,
            ukg_employee_id=ukg_id,
            home_store_code=home_store,
            work_store_code=work_store,
            entry_side="DEBIT",
            store_code=work_store,
            signed_hours=total_hours,
            signed_amount=amount,
            rate_used=rate,
            created_at=utc_now(),
        )
        credit_leg = BorrowedLaborAllocation(
            allocation_id=f"{group_id}|CREDIT",
            journal_group_id=group_id,
            period_end=period_end,
            business_date=business_date,
            ukg_employee_id=ukg_id,
            home_store_code=home_store,
            work_store_code=work_store,
            entry_side="CREDIT",
            store_code=home_store,
            signed_hours=-total_hours,
            signed_amount=-amount,
            rate_used=rate,
            created_at=utc_now(),
        )
        session.add(debit_leg)
        session.add(credit_leg)
        leg_count += 2
        gross_transfer += amount
        net_sum += amount + (-amount)

    session.commit()
    return leg_count, _money(gross_transfer), _money(net_sum)


def run_reconciliation(session: Session) -> ReconciliationSummary:
    """Run full crosswalk resolution, borrowed-labor allocation, and exception detection."""
    tier_counts = resolve_crosswalks(session)
    leg_count, gross_transfer, net_sum = compute_borrowed_labor_allocations(session)

    stores = {s.store_code: s for s in session.execute(select(Store)).scalars().all()}
    employees = {e.ukg_employee_id: e for e in session.execute(select(UkgEmployee)).scalars().all()}
    emp_crosswalks = {c.toast_employee_guid: c for c in session.execute(select(EmployeeCrosswalk)).scalars().all()}
    job_crosswalks = {j.toast_job_code: j for j in session.execute(select(JobCodeCrosswalk)).scalars().all()}
    punches = list(session.execute(select(ToastPunch)).scalars().all())
    payroll_lines = list(session.execute(select(UkgPayrollLine)).scalars().all())
    sales = list(session.execute(select(ToastDailySale)).scalars().all())

    # Index UKG payroll lines by (ukg_employee_id, period_end)
    ukg_reg_rate: dict[tuple[str, str], Decimal] = {}
    ukg_hours_by_emp_period: dict[tuple[str, str], dict[str, Decimal]] = defaultdict(
        lambda: {"reg": Decimal("0.00"), "ot": Decimal("0.00"), "amount": Decimal("0.00")}
    )
    for line in payroll_lines:
        bucket = ukg_hours_by_emp_period[(line.ukg_employee_id, line.period_end)]
        if line.earning_code == "REG":
            bucket["reg"] += line.hours
            if line.effective_rate > Decimal("0.00"):
                ukg_reg_rate[(line.ukg_employee_id, line.period_end)] = line.effective_rate
        elif line.earning_code == "OT":
            bucket["ot"] += line.hours
        bucket["amount"] += line.amount

    detected: dict[str, dict[str, object]] = {}

    def record_exception(
        exception_id: str,
        period_end: str,
        store_code: str,
        category: str,
        severity: str,
        summary: str,
        details: dict[str, object],
        ukg_employee_id: str | None = None,
        toast_employee_guid: str | None = None,
        toast_punch_id: str | None = None,
        metric_variance: Decimal = Decimal("0.00"),
        dollar_impact: Decimal = Decimal("0.00"),
    ) -> None:
        store = stores.get(store_code)
        concept = store.concept_name if store else "Unknown"
        detected[exception_id] = {
            "period_end": period_end,
            "store_code": store_code,
            "concept_name": concept,
            "category": category,
            "severity": severity,
            "ukg_employee_id": ukg_employee_id,
            "toast_employee_guid": toast_employee_guid,
            "toast_punch_id": toast_punch_id,
            "metric_variance": _money(metric_variance),
            "dollar_impact": _money(dollar_impact),
            "summary": summary,
            "details_json": json.dumps(details, sort_keys=True),
        }

    # 1. Unmapped employees (from employee_crosswalk)
    latest_period_by_guid: dict[str, str] = {}
    punch_hours_by_guid: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    punch_cost_by_guid: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for p in punches:
        if p.toast_employee_guid not in latest_period_by_guid or p.period_end > latest_period_by_guid[p.toast_employee_guid]:
            latest_period_by_guid[p.toast_employee_guid] = p.period_end
        punch_hours_by_guid[p.toast_employee_guid] += p.regular_hours + p.overtime_hours
        punch_cost_by_guid[p.toast_employee_guid] += (p.regular_hours * p.hourly_rate) + (
            p.overtime_hours * p.hourly_rate * Decimal("1.50")
        )

    for guid, cw in sorted(emp_crosswalks.items()):
        if cw.ukg_employee_id is None:
            record_exception(
                exception_id=f"UNMAPPED_EMP|{guid}",
                period_end=latest_period_by_guid.get(guid, "2026-11-22"),
                store_code=cw.observed_store_code,
                category="UNMAPPED_EMPLOYEE",
                severity="HIGH",
                summary=f"Toast employee {cw.observed_name} ({guid}) could not be matched to a UKG record",
                details={
                    "toast_employee_guid": guid,
                    "observed_name": cw.observed_name,
                    "observed_email": cw.observed_email,
                    "observed_store_code": cw.observed_store_code,
                    "total_toast_hours": str(_money(punch_hours_by_guid[guid])),
                },
                toast_employee_guid=guid,
                metric_variance=punch_hours_by_guid[guid],
                dollar_impact=punch_cost_by_guid[guid],
            )

    # 2. Per-punch checks: post-termination, pay-rate drift, unmapped job codes, and period rollups
    toast_hours_by_emp_period: dict[tuple[str, str], dict[str, Decimal]] = defaultdict(
        lambda: {"reg": Decimal("0.00"), "ot": Decimal("0.00")}
    )
    rate_drift_by_emp_period: dict[tuple[str, str], dict[str, object]] = {}
    unmapped_job_agg: dict[tuple[str, str], dict[str, object]] = {}
    daily_store_labor: dict[tuple[str, str], dict[str, object]] = defaultdict(
        lambda: {"labor_cost": Decimal("0.00"), "period_end": ""}
    )

    for punch in sorted(punches, key=lambda p: p.toast_punch_id):
        cw = emp_crosswalks.get(punch.toast_employee_guid)
        ukg_id = cw.ukg_employee_id if cw else None
        emp = employees.get(ukg_id) if ukg_id else None

        punch_total_hrs = punch.regular_hours + punch.overtime_hours
        punch_cost = _money(
            (punch.regular_hours * punch.hourly_rate) + (punch.overtime_hours * punch.hourly_rate * Decimal("1.50"))
        )
        daily_store_labor[(punch.work_store_code, punch.business_date)]["labor_cost"] = (
            Decimal(str(daily_store_labor[(punch.work_store_code, punch.business_date)]["labor_cost"])) + punch_cost
        )
        daily_store_labor[(punch.work_store_code, punch.business_date)]["period_end"] = punch.period_end

        # Unmapped job code check
        job_cw = job_crosswalks.get(punch.toast_job_code)
        if job_cw is None or not job_cw.is_mapped:
            jkey = (punch.toast_job_code, punch.work_store_code)
            if jkey not in unmapped_job_agg:
                unmapped_job_agg[jkey] = {
                    "period_end": punch.period_end,
                    "punch_count": 0,
                    "hours": Decimal("0.00"),
                    "cost": Decimal("0.00"),
                    "sample_punch_id": punch.toast_punch_id,
                }
            agg = unmapped_job_agg[jkey]
            agg["period_end"] = max(str(agg["period_end"]), punch.period_end)
            agg["punch_count"] = int(agg["punch_count"]) + 1
            agg["hours"] = Decimal(str(agg["hours"])) + punch_total_hrs
            agg["cost"] = Decimal(str(agg["cost"])) + punch_cost

        if emp is None or ukg_id is None:
            continue

        # Post-termination punch check
        if _is_post_termination_punch(emp, punch.business_date):
            record_exception(
                exception_id=f"POST_TERM|{punch.toast_punch_id}",
                period_end=punch.period_end,
                store_code=punch.work_store_code,
                category="POST_TERMINATION_PUNCH",
                severity="CRITICAL",
                summary=(
                    f"Post-termination punch by {emp.first_name} {emp.last_name} ({ukg_id}) "
                    f"on {punch.business_date} after UKG termination {emp.termination_date}"
                ),
                details={
                    "ukg_employee_id": ukg_id,
                    "termination_date": emp.termination_date,
                    "business_date": punch.business_date,
                    "toast_punch_id": punch.toast_punch_id,
                    "hours": str(_money(punch_total_hrs)),
                    "work_store_code": punch.work_store_code,
                },
                ukg_employee_id=ukg_id,
                toast_employee_guid=punch.toast_employee_guid,
                toast_punch_id=punch.toast_punch_id,
                metric_variance=punch_total_hrs,
                dollar_impact=punch_cost,
            )
            continue

        # Accumulate valid worked hours per (employee, period)
        toast_hours_by_emp_period[(ukg_id, punch.period_end)]["reg"] += punch.regular_hours
        toast_hours_by_emp_period[(ukg_id, punch.period_end)]["ot"] += punch.overtime_hours

        # Pay-rate drift check (> $0.01 between Toast hourly rate and UKG period effective / roster rate)
        expected_rate = ukg_reg_rate.get((ukg_id, punch.period_end), emp.pay_rate)
        rate_diff = punch.hourly_rate - expected_rate
        if abs(rate_diff) > RATE_DRIFT_TOLERANCE:
            dkey = (ukg_id, punch.period_end)
            if dkey not in rate_drift_by_emp_period:
                rate_drift_by_emp_period[dkey] = {
                    "store_code": emp.home_store_code,
                    "toast_guid": punch.toast_employee_guid,
                    "sample_punch_id": punch.toast_punch_id,
                    "toast_rate": punch.hourly_rate,
                    "ukg_rate": expected_rate,
                    "rate_diff": rate_diff,
                    "punch_count": 0,
                    "impact": Decimal("0.00"),
                }
            entry = rate_drift_by_emp_period[dkey]
            entry["punch_count"] = int(entry["punch_count"]) + 1
            entry["impact"] = Decimal(str(entry["impact"])) + abs(
                (punch.regular_hours * rate_diff) + (punch.overtime_hours * rate_diff * Decimal("1.50"))
            )

    for (toast_job, store_code), agg in sorted(unmapped_job_agg.items()):
        record_exception(
            exception_id=f"UNMAPPED_JOB|{toast_job}|{store_code}",
            period_end=str(agg["period_end"]),
            store_code=store_code,
            category="UNMAPPED_JOB_CODE",
            severity="MEDIUM",
            summary=f"Toast job code {toast_job} at {store_code} has no UKG mapping ({agg['punch_count']} punches)",
            details={
                "toast_job_code": toast_job,
                "store_code": store_code,
                "punch_count": agg["punch_count"],
                "total_hours": str(_money(Decimal(str(agg["hours"])))),
            },
            toast_punch_id=str(agg["sample_punch_id"]),
            metric_variance=Decimal(str(agg["hours"])),
            dollar_impact=Decimal(str(agg["cost"])),
        )

    for (ukg_id, period_end), entry in sorted(rate_drift_by_emp_period.items()):
        emp = employees[ukg_id]
        record_exception(
            exception_id=f"RATE_DRIFT|{ukg_id}|{period_end}",
            period_end=period_end,
            store_code=str(entry["store_code"]),
            category="PAY_RATE_DRIFT",
            severity="HIGH",
            summary=(
                f"Pay-rate drift for {emp.first_name} {emp.last_name} ({ukg_id}) in period {period_end}: "
                f"Toast ${entry['toast_rate']}/hr vs UKG ${entry['ukg_rate']}/hr"
            ),
            details={
                "ukg_employee_id": ukg_id,
                "toast_rate": str(entry["toast_rate"]),
                "ukg_rate": str(entry["ukg_rate"]),
                "rate_diff": str(entry["rate_diff"]),
                "affected_punches": entry["punch_count"],
            },
            ukg_employee_id=ukg_id,
            toast_employee_guid=str(entry["toast_guid"]),
            toast_punch_id=str(entry["sample_punch_id"]),
            metric_variance=Decimal(str(entry["rate_diff"])),
            dollar_impact=Decimal(str(entry["impact"])),
        )

    # 3. UKG paid hours vs Toast worked hours & OT threshold anomalies
    all_emp_periods = sorted(set(ukg_hours_by_emp_period.keys()) | set(toast_hours_by_emp_period.keys()))
    for ukg_id, period_end in all_emp_periods:
        emp = employees.get(ukg_id)
        if emp is None:
            continue
        ukg_vals = ukg_hours_by_emp_period.get((ukg_id, period_end), {"reg": Decimal("0.00"), "ot": Decimal("0.00")})
        toast_vals = toast_hours_by_emp_period.get((ukg_id, period_end), {"reg": Decimal("0.00"), "ot": Decimal("0.00")})

        # Skip employees whose punches are currently unmapped (tracked under UNMAPPED_EMPLOYEE instead)
        if toast_vals["reg"] == Decimal("0.00") and toast_vals["ot"] == Decimal("0.00"):
            continue

        ukg_total = ukg_vals["reg"] + ukg_vals["ot"]
        toast_total = toast_vals["reg"] + toast_vals["ot"]
        diff_total = ukg_total - toast_total
        rate = ukg_reg_rate.get((ukg_id, period_end), emp.pay_rate)

        if abs(diff_total) > HOURS_VARIANCE_TOLERANCE:
            record_exception(
                exception_id=f"HOURS_VAR|{ukg_id}|{period_end}",
                period_end=period_end,
                store_code=emp.home_store_code,
                category="HOURS_VARIANCE",
                severity="HIGH" if abs(diff_total) >= Decimal("4.00") else "MEDIUM",
                summary=(
                    f"Hours variance for {emp.first_name} {emp.last_name} ({ukg_id}) in {period_end}: "
                    f"UKG paid {_money(ukg_total)}h vs Toast worked {_money(toast_total)}h"
                ),
                details={
                    "ukg_employee_id": ukg_id,
                    "ukg_total_hours": str(_money(ukg_total)),
                    "toast_total_hours": str(_money(toast_total)),
                    "variance_hours": str(_money(diff_total)),
                },
                ukg_employee_id=ukg_id,
                metric_variance=diff_total,
                dollar_impact=abs(diff_total) * rate,
            )

        ot_diff = toast_vals["ot"] - ukg_vals["ot"]
        if abs(ot_diff) > HOURS_VARIANCE_TOLERANCE:
            record_exception(
                exception_id=f"OT_ANOMALY|{ukg_id}|{period_end}",
                period_end=period_end,
                store_code=emp.home_store_code,
                category="OVERTIME_ANOMALY",
                severity="MEDIUM",
                summary=(
                    f"Overtime mismatch for {emp.first_name} {emp.last_name} ({ukg_id}) in {period_end}: "
                    f"Toast OT {_money(toast_vals['ot'])}h vs UKG paid OT {_money(ukg_vals['ot'])}h"
                ),
                details={
                    "ukg_employee_id": ukg_id,
                    "toast_ot_hours": str(_money(toast_vals["ot"])),
                    "ukg_ot_hours": str(_money(ukg_vals["ot"])),
                    "ot_diff_hours": str(_money(ot_diff)),
                },
                ukg_employee_id=ukg_id,
                metric_variance=ot_diff,
                dollar_impact=abs(ot_diff) * rate * Decimal("0.50"),
            )

    # 4. Daily store labor % of Toast net sales breach (> target_labor_pct + 4.00 pp)
    daily_sales: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0.00"))
    daily_period: dict[tuple[str, str], str] = {}
    for s in sales:
        daily_sales[(s.store_code, s.business_date)] += s.net_sales
        daily_period[(s.store_code, s.business_date)] = s.period_end

    for (store_code, bdate), net_sales in sorted(daily_sales.items()):
        if net_sales <= Decimal("0.00"):
            continue
        store = stores.get(store_code)
        if store is None:
            continue
        labor_cost = Decimal(str(daily_store_labor.get((store_code, bdate), {}).get("labor_cost", Decimal("0.00"))))
        labor_pct = _money((labor_cost / net_sales) * Decimal("100.00"))
        breach_threshold = store.target_labor_pct + Decimal("4.00")
        if labor_pct > breach_threshold:
            excess_pct = _money(labor_pct - store.target_labor_pct)
            excess_dollars = _money(labor_cost - (net_sales * store.target_labor_pct / Decimal("100.00")))
            record_exception(
                exception_id=f"LABOR_PCT|{store_code}|{bdate}",
                period_end=daily_period[(store_code, bdate)],
                store_code=store_code,
                category="LABOR_PCT_BREACH",
                severity="MEDIUM" if excess_pct >= Decimal("8.00") else "LOW",
                summary=(
                    f"{store.store_name} labor {labor_pct}% exceeded target {store.target_labor_pct}% "
                    f"on {bdate} (net sales ${net_sales})"
                ),
                details={
                    "store_code": store_code,
                    "business_date": bdate,
                    "labor_cost": str(_money(labor_cost)),
                    "net_sales": str(_money(net_sales)),
                    "labor_pct": str(labor_pct),
                    "target_labor_pct": str(store.target_labor_pct),
                },
                metric_variance=excess_pct,
                dollar_impact=max(Decimal("0.00"), excess_dollars),
            )

    # Reconcile detected exceptions with persisted table (preserving operator triage state)
    existing_rows = {
        row.exception_id: row for row in session.execute(select(ReconciliationException)).scalars().all()
    }

    now = utc_now()
    for exc_id, payload in detected.items():
        existing = existing_rows.get(exc_id)
        if existing is None:
            session.add(
                ReconciliationException(
                    exception_id=exc_id,
                    period_end=str(payload["period_end"]),
                    store_code=str(payload["store_code"]),
                    concept_name=str(payload["concept_name"]),
                    category=str(payload["category"]),
                    severity=str(payload["severity"]),
                    status="OPEN",
                    ukg_employee_id=payload["ukg_employee_id"] if isinstance(payload["ukg_employee_id"], str) else None,
                    toast_employee_guid=(
                        payload["toast_employee_guid"] if isinstance(payload["toast_employee_guid"], str) else None
                    ),
                    toast_punch_id=payload["toast_punch_id"] if isinstance(payload["toast_punch_id"], str) else None,
                    metric_variance=Decimal(str(payload["metric_variance"])),
                    dollar_impact=Decimal(str(payload["dollar_impact"])),
                    summary=str(payload["summary"]),
                    details_json=str(payload["details_json"]),
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            existing.period_end = str(payload["period_end"])
            existing.store_code = str(payload["store_code"])
            existing.concept_name = str(payload["concept_name"])
            existing.severity = str(payload["severity"])
            existing.metric_variance = Decimal(str(payload["metric_variance"]))
            existing.dollar_impact = Decimal(str(payload["dollar_impact"]))
            existing.summary = str(payload["summary"])
            existing.details_json = str(payload["details_json"])
            existing.updated_at = now

    # Auto-resolve exceptions that no longer trigger (e.g., after a manual crosswalk override)
    for exc_id, existing in existing_rows.items():
        if exc_id not in detected and existing.status != "RESOLVED":
            existing.status = "RESOLVED"
            existing.resolved_by = "system-reconciler"
            existing.resolution_note = "Underlying variance cleared on reconciliation rerun"
            existing.updated_at = now

    session.commit()

    all_exceptions = list(session.execute(select(ReconciliationException)).scalars().all())
    by_cat: dict[str, int] = defaultdict(int)
    by_sev: dict[str, int] = defaultdict(int)
    open_count = 0
    for exc in all_exceptions:
        if exc.status != "RESOLVED":
            by_cat[exc.category] += 1
            by_sev[exc.severity] += 1
            open_count += 1

    unmapped_jobs = sum(1 for j in job_crosswalks.values() if not j.is_mapped)
    return ReconciliationSummary(
        employee_crosswalk_tiers=tier_counts,
        unmapped_job_codes=unmapped_jobs,
        borrowed_allocation_legs=leg_count,
        borrowed_gross_transfer=gross_transfer,
        borrowed_net_sum=net_sum,
        exceptions_by_category=dict(sorted(by_cat.items())),
        exceptions_by_severity=dict(sorted(by_sev.items())),
        open_exceptions=open_count,
    )


def apply_crosswalk_override(
    session: Session,
    entity_type: str,
    source_key: str,
    target_key: str,
    reason: str,
    actor: str = "operator",
) -> ReconciliationSummary:
    """Persist a manual employee or job-code crosswalk override, write audit trail, and re-reconcile."""
    if entity_type not in ("employee", "job_code"):
        raise ValueError(f"Unsupported entity_type: {entity_type!r}. Expected 'employee' or 'job_code'.")
    if not source_key.strip() or not target_key.strip():
        raise ValueError("source_key and target_key are required")

    if entity_type == "employee":
        emp = session.get(UkgEmployee, target_key)
        if emp is None:
            raise ValueError(f"Target UKG employee not found: {target_key}")
        before_cw = session.get(EmployeeCrosswalk, source_key)
        before_state = (
            {
                "ukg_employee_id": before_cw.ukg_employee_id,
                "confidence_tier": before_cw.confidence_tier,
                "match_method": before_cw.match_method,
            }
            if before_cw
            else None
        )
    else:
        before_job = session.get(JobCodeCrosswalk, source_key)
        before_state = (
            {
                "ukg_job_code": before_job.ukg_job_code,
                "is_mapped": before_job.is_mapped,
                "match_method": before_job.match_method,
            }
            if before_job
            else None
        )

    existing_override = session.execute(
        select(CrosswalkOverride).where(
            CrosswalkOverride.entity_type == entity_type,
            CrosswalkOverride.source_key == source_key,
        )
    ).scalars().first()

    if existing_override is None:
        session.add(
            CrosswalkOverride(
                entity_type=entity_type,
                source_key=source_key,
                target_key=target_key,
                reason=reason.strip() or "Manual operator override",
                actor=actor.strip() or "operator",
                created_at=utc_now(),
            )
        )
    else:
        existing_override.target_key = target_key
        existing_override.reason = reason.strip() or "Manual operator override"
        existing_override.actor = actor.strip() or "operator"
        existing_override.created_at = utc_now()

    session.add(
        AuditTrail(
            event_type="CROSSWALK_OVERRIDE_APPLIED",
            entity_type=entity_type,
            entity_key=source_key,
            actor=actor.strip() or "operator",
            before_json=json.dumps(before_state, sort_keys=True) if before_state is not None else None,
            after_json=json.dumps({"target_key": target_key, "match_method": "MANUAL_OVERRIDE"}, sort_keys=True),
            reason=reason.strip() or "Manual operator override",
            created_at=utc_now(),
        )
    )
    session.commit()
    return run_reconciliation(session)


def update_exception_status(
    session: Session,
    exception_id: str,
    status: str,
    resolution_note: str | None = None,
    actor: str = "operator",
) -> ReconciliationException:
    """Update triage status on a reconciliation exception and append an audit trail record."""
    normalized_status = status.strip().upper()
    if normalized_status not in ("OPEN", "ACKNOWLEDGED", "RESOLVED"):
        raise ValueError(f"Unsupported exception status: {status!r}")

    exc = session.get(ReconciliationException, exception_id)
    if exc is None:
        raise KeyError(f"Exception not found: {exception_id}")

    before_state = {
        "status": exc.status,
        "resolved_by": exc.resolved_by,
        "resolution_note": exc.resolution_note,
    }
    exc.status = normalized_status
    exc.resolved_by = actor.strip() or "operator" if normalized_status != "OPEN" else None
    exc.resolution_note = resolution_note
    exc.updated_at = utc_now()

    session.add(
        AuditTrail(
            event_type="EXCEPTION_TRIAGED",
            entity_type="reconciliation_exception",
            entity_key=exception_id,
            actor=actor.strip() or "operator",
            before_json=json.dumps(before_state, sort_keys=True),
            after_json=json.dumps(
                {
                    "status": exc.status,
                    "resolved_by": exc.resolved_by,
                    "resolution_note": exc.resolution_note,
                },
                sort_keys=True,
            ),
            reason=resolution_note,
            created_at=utc_now(),
        )
    )
    session.commit()
    return exc
