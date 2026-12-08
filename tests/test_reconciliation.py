"""Tests for crosswalk resolution, manual overrides, borrowed-labor zero-sum allocations, and exceptions."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from register_bridge.generator import generate_hospitality_fixtures
from register_bridge.ingestion import ingest_fixture_directory
from register_bridge.models import (
    AuditTrail,
    BorrowedLaborAllocation,
    EmployeeCrosswalk,
    JobCodeCrosswalk,
    ReconciliationException,
    init_warehouse_db,
)
from register_bridge.reconcile import (
    apply_crosswalk_override,
    run_reconciliation,
    update_exception_status,
)


def _load_full_demo(tmp_path: Path):
    fixtures_dir = tmp_path / "fixtures"
    generate_hospitality_fixtures(fixtures_dir)
    db_path = tmp_path / "reconcile.sqlite"
    _engine, session_factory = init_warehouse_db(db_path)
    with session_factory() as session:
        ingest_fixture_directory(session, fixtures_dir)
        summary = run_reconciliation(session)
    return session_factory, summary


def test_crosswalk_confidence_tiers_and_rehire_guid_linking(tmp_path: Path) -> None:
    session_factory, summary = _load_full_demo(tmp_path)

    assert summary.employee_crosswalk_tiers["HIGH"] == 109
    assert summary.employee_crosswalk_tiers["MEDIUM"] == 6
    assert summary.employee_crosswalk_tiers["LOW"] == 5
    assert summary.employee_crosswalk_tiers["UNMAPPED"] == 4
    assert summary.employee_crosswalk_tiers["OVERRIDE"] == 0
    assert summary.unmapped_job_codes == 2

    # Rehire employee index 2 -> UKG-1003 has both toast-emp-1003 and toast-emp-1003-r2 linked to UKG-1003
    with session_factory() as session:
        cw_orig = session.get(EmployeeCrosswalk, "toast-emp-1003")
        cw_rehire = session.get(EmployeeCrosswalk, "toast-emp-1003-r2")
        assert cw_orig is not None and cw_orig.ukg_employee_id == "UKG-1003"
        assert cw_rehire is not None and cw_rehire.ukg_employee_id == "UKG-1003"


def test_borrowed_labor_allocations_net_to_zero_overall_and_per_period(tmp_path: Path) -> None:
    session_factory, summary = _load_full_demo(tmp_path)

    assert summary.borrowed_allocation_legs > 0
    assert summary.borrowed_allocation_legs % 2 == 0
    assert summary.borrowed_gross_transfer > Decimal("0.00")
    assert summary.borrowed_net_sum == Decimal("0.00")

    with session_factory() as session:
        legs = list(session.execute(select(BorrowedLaborAllocation)).scalars().all())
        by_period_amount: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        by_period_hours: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        by_group: dict[str, list[BorrowedLaborAllocation]] = defaultdict(list)
        for leg in legs:
            by_period_amount[leg.period_end] += leg.signed_amount
            by_period_hours[leg.period_end] += leg.signed_hours
            by_group[leg.journal_group_id].append(leg)

        for period_end, total in by_period_amount.items():
            assert total == Decimal("0.00"), f"Period {period_end} imbalanced: {total}"
        for period_end, hrs in by_period_hours.items():
            assert hrs == Decimal("0.00"), f"Period {period_end} hours imbalanced: {hrs}"
        for group_id, pair in by_group.items():
            assert len(pair) == 2, f"Journal group {group_id} missing counter-leg"
            sides = {p.entry_side for p in pair}
            assert sides == {"DEBIT", "CREDIT"}
            debit = next(p for p in pair if p.entry_side == "DEBIT")
            credit = next(p for p in pair if p.entry_side == "CREDIT")
            assert debit.store_code == debit.work_store_code
            assert credit.store_code == credit.home_store_code
            assert debit.signed_amount == -credit.signed_amount


def test_post_termination_detection_flags_only_non_rehired_terminated_employees(tmp_path: Path) -> None:
    session_factory, summary = _load_full_demo(tmp_path)
    assert summary.exceptions_by_category["POST_TERMINATION_PUNCH"] == 5

    with session_factory() as session:
        post_terms = list(
            session.execute(
                select(ReconciliationException).where(
                    ReconciliationException.category == "POST_TERMINATION_PUNCH"
                )
            ).scalars().all()
        )
        assert len(post_terms) == 5
        assert all(exc.severity == "CRITICAL" for exc in post_terms)
        # Rehired employee IDs (indices 2, 19, 41, 77 -> UKG-1003, UKG-1020, UKG-1042, UKG-1078) must not be flagged
        flagged_ids = {exc.ukg_employee_id for exc in post_terms}
        assert flagged_ids.isdisjoint({"UKG-1003", "UKG-1020", "UKG-1042", "UKG-1078"})


def test_all_seeded_anomaly_categories_are_detected(tmp_path: Path) -> None:
    _session_factory, summary = _load_full_demo(tmp_path)

    expected_categories = {
        "POST_TERMINATION_PUNCH",
        "PAY_RATE_DRIFT",
        "UNMAPPED_EMPLOYEE",
        "UNMAPPED_JOB_CODE",
        "HOURS_VARIANCE",
        "OVERTIME_ANOMALY",
        "LABOR_PCT_BREACH",
    }
    assert expected_categories.issubset(set(summary.exceptions_by_category.keys()))
    assert summary.exceptions_by_category["PAY_RATE_DRIFT"] == 16
    assert summary.exceptions_by_category["UNMAPPED_EMPLOYEE"] == 4
    assert summary.exceptions_by_category["UNMAPPED_JOB_CODE"] == 6
    assert summary.exceptions_by_category["HOURS_VARIANCE"] == 6
    assert summary.exceptions_by_category["OVERTIME_ANOMALY"] == 6


def test_manual_employee_crosswalk_override_resolves_exception_and_logs_audit(tmp_path: Path) -> None:
    session_factory, before = _load_full_demo(tmp_path)

    with session_factory() as session:
        after = apply_crosswalk_override(
            session,
            entity_type="employee",
            source_key="toast-unmapped-1021",
            target_key="UKG-1021",
            reason="Verified with GM roster",
            actor="dallas-ops",
        )
        assert after.employee_crosswalk_tiers["OVERRIDE"] == 1
        assert after.employee_crosswalk_tiers["UNMAPPED"] == 3
        assert after.exceptions_by_category["UNMAPPED_EMPLOYEE"] == before.exceptions_by_category["UNMAPPED_EMPLOYEE"] - 1

        cw = session.get(EmployeeCrosswalk, "toast-unmapped-1021")
        assert cw is not None
        assert cw.ukg_employee_id == "UKG-1021"
        assert cw.confidence_tier == "OVERRIDE"
        assert cw.confidence_score == Decimal("1.00")

        exc = session.get(ReconciliationException, "UNMAPPED_EMP|toast-unmapped-1021")
        assert exc is not None
        assert exc.status == "RESOLVED"

        audits = list(
            session.execute(
                select(AuditTrail).where(AuditTrail.event_type == "CROSSWALK_OVERRIDE_APPLIED")
            ).scalars().all()
        )
        assert len(audits) == 1
        assert audits[0].entity_key == "toast-unmapped-1021"
        assert audits[0].actor == "dallas-ops"


def test_manual_job_code_override_resolves_unmapped_job_exceptions(tmp_path: Path) -> None:
    session_factory, before = _load_full_demo(tmp_path)

    with session_factory() as session:
        after = apply_crosswalk_override(
            session,
            entity_type="job_code",
            source_key="TOAST_EVENT_RUNNER",
            target_key="UKG-FOH-SERV",
            reason="Banquet runner maps to FOH server GL",
            actor="payroll-admin",
        )
        assert after.unmapped_job_codes == 1
        assert after.exceptions_by_category["UNMAPPED_JOB_CODE"] < before.exceptions_by_category["UNMAPPED_JOB_CODE"]

        job = session.get(JobCodeCrosswalk, "TOAST_EVENT_RUNNER")
        assert job is not None
        assert job.is_mapped is True
        assert job.ukg_job_code == "UKG-FOH-SERV"


def test_invalid_employee_override_fails_cleanly(tmp_path: Path) -> None:
    session_factory, _ = _load_full_demo(tmp_path)
    with session_factory() as session:
        with pytest.raises(ValueError, match="Target UKG employee not found"):
            apply_crosswalk_override(
                session,
                entity_type="employee",
                source_key="toast-unmapped-1021",
                target_key="UKG-9999",
                reason="Invalid employee ID",
            )


def test_exception_triage_persists_across_reconciliation_reruns(tmp_path: Path) -> None:
    session_factory, _ = _load_full_demo(tmp_path)

    with session_factory() as session:
        first_exc = session.execute(
            select(ReconciliationException).where(ReconciliationException.category == "POST_TERMINATION_PUNCH")
        ).scalars().first()
        assert first_exc is not None

        updated = update_exception_status(
            session,
            exception_id=first_exc.exception_id,
            status="ACKNOWLEDGED",
            resolution_note="Escalated to regional director",
            actor="hr-lead",
        )
        assert updated.status == "ACKNOWLEDGED"
        assert updated.resolved_by == "hr-lead"

        # Rerun reconciliation and verify operator triage status is preserved
        run_reconciliation(session)
        reloaded = session.get(ReconciliationException, first_exc.exception_id)
        assert reloaded is not None
        assert reloaded.status == "ACKNOWLEDGED"
        assert reloaded.resolution_note == "Escalated to regional director"

        audit = session.execute(
            select(AuditTrail).where(AuditTrail.event_type == "EXCEPTION_TRIAGED")
        ).scalars().first()
        assert audit is not None
        assert audit.entity_key == first_exc.exception_id


def test_pay_rate_drift_excludes_rehires_and_quantifies_seeded_drift(tmp_path: Path) -> None:
    session_factory, _ = _load_full_demo(tmp_path)

    with session_factory() as session:
        drifts = list(
            session.execute(
                select(ReconciliationException).where(
                    ReconciliationException.category == "PAY_RATE_DRIFT"
                )
            ).scalars().all()
        )
        assert len(drifts) == 16
        assert all(d.severity == "HIGH" for d in drifts)
        assert all(d.dollar_impact > Decimal("0.00") for d in drifts)
        # Rehire employees received a legitimate pay raise upon rehire and must not be false-flagged
        flagged_emp_ids = {d.ukg_employee_id for d in drifts}
        assert flagged_emp_ids.isdisjoint({"UKG-1003", "UKG-1020", "UKG-1042", "UKG-1078"})


def test_hours_variance_and_overtime_anomalies_quantify_period_4_deltas(tmp_path: Path) -> None:
    session_factory, _ = _load_full_demo(tmp_path)

    with session_factory() as session:
        hrs_vars = list(
            session.execute(
                select(ReconciliationException).where(
                    ReconciliationException.category == "HOURS_VARIANCE"
                )
            ).scalars().all()
        )
        ot_anoms = list(
            session.execute(
                select(ReconciliationException).where(
                    ReconciliationException.category == "OVERTIME_ANOMALY"
                )
            ).scalars().all()
        )
        assert len(hrs_vars) == 6
        assert len(ot_anoms) == 6
        assert all(exc.period_end == "2026-11-22" for exc in hrs_vars)
        assert all(exc.dollar_impact > Decimal("0.00") for exc in hrs_vars)
        assert all(exc.dollar_impact > Decimal("0.00") for exc in ot_anoms)

