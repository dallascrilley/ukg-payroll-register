"""Multi-source content-hash tracked ingestion with idempotent upserts and row quarantine."""

from __future__ import annotations

import csv
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from register_bridge.generator import KNOWN_JOBS
from register_bridge.models import (
    IngestionBatch,
    JobCodeCrosswalk,
    QuarantinedRecord,
    Store,
    ToastDailySale,
    ToastPunch,
    UkgEmployee,
    UkgPayrollLine,
    utc_now,
)

TWO_PLACES = Decimal("0.01")


@dataclass(frozen=True)
class BatchResult:
    batch_id: str
    source_system: str
    source_type: str
    file_name: str
    content_hash: str
    status: str
    created: int
    updated: int
    unchanged: int
    quarantined: int


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def sha256_payload(payload: dict[str, object]) -> str:
    """Compute stable SHA-256 hex digest for a canonical JSON dict."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_decimal(raw: str | None, field: str) -> Decimal:
    text = (raw or "").strip()
    if not text:
        raise ValueError(f"{field} is empty")
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{field} is not a valid decimal: {text!r}") from exc
    if not value.is_finite():
        raise ValueError(f"{field} is not finite: {text!r}")
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _parse_int(raw: str | None, field: str) -> int:
    text = (raw or "").strip()
    if not text:
        raise ValueError(f"{field} is empty")
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"{field} is not a valid integer: {text!r}") from exc


def _parse_iso_date(raw: str | None, field: str, allow_empty: bool = False) -> str | None:
    text = (raw or "").strip()
    if not text:
        if allow_empty:
            return None
        raise ValueError(f"{field} is empty")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field} must be YYYY-MM-DD: {text!r}") from exc
    return parsed.isoformat()


def _require_str(raw: str | None, field: str) -> str:
    text = (raw or "").strip()
    if not text:
        raise ValueError(f"{field} is empty")
    return text


def _count_csv_rows(path: Path) -> int:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return sum(1 for _ in reader)


def _run_csv_batch(
    session: Session,
    csv_path: Path | str,
    source_system: str,
    source_type: str,
    required_columns: tuple[str, ...],
    row_handler: Callable[[dict[str, str | None], str], str],
) -> BatchResult:
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Ingestion file not found: {path}")

    content_hash = sha256_file(path)
    batch_id = f"batch-{uuid.uuid4().hex[:12]}"

    # Check if an identical completed batch for this source_type already exists
    prior = session.execute(
        select(IngestionBatch).where(
            IngestionBatch.source_type == source_type,
            IngestionBatch.content_hash == content_hash,
            IngestionBatch.status == "COMPLETED",
        )
    ).scalars().first()

    if prior is not None:
        row_total = _count_csv_rows(path)
        dup_batch = IngestionBatch(
            batch_id=batch_id,
            source_system=source_system,
            source_type=source_type,
            file_name=path.name,
            content_hash=content_hash,
            status="DUPLICATE_SKIPPED",
            created_count=0,
            updated_count=0,
            unchanged_count=row_total,
            quarantined_count=0,
            loaded_at=utc_now(),
        )
        session.add(dup_batch)
        session.commit()
        return BatchResult(
            batch_id=batch_id,
            source_system=source_system,
            source_type=source_type,
            file_name=path.name,
            content_hash=content_hash,
            status="DUPLICATE_SKIPPED",
            created=0,
            updated=0,
            unchanged=row_total,
            quarantined=0,
        )

    batch = IngestionBatch(
        batch_id=batch_id,
        source_system=source_system,
        source_type=source_type,
        file_name=path.name,
        content_hash=content_hash,
        status="RUNNING",
        loaded_at=utc_now(),
    )
    session.add(batch)
    session.flush()

    created = 0
    updated = 0
    unchanged = 0
    quarantined = 0

    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        missing = [col for col in required_columns if col not in fieldnames]
        if missing:
            batch.status = "FAILED"
            session.commit()
            raise ValueError(f"{path.name}: missing required columns: {', '.join(missing)}")

        for row_num, raw in enumerate(reader, start=2):
            try:
                outcome = row_handler(raw, batch_id)
            except ValueError as exc:
                quarantined += 1
                session.add(
                    QuarantinedRecord(
                        batch_id=batch_id,
                        source_type=source_type,
                        row_number=row_num,
                        raw_payload_json=json.dumps(raw, sort_keys=True),
                        error_reason=str(exc),
                        created_at=utc_now(),
                    )
                )
                continue

            if outcome == "created":
                created += 1
            elif outcome == "updated":
                updated += 1
            else:
                unchanged += 1

    batch.status = "COMPLETED"
    batch.created_count = created
    batch.updated_count = updated
    batch.unchanged_count = unchanged
    batch.quarantined_count = quarantined
    session.commit()

    return BatchResult(
        batch_id=batch_id,
        source_system=source_system,
        source_type=source_type,
        file_name=path.name,
        content_hash=content_hash,
        status="COMPLETED",
        created=created,
        updated=updated,
        unchanged=unchanged,
        quarantined=quarantined,
    )


def seed_default_job_crosswalk(session: Session) -> int:
    """Idempotently seed baseline known Toast-to-UKG job code mappings."""
    created = 0
    for job in KNOWN_JOBS:
        existing = session.get(JobCodeCrosswalk, job.toast_job_code)
        if existing is None:
            session.add(
                JobCodeCrosswalk(
                    toast_job_code=job.toast_job_code,
                    ukg_job_code=job.ukg_job_code,
                    job_title=job.job_title,
                    department=job.department,
                    match_method="SEED_TABLE",
                    is_mapped=True,
                    updated_at=utc_now(),
                )
            )
            created += 1
    session.commit()
    return created


def ingest_stores(session: Session, csv_path: Path | str) -> BatchResult:
    """Ingest store directory CSV idempotently."""
    required = ("StoreCode", "StoreName", "ConceptName", "Region", "TargetLaborPct")

    def handle_row(raw: dict[str, str | None], _batch_id: str) -> str:
        store_code = _require_str(raw.get("StoreCode"), "StoreCode")
        store_name = _require_str(raw.get("StoreName"), "StoreName")
        concept_name = _require_str(raw.get("ConceptName"), "ConceptName")
        region = _require_str(raw.get("Region"), "Region")
        target_labor = _parse_decimal(raw.get("TargetLaborPct"), "TargetLaborPct")
        if target_labor <= Decimal("0.00") or target_labor >= Decimal("100.00"):
            raise ValueError(f"TargetLaborPct out of range: {target_labor}")

        row_hash = sha256_payload(
            {
                "store_code": store_code,
                "store_name": store_name,
                "concept_name": concept_name,
                "region": region,
                "target_labor_pct": str(target_labor),
            }
        )
        existing = session.get(Store, store_code)
        if existing is None:
            session.add(
                Store(
                    store_code=store_code,
                    store_name=store_name,
                    concept_name=concept_name,
                    region=region,
                    target_labor_pct=target_labor,
                    row_hash=row_hash,
                )
            )
            return "created"
        if existing.row_hash == row_hash:
            return "unchanged"
        existing.store_name = store_name
        existing.concept_name = concept_name
        existing.region = region
        existing.target_labor_pct = target_labor
        existing.row_hash = row_hash
        return "updated"

    return _run_csv_batch(session, csv_path, "MASTER", "stores", required, handle_row)


def ingest_ukg_roster(session: Session, csv_path: Path | str) -> BatchResult:
    """Ingest a UKG HR roster snapshot CSV idempotently (preserving newest snapshot)."""
    required = (
        "EmployeeNumber", "PayrollId", "FirstName", "LastName", "Email",
        "HomeStoreCode", "JobCode", "PayRate", "Status", "HireDate", "SnapshotPeriod",
    )

    def handle_row(raw: dict[str, str | None], batch_id: str) -> str:
        emp_id = _require_str(raw.get("EmployeeNumber"), "EmployeeNumber")
        payroll_id = _require_str(raw.get("PayrollId"), "PayrollId")
        first_name = _require_str(raw.get("FirstName"), "FirstName")
        last_name = _require_str(raw.get("LastName"), "LastName")
        email = _require_str(raw.get("Email"), "Email").lower()
        home_store = _require_str(raw.get("HomeStoreCode"), "HomeStoreCode")
        job_code = _require_str(raw.get("JobCode"), "JobCode")
        pay_rate = _parse_decimal(raw.get("PayRate"), "PayRate")
        if pay_rate <= Decimal("0.00"):
            raise ValueError(f"PayRate must be positive: {pay_rate}")
        status = _require_str(raw.get("Status"), "Status").upper()
        if status not in ("ACTIVE", "TERMINATED", "LEAVE"):
            raise ValueError(f"Unsupported UKG Status: {status}")
        hire_date = _parse_iso_date(raw.get("HireDate"), "HireDate")
        assert hire_date is not None
        term_date = _parse_iso_date(raw.get("TerminationDate"), "TerminationDate", allow_empty=True)
        rehire_date = _parse_iso_date(raw.get("RehireDate"), "RehireDate", allow_empty=True)
        is_rehire = (raw.get("IsRehire") or "").strip().lower() in ("true", "1", "yes")
        snapshot_period = _parse_iso_date(raw.get("SnapshotPeriod"), "SnapshotPeriod")
        assert snapshot_period is not None

        row_hash = sha256_payload(
            {
                "ukg_employee_id": emp_id,
                "payroll_id": payroll_id,
                "first_name": first_name,
                "last_name": last_name,
                "email": email,
                "home_store_code": home_store,
                "job_code": job_code,
                "pay_rate": str(pay_rate),
                "status": status,
                "hire_date": hire_date,
                "termination_date": term_date,
                "rehire_date": rehire_date,
                "is_rehire": is_rehire,
                "snapshot_period": snapshot_period,
            }
        )
        existing = session.get(UkgEmployee, emp_id)
        if existing is None:
            session.add(
                UkgEmployee(
                    ukg_employee_id=emp_id,
                    payroll_id=payroll_id,
                    first_name=first_name,
                    last_name=last_name,
                    email=email,
                    home_store_code=home_store,
                    job_code=job_code,
                    pay_rate=pay_rate,
                    status=status,
                    hire_date=hire_date,
                    termination_date=term_date,
                    rehire_date=rehire_date,
                    is_rehire=is_rehire,
                    snapshot_period=snapshot_period,
                    batch_id=batch_id,
                    row_hash=row_hash,
                )
            )
            return "created"
        if existing.snapshot_period > snapshot_period or existing.row_hash == row_hash:
            return "unchanged"
        existing.payroll_id = payroll_id
        existing.first_name = first_name
        existing.last_name = last_name
        existing.email = email
        existing.home_store_code = home_store
        existing.job_code = job_code
        existing.pay_rate = pay_rate
        existing.status = status
        existing.hire_date = hire_date
        existing.termination_date = term_date
        existing.rehire_date = rehire_date
        existing.is_rehire = is_rehire
        existing.snapshot_period = snapshot_period
        existing.batch_id = batch_id
        existing.row_hash = row_hash
        return "updated"

    return _run_csv_batch(session, csv_path, "UKG", "ukg_roster", required, handle_row)


def ingest_ukg_payroll_register(session: Session, csv_path: Path | str) -> BatchResult:
    """Ingest a UKG payroll register CSV idempotently."""
    required = ("EmployeeNumber", "PayGroup", "EarningCode", "Hours", "Amount", "PeriodEnd", "OrgUnit")

    def handle_row(raw: dict[str, str | None], batch_id: str) -> str:
        emp_id = _require_str(raw.get("EmployeeNumber"), "EmployeeNumber")
        pay_group = _require_str(raw.get("PayGroup"), "PayGroup").upper()
        earning_code = _require_str(raw.get("EarningCode"), "EarningCode").upper()
        hours = _parse_decimal(raw.get("Hours"), "Hours")
        amount = _parse_decimal(raw.get("Amount"), "Amount")
        if hours < Decimal("0.00") or amount < Decimal("0.00"):
            raise ValueError("Hours and Amount must be non-negative")
        period_end = _parse_iso_date(raw.get("PeriodEnd"), "PeriodEnd")
        assert period_end is not None
        org_unit = _require_str(raw.get("OrgUnit"), "OrgUnit")
        effective_rate = (amount / hours).quantize(TWO_PLACES, rounding=ROUND_HALF_UP) if hours > Decimal("0.00") else Decimal("0.00")

        line_key = f"{emp_id}|{earning_code}|{period_end}|{org_unit}"
        row_hash = sha256_payload(
            {
                "line_key": line_key,
                "pay_group": pay_group,
                "hours": str(hours),
                "amount": str(amount),
                "effective_rate": str(effective_rate),
            }
        )
        existing = session.get(UkgPayrollLine, line_key)
        if existing is None:
            session.add(
                UkgPayrollLine(
                    line_key=line_key,
                    ukg_employee_id=emp_id,
                    pay_group=pay_group,
                    earning_code=earning_code,
                    hours=hours,
                    amount=amount,
                    effective_rate=effective_rate,
                    period_end=period_end,
                    home_store_code=org_unit,
                    batch_id=batch_id,
                    row_hash=row_hash,
                )
            )
            return "created"
        if existing.row_hash == row_hash:
            return "unchanged"
        existing.pay_group = pay_group
        existing.hours = hours
        existing.amount = amount
        existing.effective_rate = effective_rate
        existing.batch_id = batch_id
        existing.row_hash = row_hash
        return "updated"

    return _run_csv_batch(session, csv_path, "UKG", "ukg_payroll_register", required, handle_row)


def ingest_toast_punches(session: Session, csv_path: Path | str) -> BatchResult:
    """Ingest Toast POS timeclock punches CSV idempotently."""
    required = (
        "ToastPunchId", "ToastEmployeeGuid", "EmployeeName", "WorkStoreCode",
        "ToastJobCode", "BusinessDate", "PeriodEnd", "InTime", "OutTime",
        "RegularHours", "OvertimeHours", "HourlyRate", "DeclaredTips",
    )
    existing_by_id = {
        row.toast_punch_id: row for row in session.execute(select(ToastPunch)).scalars().all()
    }

    def handle_row(raw: dict[str, str | None], batch_id: str) -> str:
        punch_id = _require_str(raw.get("ToastPunchId"), "ToastPunchId")
        emp_guid = _require_str(raw.get("ToastEmployeeGuid"), "ToastEmployeeGuid")
        payroll_id = (raw.get("PayrollId") or "").strip() or None
        emp_name = _require_str(raw.get("EmployeeName"), "EmployeeName")
        emp_email = (raw.get("EmployeeEmail") or "").strip().lower() or None
        work_store = _require_str(raw.get("WorkStoreCode"), "WorkStoreCode")
        toast_job = _require_str(raw.get("ToastJobCode"), "ToastJobCode")
        business_date = _parse_iso_date(raw.get("BusinessDate"), "BusinessDate")
        assert business_date is not None
        period_end = _parse_iso_date(raw.get("PeriodEnd"), "PeriodEnd")
        assert period_end is not None
        in_time = _require_str(raw.get("InTime"), "InTime")
        out_time = _require_str(raw.get("OutTime"), "OutTime")
        reg_hours = _parse_decimal(raw.get("RegularHours"), "RegularHours")
        ot_hours = _parse_decimal(raw.get("OvertimeHours"), "OvertimeHours")
        hourly_rate = _parse_decimal(raw.get("HourlyRate"), "HourlyRate")
        tips = _parse_decimal(raw.get("DeclaredTips"), "DeclaredTips")
        if reg_hours < Decimal("0.00") or ot_hours < Decimal("0.00") or hourly_rate <= Decimal("0.00"):
            raise ValueError("Invalid negative hours or non-positive hourly rate")

        row_hash = sha256_payload(
            {
                "toast_punch_id": punch_id,
                "toast_employee_guid": emp_guid,
                "payroll_id": payroll_id,
                "employee_name": emp_name,
                "employee_email": emp_email,
                "work_store_code": work_store,
                "toast_job_code": toast_job,
                "business_date": business_date,
                "period_end": period_end,
                "in_time": in_time,
                "out_time": out_time,
                "regular_hours": str(reg_hours),
                "overtime_hours": str(ot_hours),
                "hourly_rate": str(hourly_rate),
                "declared_tips": str(tips),
            }
        )
        existing = existing_by_id.get(punch_id)
        if existing is None:
            record = ToastPunch(
                toast_punch_id=punch_id,
                toast_employee_guid=emp_guid,
                payroll_id=payroll_id,
                employee_name=emp_name,
                employee_email=emp_email,
                work_store_code=work_store,
                toast_job_code=toast_job,
                business_date=business_date,
                period_end=period_end,
                in_time=in_time,
                out_time=out_time,
                regular_hours=reg_hours,
                overtime_hours=ot_hours,
                hourly_rate=hourly_rate,
                declared_tips=tips,
                batch_id=batch_id,
                row_hash=row_hash,
            )
            session.add(record)
            existing_by_id[punch_id] = record
            return "created"
        if existing.row_hash == row_hash:
            return "unchanged"
        existing.toast_employee_guid = emp_guid
        existing.payroll_id = payroll_id
        existing.employee_name = emp_name
        existing.employee_email = emp_email
        existing.work_store_code = work_store
        existing.toast_job_code = toast_job
        existing.business_date = business_date
        existing.period_end = period_end
        existing.in_time = in_time
        existing.out_time = out_time
        existing.regular_hours = reg_hours
        existing.overtime_hours = ot_hours
        existing.hourly_rate = hourly_rate
        existing.declared_tips = tips
        existing.batch_id = batch_id
        existing.row_hash = row_hash
        return "updated"

    return _run_csv_batch(session, csv_path, "TOAST", "toast_punches", required, handle_row)


def ingest_toast_sales(session: Session, csv_path: Path | str) -> BatchResult:
    """Ingest daily Toast POS net sales by store and daypart idempotently."""
    required = ("StoreCode", "BusinessDate", "PeriodEnd", "Daypart", "NetSales", "GrossSales", "CheckCount", "GuestCount")
    existing_by_key = {
        row.sales_key: row for row in session.execute(select(ToastDailySale)).scalars().all()
    }

    def handle_row(raw: dict[str, str | None], batch_id: str) -> str:
        store_code = _require_str(raw.get("StoreCode"), "StoreCode")
        business_date = _parse_iso_date(raw.get("BusinessDate"), "BusinessDate")
        assert business_date is not None
        period_end = _parse_iso_date(raw.get("PeriodEnd"), "PeriodEnd")
        assert period_end is not None
        daypart = _require_str(raw.get("Daypart"), "Daypart").upper()
        net_sales = _parse_decimal(raw.get("NetSales"), "NetSales")
        gross_sales = _parse_decimal(raw.get("GrossSales"), "GrossSales")
        check_count = _parse_int(raw.get("CheckCount"), "CheckCount")
        guest_count = _parse_int(raw.get("GuestCount"), "GuestCount")
        if net_sales < Decimal("0.00") or gross_sales < Decimal("0.00") or check_count < 0 or guest_count < 0:
            raise ValueError("Sales and guest counts must be non-negative")

        sales_key = f"{store_code}|{business_date}|{daypart}"
        row_hash = sha256_payload(
            {
                "sales_key": sales_key,
                "period_end": period_end,
                "net_sales": str(net_sales),
                "gross_sales": str(gross_sales),
                "check_count": check_count,
                "guest_count": guest_count,
            }
        )
        existing = existing_by_key.get(sales_key)
        if existing is None:
            record = ToastDailySale(
                sales_key=sales_key,
                store_code=store_code,
                business_date=business_date,
                period_end=period_end,
                daypart=daypart,
                net_sales=net_sales,
                gross_sales=gross_sales,
                check_count=check_count,
                guest_count=guest_count,
                batch_id=batch_id,
                row_hash=row_hash,
            )
            session.add(record)
            existing_by_key[sales_key] = record
            return "created"
        if existing.row_hash == row_hash:
            return "unchanged"
        existing.period_end = period_end
        existing.net_sales = net_sales
        existing.gross_sales = gross_sales
        existing.check_count = check_count
        existing.guest_count = guest_count
        existing.batch_id = batch_id
        existing.row_hash = row_hash
        return "updated"

    return _run_csv_batch(session, csv_path, "TOAST", "toast_sales", required, handle_row)


def ingest_fixture_directory(session: Session, fixture_dir: Path | str) -> list[BatchResult]:
    """Ingest an entire generated fixture directory in canonical dependency order."""
    root = Path(fixture_dir)
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Expected manifest.json in {root}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest["files"]

    seed_default_job_crosswalk(session)

    results: list[BatchResult] = []
    for name in files["stores"]:
        results.append(ingest_stores(session, root / name))
    for name in files["ukg_roster"]:
        results.append(ingest_ukg_roster(session, root / name))
    for name in files["ukg_payroll_register"]:
        results.append(ingest_ukg_payroll_register(session, root / name))
    for name in files["toast_punches"]:
        results.append(ingest_toast_punches(session, root / name))
    for name in files["toast_sales"]:
        results.append(ingest_toast_sales(session, root / name))
    return results
