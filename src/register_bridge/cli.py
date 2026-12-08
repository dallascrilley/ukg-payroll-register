"""Command-line interface for the synthetic UKG <-> Toast reconciliation bridge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import uvicorn
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from register_bridge.api import create_app
from register_bridge.generator import DEFAULT_SEED, generate_hospitality_fixtures
from register_bridge.ingestion import ingest_fixture_directory
from register_bridge.models import (
    BorrowedLaborAllocation,
    EmployeeCrosswalk,
    JobCodeCrosswalk,
    ReconciliationException,
    Store,
    ToastDailySale,
    ToastPunch,
    UkgEmployee,
    UkgPayrollLine,
    init_warehouse_db,
)
from register_bridge.reconcile import run_reconciliation
from register_bridge.warehouse import sync_sqlite_to_duckdb


def _table_counts(session: Session) -> dict[str, int]:
    models = {
        "stores": Store,
        "ukg_employees": UkgEmployee,
        "ukg_payroll_lines": UkgPayrollLine,
        "toast_punches": ToastPunch,
        "toast_daily_sales": ToastDailySale,
        "employee_crosswalk": EmployeeCrosswalk,
        "job_code_crosswalk": JobCodeCrosswalk,
        "borrowed_labor_allocations": BorrowedLaborAllocation,
        "reconciliation_exceptions": ReconciliationException,
    }
    counts: dict[str, int] = {}
    for name, model in models.items():
        val = session.execute(select(func.count()).select_from(model)).scalar_one()
        counts[name] = int(val)
    return counts


def run_demo(
    db_path: Path,
    fixtures_dir: Path,
    duckdb_path: Path | None,
    seed: int,
    verify_idempotent: bool,
) -> dict[str, object]:
    """Run deterministic end-to-end fixture generation, ingestion, reconciliation, and DuckDB sync."""
    manifest = generate_hospitality_fixtures(out_dir=fixtures_dir, seed=seed)

    # Start fresh for deterministic demo runs while testing idempotency via an explicit second load
    if db_path.exists():
        db_path.unlink()

    _engine, session_factory = init_warehouse_db(db_path)

    with session_factory() as session:
        first_batches = ingest_fixture_directory(session, fixtures_dir)
        summary = run_reconciliation(session)
        counts_after_first = _table_counts(session)

    idempotency_report: dict[str, object] = {"verified": False}
    if verify_idempotent:
        with session_factory() as session:
            second_batches = ingest_fixture_directory(session, fixtures_dir)
            summary_second = run_reconciliation(session)
            counts_after_second = _table_counts(session)

        deltas = {
            table: counts_after_second[table] - counts_after_first[table]
            for table in counts_after_first
        }
        second_created = sum(b.created for b in second_batches)
        second_updated = sum(b.updated for b in second_batches)
        if any(delta != 0 for delta in deltas.values()) or second_created != 0 or second_updated != 0:
            raise RuntimeError(
                f"Idempotency verification failed: deltas={deltas}, "
                f"second_created={second_created}, second_updated={second_updated}"
            )
        if summary_second.borrowed_net_sum != summary.borrowed_net_sum:
            raise RuntimeError("Borrowed labor net sum changed across idempotent rerun")

        idempotency_report = {
            "verified": True,
            "second_run_batches": len(second_batches),
            "second_run_created": second_created,
            "second_run_updated": second_updated,
            "second_run_duplicate_skipped": sum(1 for b in second_batches if b.status == "DUPLICATE_SKIPPED"),
            "row_deltas": deltas,
        }

    resolved_duckdb = duckdb_path or db_path.with_suffix(".duckdb")
    duckdb_counts = sync_sqlite_to_duckdb(db_path, resolved_duckdb)

    return {
        "database": str(db_path),
        "duckdb_warehouse": str(resolved_duckdb),
        "fixtures_dir": str(fixtures_dir),
        "seed": seed,
        "manifest": {
            "employees": manifest.employee_count,
            "stores": manifest.store_count,
            "concepts": manifest.concept_count,
            "pay_periods": manifest.period_count,
            "toast_punches": manifest.toast_punch_count,
            "toast_sales_rows": manifest.toast_sales_count,
            "ukg_payroll_lines": manifest.ukg_payroll_line_count,
        },
        "first_load_batches": [
            {
                "file": b.file_name,
                "source_type": b.source_type,
                "status": b.status,
                "created": b.created,
                "updated": b.updated,
                "unchanged": b.unchanged,
                "quarantined": b.quarantined,
            }
            for b in first_batches
        ],
        "table_counts": counts_after_first,
        "reconciliation": {
            "employee_crosswalk_tiers": summary.employee_crosswalk_tiers,
            "unmapped_job_codes": summary.unmapped_job_codes,
            "borrowed_allocation_legs": summary.borrowed_allocation_legs,
            "borrowed_gross_transfer": str(summary.borrowed_gross_transfer),
            "borrowed_net_sum": str(summary.borrowed_net_sum),
            "open_exceptions": summary.open_exceptions,
            "exceptions_by_severity": summary.exceptions_by_severity,
            "exceptions_by_category": summary.exceptions_by_category,
        },
        "duckdb_sync_counts": duckdb_counts,
        "idempotency": idempotency_report,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ukg-bridge",
        description="Synthetic UKG <-> Toast POS HR & Labor Reconciliation Bridge CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Generate deterministic synthetic hospitality fixtures.")
    gen.add_argument("--out-dir", type=Path, default=Path("fixtures/generated"))
    gen.add_argument("--seed", type=int, default=DEFAULT_SEED)

    demo = sub.add_parser("demo", help="Run full synthetic ingestion, reconciliation, and DuckDB sync.")
    demo.add_argument("--db", type=Path, default=Path("/tmp/ukg_demo.sqlite"))
    demo.add_argument("--duckdb", type=Path, default=None)
    demo.add_argument("--fixtures-dir", type=Path, default=Path("fixtures/generated"))
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument(
        "--verify-idempotent",
        action="store_true",
        help="Re-ingest all fixture files and assert zero duplicate rows.",
    )

    serve = sub.add_parser("serve", help="Start the FastAPI operator API server.")
    serve.add_argument("--db", type=Path, default=Path("/tmp/ukg_demo.sqlite"))
    serve.add_argument("--host", type=str, default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        manifest = generate_hospitality_fixtures(out_dir=args.out_dir, seed=args.seed)
        print(
            json.dumps(
                {
                    "out_dir": str(manifest.out_dir),
                    "employees": manifest.employee_count,
                    "stores": manifest.store_count,
                    "toast_punches": manifest.toast_punch_count,
                    "seeded_anomalies": manifest.seeded_anomalies,
                },
                indent=2,
            )
        )
    elif args.command == "demo":
        report = run_demo(
            db_path=args.db,
            fixtures_dir=args.fixtures_dir,
            duckdb_path=args.duckdb,
            seed=args.seed,
            verify_idempotent=args.verify_idempotent,
        )
        print(json.dumps(report, indent=2))
    elif args.command == "serve":
        app = create_app(args.db)
        uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
