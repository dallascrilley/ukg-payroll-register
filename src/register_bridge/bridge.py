"""Parse a synthetic payroll register and store earning lines in SQLite."""

from __future__ import annotations

import csv
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

REQUIRED_COLUMNS = (
    "EmployeeNumber",
    "PayGroup",
    "EarningCode",
    "Hours",
    "Amount",
    "PeriodEnd",
    "OrgUnit",
)

CREATE_EARNING_LINES = """
CREATE TABLE IF NOT EXISTS earning_lines (
    employee_number TEXT NOT NULL,
    pay_group TEXT NOT NULL,
    earning_code TEXT NOT NULL,
    hours TEXT NOT NULL,
    amount TEXT NOT NULL,
    period_end TEXT NOT NULL,
    org_unit TEXT NOT NULL,
    PRIMARY KEY (employee_number, earning_code, period_end)
)
"""


class RegisterError(ValueError):
    """A register row or file failed validation."""


def load_register(csv_path: Path | str, db_path: Path | str) -> int:
    """Insert earning lines from a synthetic register CSV.

    Returns the number of earning lines stored after the load. A repeated load
    of the same employee, earning code, and period does not add a second row.
    """
    path = Path(csv_path)
    rows = _read_rows(path)
    database = Path(db_path)
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.execute(CREATE_EARNING_LINES)
        connection.executemany(
            """
            INSERT INTO earning_lines (
                employee_number, pay_group, earning_code, hours, amount, period_end, org_unit
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(employee_number, earning_code, period_end) DO NOTHING
            """,
            rows,
        )
        connection.commit()
        written = connection.execute("SELECT COUNT(*) FROM earning_lines").fetchone()
    if written is None:
        return 0
    return int(written[0])


def _read_rows(path: Path) -> list[tuple[str, str, str, str, str, str, str]]:
    if not path.is_file():
        raise RegisterError(f"register file not found: {path}")
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        missing = [name for name in REQUIRED_COLUMNS if name not in fieldnames]
        if missing:
            raise RegisterError(f"missing columns: {', '.join(missing)}")
        rows: list[tuple[str, str, str, str, str, str, str]] = []
        for line_number, raw in enumerate(reader, start=2):
            rows.append(_validate_row(raw, line_number))
    if not rows:
        raise RegisterError("register has no data rows")
    return rows


def _validate_row(raw: dict[str, str | None], line_number: int) -> tuple[str, str, str, str, str, str, str]:
    values: list[str] = []
    for column in REQUIRED_COLUMNS:
        text = (raw.get(column) or "").strip()
        if text == "":
            raise RegisterError(f"line {line_number}: {column} is empty")
        values.append(text)
    employee_number, pay_group, earning_code, hours, amount, period_end, org_unit = values
    _decimal(hours, line_number, "Hours")
    _decimal(amount, line_number, "Amount")
    try:
        datetime.strptime(period_end, "%Y-%m-%d")
    except ValueError as exc:
        raise RegisterError(f"line {line_number}: PeriodEnd must be YYYY-MM-DD") from exc
    return (employee_number, pay_group, earning_code, hours, amount, period_end, org_unit)


def _decimal(text: str, line_number: int, column: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise RegisterError(f"line {line_number}: {column} is not a number") from exc
    if not value.is_finite():
        raise RegisterError(f"line {line_number}: {column} is not a number")
    return value
