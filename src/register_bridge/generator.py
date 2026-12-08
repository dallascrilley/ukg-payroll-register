"""Deterministic synthetic multi-store hospitality dataset generator.

Generates synthetic UKG roster snapshots, UKG payroll register CSVs (including a
duplicate batch export), Toast POS timeclock punches, and daily Toast net sales
across 3 fictional restaurant concepts, 8 stores, 120 employees, and 4 biweekly
pay periods.
"""

from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

DEFAULT_SEED = 20261208
TWO_PLACES = Decimal("0.01")


@dataclass(frozen=True)
class StoreSpec:
    store_code: str
    store_name: str
    concept_name: str
    region: str
    target_labor_pct: Decimal
    daily_base_sales: Decimal


@dataclass(frozen=True)
class JobSpec:
    toast_job_code: str
    ukg_job_code: str
    job_title: str
    department: str
    base_rate: Decimal


@dataclass(frozen=True)
class PayPeriodSpec:
    index: int
    start_date: date
    end_date: date


@dataclass(frozen=True)
class GeneratedManifest:
    out_dir: Path
    seed: int
    employee_count: int
    store_count: int
    concept_count: int
    period_count: int
    toast_punch_count: int
    toast_sales_count: int
    ukg_payroll_line_count: int
    seeded_anomalies: dict[str, int]
    files: dict[str, list[str]]


STORES: tuple[StoreSpec, ...] = (
    StoreSpec("OE-DAL-01", "Oak & Ember - Uptown Dallas", "Oak & Ember", "South", Decimal("26.00"), Decimal("8200.00")),
    StoreSpec("OE-AUS-02", "Oak & Ember - South Congress", "Oak & Ember", "South", Decimal("26.50"), Decimal("7900.00")),
    StoreSpec("OE-HOU-03", "Oak & Ember - River Oaks", "Oak & Ember", "South", Decimal("26.00"), Decimal("8100.00")),
    StoreSpec("CV-DAL-01", "Copper Vine - Plano Legacy", "Copper Vine", "South", Decimal("25.00"), Decimal("8500.00")),
    StoreSpec("CV-NSH-02", "Copper Vine - Nashville Gulch", "Copper Vine", "Southeast", Decimal("25.50"), Decimal("8000.00")),
    StoreSpec("CV-MIA-03", "Copper Vine - Brickell", "Copper Vine", "Southeast", Decimal("27.00"), Decimal("8400.00")),
    StoreSpec("CFH-DAL-01", "Central Food Hall - Legacy Market", "Central Food Hall", "South", Decimal("24.00"), Decimal("8900.00")),
    StoreSpec("CFH-NYC-02", "Central Food Hall - Hudson Commons", "Central Food Hall", "Northeast", Decimal("28.00"), Decimal("8700.00")),
)

KNOWN_JOBS: tuple[JobSpec, ...] = (
    JobSpec("LINE_COOK", "UKG-BOH-COOK", "Line Cook", "BOH", Decimal("21.50")),
    JobSpec("PREP_COOK", "UKG-BOH-PREP", "Prep Cook", "BOH", Decimal("18.50")),
    JobSpec("SOUS_CHEF", "UKG-BOH-SOUS", "Sous Chef", "BOH", Decimal("28.00")),
    JobSpec("DISHWASHER", "UKG-BOH-DISH", "Dishwasher", "BOH", Decimal("16.50")),
    JobSpec("SERVER", "UKG-FOH-SERV", "Server", "FOH", Decimal("12.50")),
    JobSpec("BARTENDER", "UKG-FOH-BAR", "Bartender", "FOH", Decimal("15.50")),
    JobSpec("HOST", "UKG-FOH-HOST", "Host", "FOH", Decimal("15.00")),
    JobSpec("SHIFT_LEAD", "UKG-OPS-LEAD", "Shift Lead", "OPS", Decimal("24.00")),
)

UNMAPPED_TOAST_JOBS: tuple[str, ...] = (
    "TOAST_EVENT_RUNNER",
    "TOAST_PATIO_EXPEDITER",
)

PAY_PERIODS: tuple[PayPeriodSpec, ...] = (
    PayPeriodSpec(1, date(2026, 9, 28), date(2026, 10, 11)),
    PayPeriodSpec(2, date(2026, 10, 12), date(2026, 10, 25)),
    PayPeriodSpec(3, date(2026, 10, 26), date(2026, 11, 8)),
    PayPeriodSpec(4, date(2026, 11, 9), date(2026, 11, 22)),
)

