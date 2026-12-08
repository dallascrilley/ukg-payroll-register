"""Sync SQLite operational bridge tables into a local DuckDB database for dbt-duckdb."""

from __future__ import annotations

import csv
import sqlite3
import tempfile
from pathlib import Path

import duckdb

TABLE_DDL_SPECS: dict[str, tuple[tuple[str, str], ...]] = {
    "stores": (
        ("store_code", "VARCHAR"),
        ("store_name", "VARCHAR"),
        ("concept_name", "VARCHAR"),
        ("region", "VARCHAR"),
        ("target_labor_pct", "DECIMAL(10,2)"),
        ("row_hash", "VARCHAR"),
    ),
    "ukg_employees": (
        ("ukg_employee_id", "VARCHAR"),
        ("payroll_id", "VARCHAR"),
        ("first_name", "VARCHAR"),
        ("last_name", "VARCHAR"),
        ("email", "VARCHAR"),
        ("home_store_code", "VARCHAR"),
        ("job_code", "VARCHAR"),
        ("pay_rate", "DECIMAL(12,2)"),
        ("status", "VARCHAR"),
        ("hire_date", "DATE"),
        ("termination_date", "DATE"),
        ("rehire_date", "DATE"),
        ("is_rehire", "BOOLEAN"),
        ("snapshot_period", "DATE"),
        ("batch_id", "VARCHAR"),
        ("row_hash", "VARCHAR"),
    ),
    "ukg_payroll_lines": (
        ("line_key", "VARCHAR"),
        ("ukg_employee_id", "VARCHAR"),
        ("pay_group", "VARCHAR"),
        ("earning_code", "VARCHAR"),
        ("hours", "DECIMAL(12,2)"),
        ("amount", "DECIMAL(12,2)"),
        ("effective_rate", "DECIMAL(12,2)"),
        ("period_end", "DATE"),
        ("home_store_code", "VARCHAR"),
        ("batch_id", "VARCHAR"),
        ("row_hash", "VARCHAR"),
    ),
    "toast_punches": (
        ("toast_punch_id", "VARCHAR"),
        ("toast_employee_guid", "VARCHAR"),
        ("payroll_id", "VARCHAR"),
        ("employee_name", "VARCHAR"),
        ("employee_email", "VARCHAR"),
        ("work_store_code", "VARCHAR"),
        ("toast_job_code", "VARCHAR"),
        ("business_date", "DATE"),
        ("period_end", "DATE"),
        ("in_time", "VARCHAR"),
        ("out_time", "VARCHAR"),
        ("regular_hours", "DECIMAL(12,2)"),
        ("overtime_hours", "DECIMAL(12,2)"),
        ("hourly_rate", "DECIMAL(12,2)"),
        ("declared_tips", "DECIMAL(12,2)"),
        ("batch_id", "VARCHAR"),
        ("row_hash", "VARCHAR"),
    ),
    "toast_daily_sales": (
        ("sales_key", "VARCHAR"),
        ("store_code", "VARCHAR"),
        ("business_date", "DATE"),
        ("period_end", "DATE"),
        ("daypart", "VARCHAR"),
        ("net_sales", "DECIMAL(12,2)"),
        ("gross_sales", "DECIMAL(12,2)"),
        ("check_count", "INTEGER"),
        ("guest_count", "INTEGER"),
        ("batch_id", "VARCHAR"),
        ("row_hash", "VARCHAR"),
    ),
    "employee_crosswalk": (
        ("toast_employee_guid", "VARCHAR"),
        ("ukg_employee_id", "VARCHAR"),
        ("observed_name", "VARCHAR"),
        ("observed_email", "VARCHAR"),
        ("observed_payroll_id", "VARCHAR"),
        ("observed_store_code", "VARCHAR"),
        ("match_method", "VARCHAR"),
        ("confidence_tier", "VARCHAR"),
        ("confidence_score", "DECIMAL(6,2)"),
        ("status", "VARCHAR"),
        ("resolved_by", "VARCHAR"),
        ("notes", "VARCHAR"),
    ),
    "job_code_crosswalk": (
        ("toast_job_code", "VARCHAR"),
        ("ukg_job_code", "VARCHAR"),
        ("job_title", "VARCHAR"),
        ("department", "VARCHAR"),
        ("match_method", "VARCHAR"),
        ("is_mapped", "BOOLEAN"),
    ),
    "borrowed_labor_allocations": (
        ("allocation_id", "VARCHAR"),
        ("journal_group_id", "VARCHAR"),
        ("period_end", "DATE"),
        ("business_date", "DATE"),
        ("ukg_employee_id", "VARCHAR"),
        ("home_store_code", "VARCHAR"),
        ("work_store_code", "VARCHAR"),
        ("entry_side", "VARCHAR"),
        ("store_code", "VARCHAR"),
        ("signed_hours", "DECIMAL(12,2)"),
        ("signed_amount", "DECIMAL(12,2)"),
        ("rate_used", "DECIMAL(12,2)"),
    ),
    "reconciliation_exceptions": (
        ("exception_id", "VARCHAR"),
        ("period_end", "DATE"),
        ("store_code", "VARCHAR"),
        ("concept_name", "VARCHAR"),
        ("category", "VARCHAR"),
        ("severity", "VARCHAR"),
        ("status", "VARCHAR"),
        ("ukg_employee_id", "VARCHAR"),
        ("toast_employee_guid", "VARCHAR"),
        ("toast_punch_id", "VARCHAR"),
        ("metric_variance", "DECIMAL(12,2)"),
        ("dollar_impact", "DECIMAL(12,2)"),
        ("summary", "VARCHAR"),
    ),
}


