"""Tests for deterministic synthetic hospitality fixture generation and idempotent ingestion."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import func, select

from register_bridge.generator import generate_hospitality_fixtures
from register_bridge.ingestion import (
    ingest_fixture_directory,
    ingest_toast_punches,
    ingest_ukg_payroll_register,
    ingest_ukg_roster,
)
from register_bridge.models import (
    IngestionBatch,
    QuarantinedRecord,
    Store,
    ToastDailySale,
    ToastPunch,
    UkgEmployee,
    UkgPayrollLine,
    init_warehouse_db,
)


def test_generator_is_deterministic_and_meets_scale_requirements(tmp_path: Path) -> None:
    dir_a = tmp_path / "run_a"
    dir_b = tmp_path / "run_b"

    manifest_a = generate_hospitality_fixtures(dir_a, seed=20261208)
    manifest_b = generate_hospitality_fixtures(dir_b, seed=20261208)

    assert manifest_a.employee_count == 120
    assert manifest_a.store_count == 8
    assert manifest_a.concept_count == 3
    assert manifest_a.period_count == 4
    assert manifest_a.toast_punch_count >= 4000
    assert manifest_a.toast_sales_count == 8 * 56 * 3
    assert manifest_a.seeded_anomalies["borrowed_store_punches"] > 0
    assert manifest_a.seeded_anomalies["rehire_employees"] == 4
    assert manifest_a.seeded_anomalies["post_termination_punches"] == 5
    assert manifest_a.seeded_anomalies["pay_rate_drift_punches"] > 0
    assert manifest_a.seeded_anomalies["unmapped_job_code_punches"] > 0
    assert manifest_a.seeded_anomalies["unmapped_employees"] == 4
    assert manifest_a.seeded_anomalies["duplicate_batch_files"] == 1

    # Byte-for-byte determinism across runs
    assert (dir_a / "manifest.json").read_bytes() == (dir_b / "manifest.json").read_bytes()
    assert (dir_a / "toast_punches_p1.csv").read_bytes() == (dir_b / "toast_punches_p1.csv").read_bytes()
    assert (dir_a / "ukg_payroll_register_p4.csv").read_bytes() == (
        dir_a / "ukg_payroll_register_p4_duplicate.csv"
    ).read_bytes()


def test_multi_source_ingestion_tracks_content_hashes_and_skips_duplicate_export(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    generate_hospitality_fixtures(fixtures_dir)
    db_path = tmp_path / "bridge.sqlite"
    _engine, session_factory = init_warehouse_db(db_path)

    with session_factory() as session:
        batches = ingest_fixture_directory(session, fixtures_dir)

        dup_batches = [b for b in batches if b.file_name == "ukg_payroll_register_p4_duplicate.csv"]
        assert len(dup_batches) == 1
        assert dup_batches[0].status == "DUPLICATE_SKIPPED"
        assert dup_batches[0].created == 0
        assert dup_batches[0].updated == 0
        assert dup_batches[0].unchanged > 0

        assert session.execute(select(func.count()).select_from(Store)).scalar_one() == 8
        assert session.execute(select(func.count()).select_from(UkgEmployee)).scalar_one() == 120
        assert session.execute(select(func.count()).select_from(ToastPunch)).scalar_one() >= 4000
        assert session.execute(select(func.count()).select_from(ToastDailySale)).scalar_one() == 1344
        assert session.execute(select(func.count()).select_from(IngestionBatch)).scalar_one() == len(batches)


def test_full_second_load_is_idempotent_with_zero_duplicates(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    generate_hospitality_fixtures(fixtures_dir)
    db_path = tmp_path / "bridge.sqlite"
    _engine, session_factory = init_warehouse_db(db_path)

    with session_factory() as session:
        ingest_fixture_directory(session, fixtures_dir)
        before_payroll = session.execute(select(func.count()).select_from(UkgPayrollLine)).scalar_one()
        before_punches = session.execute(select(func.count()).select_from(ToastPunch)).scalar_one()

        second_batches = ingest_fixture_directory(session, fixtures_dir)
        assert all(b.status == "DUPLICATE_SKIPPED" for b in second_batches)
        assert sum(b.created for b in second_batches) == 0
        assert sum(b.updated for b in second_batches) == 0

        after_payroll = session.execute(select(func.count()).select_from(UkgPayrollLine)).scalar_one()
        after_punches = session.execute(select(func.count()).select_from(ToastPunch)).scalar_one()
        assert after_payroll == before_payroll
        assert after_punches == before_punches


def test_row_level_update_unchanged_and_quarantine_counts(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    generate_hospitality_fixtures(fixtures_dir)
    db_path = tmp_path / "bridge.sqlite"
    _engine, session_factory = init_warehouse_db(db_path)

    with session_factory() as session:
        ingest_fixture_directory(session, fixtures_dir)

        # Build a modified payroll export containing 1 updated line, 1 unchanged line, 1 new line, and 2 bad rows
        patch_csv = tmp_path / "ukg_patch.csv"
        patch_csv.write_text(
            "EmployeeNumber,PayGroup,EarningCode,Hours,Amount,PeriodEnd,OrgUnit\n"
            "UKG-1001,BIWEEKLY,REG,99.00,2500.00,2026-11-22,OE-DAL-01\n"
            "UKG-1001,BIWEEKLY,BONUS,0.00,150.00,2026-11-22,OE-DAL-01\n"
            "UKG-1002,BIWEEKLY,REG,not-a-number,100.00,2026-11-22,OE-DAL-01\n"
            "UKG-1003,BIWEEKLY,REG,40.00,-50.00,2026-11-22,OE-DAL-01\n",
            encoding="utf-8",
        )
        res = ingest_ukg_payroll_register(session, patch_csv)
        assert res.status == "COMPLETED"
        assert res.created == 1
        assert res.updated == 1
        assert res.quarantined == 2

        quarantined = list(session.execute(select(QuarantinedRecord)).scalars().all())
        assert len(quarantined) == 2
        assert any("not a valid decimal" in q.error_reason for q in quarantined)
        assert any("non-negative" in q.error_reason for q in quarantined)


def test_older_roster_snapshot_does_not_clobber_newer_snapshot(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    generate_hospitality_fixtures(fixtures_dir)
    db_path = tmp_path / "bridge.sqlite"
    _engine, session_factory = init_warehouse_db(db_path)

    with session_factory() as session:
        ingest_fixture_directory(session, fixtures_dir)

        # Modify p1 roster slightly so content hash differs, then ingest after p4
        p1_copy = tmp_path / "stale_roster.csv"
        p1_text = (fixtures_dir / "ukg_roster_p1.csv").read_text(encoding="utf-8")
        p1_copy.write_text(p1_text.replace("UKG-1001,PR-1001", "UKG-1001,PR-1001 "), encoding="utf-8")

        res = ingest_ukg_roster(session, p1_copy)
        assert res.updated == 0
        assert res.unchanged == 120

        emp = session.get(UkgEmployee, "UKG-1001")
        assert emp is not None
        assert emp.snapshot_period == "2026-11-22"


def test_toast_punches_quarantine_rejects_bad_rate_without_failing_valid_rows(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    generate_hospitality_fixtures(fixtures_dir)
    db_path = tmp_path / "bridge.sqlite"
    _engine, session_factory = init_warehouse_db(db_path)

    with session_factory() as session:
        ingest_fixture_directory(session, fixtures_dir)
        mixed_csv = tmp_path / "toast_mixed.csv"
        mixed_csv.write_text(
            "ToastPunchId,ToastEmployeeGuid,PayrollId,EmployeeName,EmployeeEmail,WorkStoreCode,"
            "ToastJobCode,BusinessDate,PeriodEnd,InTime,OutTime,RegularHours,OvertimeHours,HourlyRate,DeclaredTips\n"
            "TP-NEW-1,toast-emp-1001,PR-1001,Avery Alvarez,a@example.com,OE-DAL-01,LINE_COOK,"
            "2026-11-22,2026-11-22,2026-11-22T10:00:00,2026-11-22T18:00:00,8.00,0.00,22.00,0.00\n"
            "TP-BAD-1,toast-emp-1001,PR-1001,Avery Alvarez,a@example.com,OE-DAL-01,LINE_COOK,"
            "2026-11-22,2026-11-22,2026-11-22T10:00:00,2026-11-22T18:00:00,8.00,0.00,0.00,0.00\n",
            encoding="utf-8",
        )
        res = ingest_toast_punches(session, mixed_csv)
        assert res.created == 1
        assert res.quarantined == 1
        assert session.get(ToastPunch, "TP-NEW-1") is not None
        assert session.get(ToastPunch, "TP-BAD-1") is None