FIRST_NAMES: tuple[str, ...] = (
    "Avery", "Jordan", "Morgan", "Taylor", "Riley", "Casey", "Quinn", "Devon",
    "Elena", "Mateo", "Sofia", "Lucas", "Nadia", "Caleb", "Maya", "Owen",
    "Priya", "Ethan", "Chloe", "Diego", "Hannah", "Isaac", "Tessa", "Noah",
    "Amara", "Gavin", "Layla", "Miles", "Zoe", "Roman",
)

LAST_NAMES: tuple[str, ...] = (
    "Alvarez", "Bennett", "Castillo", "Delgado", "Ellis", "Foster", "Garcia", "Hayes",
    "Ibarra", "Jenkins", "Kim", "Lawson", "Mendez", "Navarro", "Ortiz", "Patel",
    "Quintero", "Reyes", "Sanders", "Torres", "Vargas", "Walker", "Xu", "Young",
)

DAYPART_SHARES: tuple[tuple[str, Decimal], ...] = (
    ("LUNCH", Decimal("0.32")),
    ("DINNER", Decimal("0.54")),
    ("LATE_NIGHT", Decimal("0.14")),
)

SISTER_STORE_MAP: dict[str, tuple[str, ...]] = {
    "OE-DAL-01": ("CV-DAL-01", "CFH-DAL-01", "OE-AUS-02"),
    "OE-AUS-02": ("OE-DAL-01", "OE-HOU-03"),
    "OE-HOU-03": ("OE-AUS-02", "OE-DAL-01"),
    "CV-DAL-01": ("OE-DAL-01", "CFH-DAL-01"),
    "CV-NSH-02": ("CV-MIA-03", "CV-DAL-01"),
    "CV-MIA-03": ("CV-NSH-02", "CFH-NYC-02"),
    "CFH-DAL-01": ("OE-DAL-01", "CV-DAL-01"),
    "CFH-NYC-02": ("CV-MIA-03", "CFH-DAL-01"),
}