def _serialize_cell(value: object, dtype: str) -> str:
    if value is None:
        return ""
    if dtype == "BOOLEAN":
        return "true" if bool(value) else "false"
    return str(value)


def sync_sqlite_to_duckdb(sqlite_path: Path | str, duckdb_path: Path | str) -> dict[str, int]:
    """Copy typed raw bridge tables from SQLite into DuckDB's `raw` schema (100% offline)."""
    src_path = Path(sqlite_path).expanduser().resolve()
    dst_path = Path(duckdb_path).expanduser().resolve()
    dst_path.parent.mkdir(parents=True, exist_ok=True)

    counts: dict[str, int] = {}
    with sqlite3.connect(src_path) as sq_conn, tempfile.TemporaryDirectory() as tmp_dir:
        tmp_root = Path(tmp_dir)
        duck_conn = duckdb.connect(str(dst_path))
        try:
            duck_conn.execute("BEGIN TRANSACTION")
            duck_conn.execute("CREATE SCHEMA IF NOT EXISTS raw")
            for table_name, col_specs in TABLE_DDL_SPECS.items():
                col_names = [name for name, _ in col_specs]
                col_types = [dtype for _, dtype in col_specs]
                col_defs = ", ".join(f"{name} {dtype}" for name, dtype in col_specs)
                duck_conn.execute(f"DROP TABLE IF EXISTS raw.{table_name}")
                duck_conn.execute(f"CREATE TABLE raw.{table_name} ({col_defs})")

                rows = sq_conn.execute(f"SELECT {', '.join(col_names)} FROM {table_name}").fetchall()
                if rows:
                    csv_path = tmp_root / f"{table_name}.csv"
                    with csv_path.open("w", newline="", encoding="utf-8") as handle:
                        writer = csv.writer(handle)
                        writer.writerow(col_names)
                        for row in rows:
                            writer.writerow(
                                [_serialize_cell(val, dtype) for val, dtype in zip(row, col_types, strict=True)]
                            )
                    escaped_path = str(csv_path).replace("'", "''")
                    duck_conn.execute(
                        f"COPY raw.{table_name} FROM '{escaped_path}' (FORMAT CSV, HEADER TRUE, NULL '')"
                    )
                counts[table_name] = len(rows)
            duck_conn.execute("COMMIT")
        except Exception:
            duck_conn.execute("ROLLBACK")
            raise
        finally:
            duck_conn.close()
    return counts