def _money(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def generate_hospitality_fixtures(out_dir: Path | str, seed: int = DEFAULT_SEED) -> GeneratedManifest:
    """Generate deterministic multi-store UKG & Toast synthetic CSV fixtures."""
    rng = random.Random(seed)
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)

    # 1. Stores CSV
    stores_path = target / "stores.csv"
    store_rows = [
        {
            "StoreCode": s.store_code,
            "StoreName": s.store_name,
            "ConceptName": s.concept_name,
            "Region": s.region,
            "TargetLaborPct": str(s.target_labor_pct),
        }
        for s in STORES
    ]
    _write_csv(
        stores_path,
        ["StoreCode", "StoreName", "ConceptName", "Region", "TargetLaborPct"],
        store_rows,
    )

    # 2. Build 120 synthetic employees (15 per store across 8 stores)
    employees: list[dict[str, object]] = []
    for idx in range(120):
        emp_num = 1001 + idx
        store = STORES[idx // 15]
        job = KNOWN_JOBS[idx % len(KNOWN_JOBS)]
        first = FIRST_NAMES[idx % len(FIRST_NAMES)]
        last = LAST_NAMES[(idx // len(FIRST_NAMES) * 5 + idx) % len(LAST_NAMES)]
        rate_offset = Decimal(str(rng.choice([0, 0.5, 1.0, 1.5, 2.0])))
        base_rate = _money(job.base_rate + rate_offset)
        hire_days_ago = 120 + (idx * 7) % 600
        hire_dt = date(2026, 9, 28) - timedelta(days=hire_days_ago)

        employees.append(
            {
                "idx": idx,
                "ukg_employee_id": f"UKG-{emp_num}",
                "payroll_id": f"PR-{emp_num}",
                "toast_guid": f"toast-emp-{emp_num}",
                "first_name": first,
                "last_name": last,
                "email": f"{first.lower()}.{last.lower()}.{emp_num}@hospitality-demo.example",
                "home_store_code": store.store_code,
                "job": job,
                "base_rate": base_rate,
                "hire_date": hire_dt,
            }
        )

    # Assign deterministic anomaly cohorts (non-overlapping indices so each cohort is clean and verifiable)
    rehire_indices = {2, 19, 41, 77}                  # 4 rehires
    post_term_indices = {5, 23, 52, 83, 108}          # 5 terminated employees with post-term punches
    rate_drift_indices = {8, 17, 31, 46, 62, 74, 91, 112}  # 8 pay-rate drift employees
    unmapped_job_indices = {11, 28, 49, 67, 88, 104}  # 6 employees with unmapped Toast job codes
    email_only_indices = {14, 34, 55, 71, 95, 115}    # 6 MEDIUM-confidence email matches
    name_store_indices = {16, 38, 59, 81, 101}        # 5 LOW-confidence name+home-store matches
    unmapped_emp_indices = {20, 44, 79, 110}          # 4 UNMAPPED Toast GUIDs requiring manual override
    hours_var_indices = {9, 26, 51, 68, 93, 114}      # 6 UKG-vs-Toast hours/OT variance employees
    borrowed_indices = {
        0, 3, 7, 12, 18, 22, 27, 33, 37, 42, 47, 53, 58, 63,
        69, 73, 78, 84, 89, 94, 99, 103, 109, 116,
    }                                                 # 24 employees who pick up sister-store shifts

    roster_files: list[str] = []
    register_files: list[str] = []
    punch_files: list[str] = []

    total_punches = 0
    total_ukg_lines = 0
    seeded_counts = {
        "borrowed_store_punches": 0,
        "rehire_employees": len(rehire_indices),
        "post_termination_punches": 0,
        "pay_rate_drift_punches": 0,
        "unmapped_job_code_punches": 0,
        "email_fallback_employees": len(email_only_indices),
        "name_store_fallback_employees": len(name_store_indices),
        "unmapped_employees": len(unmapped_emp_indices),
        "hours_variance_employees": len(hours_var_indices),
        "duplicate_batch_files": 1,
    }

    punch_seq = 1
    p4_register_path: Path | None = None

    for period in PAY_PERIODS:
        period_end_str = period.end_date.isoformat()
        roster_rows: list[dict[str, str]] = []
        punch_rows: list[dict[str, str]] = []
        register_rows: list[dict[str, str]] = []

        for emp in employees:
            idx = int(emp["idx"])
            ukg_id = str(emp["ukg_employee_id"])
            payroll_id = str(emp["payroll_id"])
            toast_guid = str(emp["toast_guid"])
            first_name = str(emp["first_name"])
            last_name = str(emp["last_name"])
            full_name = f"{first_name} {last_name}"
            email = str(emp["email"])
            home_store = str(emp["home_store_code"])
            job = emp["job"]
            assert isinstance(job, JobSpec)
            ukg_rate = Decimal(str(emp["base_rate"]))
            hire_dt = emp["hire_date"]
            assert isinstance(hire_dt, date)

            # Determine UKG status, termination, rehire, and active rate for this period
            status = "ACTIVE"
            term_str = ""
            rehire_str = ""
            is_rehire_str = "false"
            active_guid = toast_guid

            if idx in rehire_indices:
                if period.index == 1:
                    status = "TERMINATED"
                    term_str = "2026-10-10"
                elif period.index == 2:
                    status = "TERMINATED"
                    term_str = "2026-10-10"
                else:
                    status = "ACTIVE"
                    term_str = "2026-10-10"
                    rehire_str = "2026-10-26"
                    is_rehire_str = "true"
                    ukg_rate = _money(ukg_rate + Decimal("1.25"))
                    active_guid = f"{toast_guid}-r2"
            elif idx in post_term_indices:
                term_day = date(2026, 10, 18) if idx < 60 else date(2026, 11, 1)
                if period.end_date >= term_day:
                    status = "TERMINATED"
                    term_str = term_day.isoformat()

            roster_rows.append(
                {
                    "EmployeeNumber": ukg_id,
                    "PayrollId": payroll_id,
                    "FirstName": first_name,
                    "LastName": last_name,
                    "Email": email,
                    "HomeStoreCode": home_store,
                    "JobCode": job.ukg_job_code,
                    "PayRate": str(ukg_rate),
                    "Status": status,
                    "HireDate": hire_dt.isoformat(),
                    "TerminationDate": term_str,
                    "RehireDate": rehire_str,
                    "IsRehire": is_rehire_str,
                    "SnapshotPeriod": period_end_str,
                }
            )

            # Determine Toast identity presentation for crosswalk confidence tiers
            punch_guid = active_guid
            punch_payroll_id = payroll_id
            punch_email = email
            punch_name = full_name

            if idx in email_only_indices:
                punch_payroll_id = ""
            elif idx in name_store_indices:
                punch_payroll_id = ""
                punch_email = f"{first_name.lower()}.{idx}@personal-mail.example"
            elif idx in unmapped_emp_indices:
                punch_guid = f"toast-unmapped-{1001 + idx}"
                punch_payroll_id = ""
                punch_email = f"unlinked.staff.{idx}@unknown-mail.example"
                punch_name = f"{first_name[0]}. {last_name} (Temp)"

            # Skip shifts during Period 2 for rehired employees while terminated
            if idx in rehire_indices and period.index == 2:
                continue

            # Generate 9 to 10 shifts across the 14-day biweekly period
            emp_reg_hours = Decimal("0.00")
            emp_ot_hours = Decimal("0.00")

            # Choose 9 or 10 working days in this 14-day period
            work_day_offsets = sorted(rng.sample(range(14), k=10 if idx % 3 == 0 else 9))

            # Track weekly hours (week 1: offsets 0..6, week 2: offsets 7..13)
            week_hours = {0: Decimal("0.00"), 1: Decimal("0.00")}

            for offset in work_day_offsets:
                bdate = period.start_date + timedelta(days=offset)

                # For terminated post_term_indices: skip normal shifts after termination; add explicit post-term punch below
                if idx in post_term_indices and term_str and bdate.isoformat() > term_str:
                    continue
                if idx in rehire_indices and period.index == 1 and bdate.isoformat() > "2026-10-10":
                    continue

                week_bucket = 0 if offset < 7 else 1
                shift_len = Decimal(str(rng.choice(["7.50", "8.00", "8.25", "8.50", "9.00"])))
                prev_week_hrs = week_hours[week_bucket]
                if prev_week_hrs >= Decimal("40.00"):
                    reg_h = Decimal("0.00")
                    ot_h = shift_len
                elif prev_week_hrs + shift_len > Decimal("40.00"):
                    reg_h = _money(Decimal("40.00") - prev_week_hrs)
                    ot_h = _money(shift_len - reg_h)
                else:
                    reg_h = shift_len
                    ot_h = Decimal("0.00")
                week_hours[week_bucket] = prev_week_hrs + shift_len

                # Decide work store (borrowed labor shifts)
                work_store = home_store
                if idx in borrowed_indices and offset in (4, 11):
                    sisters = SISTER_STORE_MAP[home_store]
                    work_store = sisters[(idx + period.index) % len(sisters)]
                    seeded_counts["borrowed_store_punches"] += 1

                # Decide Toast job code (seeded unmapped job codes in periods 3 & 4)
                toast_job = job.toast_job_code
                if idx in unmapped_job_indices and period.index >= 3 and offset == work_day_offsets[0]:
                    toast_job = UNMAPPED_TOAST_JOBS[idx % len(UNMAPPED_TOAST_JOBS)]
                    seeded_counts["unmapped_job_code_punches"] += 1

                # Decide Toast punch hourly rate (seeded pay-rate drift in periods 3 & 4)
                punch_rate = ukg_rate
                if idx in rate_drift_indices and period.index >= 3:
                    drift = Decimal("1.50") if idx % 2 == 0 else Decimal("-0.75")
                    punch_rate = _money(ukg_rate + drift)
                    seeded_counts["pay_rate_drift_punches"] += 1

                tips = Decimal("0.00")
                if job.department == "FOH":
                    tips = _money(Decimal(str(rng.randint(65, 195))))

                start_hour = 10 if offset % 2 == 0 else 15
                end_hour = min(23, start_hour + int(shift_len))
                punch_id = f"TP-{period.index}-{punch_seq:05d}"
                punch_seq += 1

                punch_rows.append(
                    {
                        "ToastPunchId": punch_id,
                        "ToastEmployeeGuid": punch_guid,
                        "PayrollId": punch_payroll_id,
                        "EmployeeName": punch_name,
                        "EmployeeEmail": punch_email,
                        "WorkStoreCode": work_store,
                        "ToastJobCode": toast_job,
                        "BusinessDate": bdate.isoformat(),
                        "PeriodEnd": period_end_str,
                        "InTime": f"{bdate.isoformat()}T{start_hour:02d}:00:00",
                        "OutTime": f"{bdate.isoformat()}T{end_hour:02d}:30:00",
                        "RegularHours": str(reg_h),
                        "OvertimeHours": str(ot_h),
                        "HourlyRate": str(punch_rate),
                        "DeclaredTips": str(tips),
                    }
                )
                total_punches += 1
                emp_reg_hours += reg_h
                emp_ot_hours += ot_h

            # Seed explicit post-termination punches for post_term_indices after their termination date
            if idx in post_term_indices and term_str:
                term_dt = date.fromisoformat(term_str)
                post_dt = term_dt + timedelta(days=3)
                if period.start_date <= post_dt <= period.end_date:
                    punch_id = f"TP-{period.index}-{punch_seq:05d}"
                    punch_seq += 1
                    punch_rows.append(
                        {
                            "ToastPunchId": punch_id,
                            "ToastEmployeeGuid": punch_guid,
                            "PayrollId": punch_payroll_id,
                            "EmployeeName": punch_name,
                            "EmployeeEmail": punch_email,
                            "WorkStoreCode": home_store,
                            "ToastJobCode": job.toast_job_code,
                            "BusinessDate": post_dt.isoformat(),
                            "PeriodEnd": period_end_str,
                            "InTime": f"{post_dt.isoformat()}T16:00:00",
                            "OutTime": f"{post_dt.isoformat()}T22:00:00",
                            "RegularHours": "6.00",
                            "OvertimeHours": "0.00",
                            "HourlyRate": str(ukg_rate),
                            "DeclaredTips": "0.00",
                        }
                    )
                    total_punches += 1
                    seeded_counts["post_termination_punches"] += 1

            # Build UKG payroll register lines for this employee in this period (always charged to home_store in UKG)
            paid_reg_hours = emp_reg_hours
            paid_ot_hours = emp_ot_hours

            # Seed hours / overtime variance in Period 4 for hours_var_indices
            if idx in hours_var_indices and period.index == 4:
                paid_reg_hours = _money(paid_reg_hours + Decimal("4.50"))
                if paid_ot_hours > Decimal("0.00"):
                    paid_ot_hours = Decimal("0.00")
                else:
                    # Also ensure an OT anomaly on half of this cohort
                    if idx % 2 == 0:
                        paid_ot_hours = Decimal("0.00")

            if paid_reg_hours > Decimal("0.00"):
                reg_amount = _money(paid_reg_hours * ukg_rate)
                register_rows.append(
                    {
                        "EmployeeNumber": ukg_id,
                        "PayGroup": "BIWEEKLY",
                        "EarningCode": "REG",
                        "Hours": str(_money(paid_reg_hours)),
                        "Amount": str(reg_amount),
                        "PeriodEnd": period_end_str,
                        "OrgUnit": home_store,
                    }
                )
                total_ukg_lines += 1

            if paid_ot_hours > Decimal("0.00"):
                ot_rate = _money(ukg_rate * Decimal("1.50"))
                ot_amount = _money(paid_ot_hours * ot_rate)
                register_rows.append(
                    {
                        "EmployeeNumber": ukg_id,
                        "PayGroup": "BIWEEKLY",
                        "EarningCode": "OT",
                        "Hours": str(_money(paid_ot_hours)),
                        "Amount": str(ot_amount),
                        "PeriodEnd": period_end_str,
                        "OrgUnit": home_store,
                    }
                )
                total_ukg_lines += 1

        roster_path = target / f"ukg_roster_p{period.index}.csv"
        _write_csv(
            roster_path,
            [
                "EmployeeNumber", "PayrollId", "FirstName", "LastName", "Email",
                "HomeStoreCode", "JobCode", "PayRate", "Status", "HireDate",
                "TerminationDate", "RehireDate", "IsRehire", "SnapshotPeriod",
            ],
            roster_rows,
        )
        roster_files.append(roster_path.name)

        punch_path = target / f"toast_punches_p{period.index}.csv"
        _write_csv(
            punch_path,
            [
                "ToastPunchId", "ToastEmployeeGuid", "PayrollId", "EmployeeName", "EmployeeEmail",
                "WorkStoreCode", "ToastJobCode", "BusinessDate", "PeriodEnd",
                "InTime", "OutTime", "RegularHours", "OvertimeHours", "HourlyRate", "DeclaredTips",
            ],
            punch_rows,
        )
        punch_files.append(punch_path.name)

        register_path = target / f"ukg_payroll_register_p{period.index}.csv"
        _write_csv(
            register_path,
            ["EmployeeNumber", "PayGroup", "EarningCode", "Hours", "Amount", "PeriodEnd", "OrgUnit"],
            register_rows,
        )
        register_files.append(register_path.name)
        if period.index == 4:
            p4_register_path = register_path

    # Create intentional duplicate batch export of Period 4 payroll register
    duplicate_register_path = target / "ukg_payroll_register_p4_duplicate.csv"
    assert p4_register_path is not None
    duplicate_register_path.write_bytes(p4_register_path.read_bytes())
    register_files.append(duplicate_register_path.name)

    # 3. Daily Toast Net Sales by Store & Daypart across all 56 days
    sales_rows: list[dict[str, str]] = []
    for period in PAY_PERIODS:
        period_end_str = period.end_date.isoformat()
        for day_offset in range(14):
            bdate = period.start_date + timedelta(days=day_offset)
            weekday = bdate.weekday()  # 0=Mon .. 6=Sun
            # Realistic restaurant day-of-week sales curve
            dow_multiplier = {
                0: Decimal("0.74"),  # Mon (slowest -> realistic labor % pressure)
                1: Decimal("0.80"),  # Tue
                2: Decimal("0.88"),  # Wed
                3: Decimal("0.98"),  # Thu
                4: Decimal("1.32"),  # Fri
                5: Decimal("1.42"),  # Sat
                6: Decimal("1.08"),  # Sun
            }[weekday]
            for store in STORES:
                noise = Decimal(str(rng.uniform(0.93, 1.07))).quantize(Decimal("0.001"))
                # Seed a deliberate slow weather day on 2026-11-16 at OE-AUS-02 and CV-MIA-03 for labor % breach
                weather_dip = Decimal("0.58") if (bdate == date(2026, 11, 16) and store.store_code in ("OE-AUS-02", "CV-MIA-03")) else Decimal("1.00")
                day_total = _money(store.daily_base_sales * dow_multiplier * noise * weather_dip)
                for daypart, share in DAYPART_SHARES:
                    net_sales = _money(day_total * share)
                    gross_sales = _money(net_sales * Decimal("1.06"))
                    avg_check = Decimal("46.00") if store.concept_name != "Central Food Hall" else Decimal("24.00")
                    checks = max(12, int((net_sales / avg_check).to_integral_value(rounding=ROUND_HALF_UP)))
                    guests = int(checks * 1.9)
                    sales_rows.append(
                        {
                            "StoreCode": store.store_code,
                            "BusinessDate": bdate.isoformat(),
                            "PeriodEnd": period_end_str,
                            "Daypart": daypart,
                            "NetSales": str(net_sales),
                            "GrossSales": str(gross_sales),
                            "CheckCount": str(checks),
                            "GuestCount": str(guests),
                        }
                    )

    sales_path = target / "toast_sales_daily.csv"
    _write_csv(
        sales_path,
        ["StoreCode", "BusinessDate", "PeriodEnd", "Daypart", "NetSales", "GrossSales", "CheckCount", "GuestCount"],
        sales_rows,
    )

    manifest = GeneratedManifest(
        out_dir=target,
        seed=seed,
        employee_count=len(employees),
        store_count=len(STORES),
        concept_count=len({s.concept_name for s in STORES}),
        period_count=len(PAY_PERIODS),
        toast_punch_count=total_punches,
        toast_sales_count=len(sales_rows),
        ukg_payroll_line_count=total_ukg_lines,
        seeded_anomalies=seeded_counts,
        files={
            "stores": [stores_path.name],
            "ukg_roster": roster_files,
            "ukg_payroll_register": register_files,
            "toast_punches": punch_files,
            "toast_sales": [sales_path.name],
        },
    )

    manifest_path = target / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "seed": manifest.seed,
                "employee_count": manifest.employee_count,
                "store_count": manifest.store_count,
                "concept_count": manifest.concept_count,
                "period_count": manifest.period_count,
                "toast_punch_count": manifest.toast_punch_count,
                "toast_sales_count": manifest.toast_sales_count,
                "ukg_payroll_line_count": manifest.ukg_payroll_line_count,
                "seeded_anomalies": manifest.seeded_anomalies,
                "files": manifest.files,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return manifest
