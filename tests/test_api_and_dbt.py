"""Integration tests for FastAPI operator endpoints, CLI demo, DuckDB sync, and dbt build."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import duckdb
from fastapi.testclient import TestClient

from register_bridge.api import create_app
from register_bridge.cli import run_demo

REPO_ROOT = Path(__file__).resolve().parents[1]


def _build_demo_client(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    db_path = tmp_path / "api_test.sqlite"
    duckdb_path = tmp_path / "api_test.duckdb"
    fixtures_dir = tmp_path / "fixtures"
    report = run_demo(
        db_path=db_path,
        fixtures_dir=fixtures_dir,
        duckdb_path=duckdb_path,
        seed=20261208,
        verify_idempotent=True,
    )
    assert report["idempotency"]["verified"] is True  # type: ignore[index]
    app = create_app(db_path)
    return TestClient(app), db_path, duckdb_path


def test_api_health_and_overview_endpoints(tmp_path: Path) -> None:
    client, _, _ = _build_demo_client(tmp_path)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    overview = client.get("/api/overview")
    assert overview.status_code == 200
    data = overview.json()
    assert data["store_count"] == 8
    assert data["concept_count"] == 3
    assert data["employee_count"] == 120
    assert data["toast_punch_count"] >= 4000
    assert data["borrowed_labor_net_check"] == 0.0
    assert data["borrowed_labor_gross"] > 0
    assert data["open_exceptions"] > 0
    assert set(data["concepts"]) == {"Oak & Ember", "Copper Vine", "Central Food Hall"}

    filtered = client.get("/api/overview", params={"concept": "Oak & Ember", "period_end": "2026-11-22"})
    assert filtered.status_code == 200
    fdata = filtered.json()
    assert fdata["store_count"] == 3
    assert fdata["concept_count"] == 1


def test_api_store_labor_and_variance_metrics(tmp_path: Path) -> None:
    client, _, _ = _build_demo_client(tmp_path)

    resp = client.get("/api/stores/labor")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["stores"]) == 8
    assert len(body["daily"]) == 8 * 56

    net_borrowed = round(sum(s["borrowed_labor_net"] for s in body["stores"]), 2)
    assert net_borrowed == 0.0
    for row in body["stores"]:
        assert row["net_sales"] > 0
        assert 10.0 < row["labor_pct"] < 40.0


def test_api_exception_filtering_and_triage_workflow(tmp_path: Path) -> None:
    client, _, _ = _build_demo_client(tmp_path)

    crit_resp = client.get("/api/exceptions", params={"severity": "CRITICAL"})
    assert crit_resp.status_code == 200
    crits = crit_resp.json()
    assert len(crits) == 5
    target_id = crits[0]["exception_id"]

    patch_resp = client.patch(
        f"/api/exceptions/{target_id}",
        json={"status": "RESOLVED", "resolution_note": "Confirmed badge deactivated", "actor": "test-op"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["status"] == "RESOLVED"
    assert patch_resp.json()["resolved_by"] == "test-op"

    missing_resp = client.patch(
        "/api/exceptions/DOES_NOT_EXIST",
        json={"status": "RESOLVED", "actor": "test-op"},
    )
    assert missing_resp.status_code == 404

    audit_resp = client.get("/api/audit")
    assert audit_resp.status_code == 200
    assert any(a["entity_key"] == target_id for a in audit_resp.json())


def test_api_crosswalk_listing_and_live_override(tmp_path: Path) -> None:
    client, _, _ = _build_demo_client(tmp_path)

    cw_resp = client.get("/api/crosswalk", params={"only_unmapped": "true"})
    assert cw_resp.status_code == 200
    cw_data = cw_resp.json()
    assert len(cw_data["employees"]) == 4
    unmapped_guid = cw_data["employees"][0]["toast_employee_guid"]

    bad_resp = client.post(
        "/api/crosswalk/overrides",
        json={
            "entity_type": "employee",
            "source_key": unmapped_guid,
            "target_key": "UKG-INVALID",
            "reason": "Should fail",
        },
    )
    assert bad_resp.status_code == 400

    good_resp = client.post(
        "/api/crosswalk/overrides",
        json={
            "entity_type": "employee",
            "source_key": unmapped_guid,
            "target_key": "UKG-1021",
            "reason": "Matched via manager verification",
            "actor": "api-tester",
        },
    )
    assert good_resp.status_code == 200
    payload = good_resp.json()
    assert payload["applied"] is True
    assert payload["crosswalk_tiers"]["OVERRIDE"] == 1
    assert payload["crosswalk_tiers"]["UNMAPPED"] == 3


def test_api_allocations_batches_and_csv_exports(tmp_path: Path) -> None:
    client, _, _ = _build_demo_client(tmp_path)

    alloc_resp = client.get("/api/allocations")
    assert alloc_resp.status_code == 200
    alloc = alloc_resp.json()
    assert alloc["is_zero_sum"] is True
    assert alloc["net_sum"] == 0.0
    assert alloc["total_legs"] > 0

    batch_resp = client.get("/api/batches")
    assert batch_resp.status_code == 200
    batches = batch_resp.json()
    assert len(batches) >= 15
    assert any(b["status"] == "DUPLICATE_SKIPPED" for b in batches)

    gl_csv = client.get("/api/exports/gl-adjustments.csv")
    assert gl_csv.status_code == 200
    assert "text/csv" in gl_csv.headers["content-type"]
    gl_lines = gl_csv.text.strip().splitlines()
    assert gl_lines[0].startswith("AllocationId,JournalGroupId,PeriodEnd")
    assert len(gl_lines) == alloc["total_legs"] + 1

    exc_csv = client.get("/api/exports/payroll-exceptions.csv")
    assert exc_csv.status_code == 200
    exc_lines = exc_csv.text.strip().splitlines()
    assert exc_lines[0].startswith("ExceptionId,PeriodEnd,StoreCode")
    assert len(exc_lines) > 10


def test_dbt_build_passes_and_reconciles_duckdb_marts(tmp_path: Path) -> None:
    _client, _db_path, duckdb_path = _build_demo_client(tmp_path)

    env = os.environ.copy()
    env["UKG_DUCKDB_PATH"] = str(duckdb_path)

    dbt_bin = Path(sys.executable).parent / "dbt"
    proc = subprocess.run(
        [str(dbt_bin), "build", "--project-dir", "dbt", "--profiles-dir", "dbt"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"dbt build failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    conn = duckdb.connect(str(duckdb_path), read_only=True)
    try:
        stg_total = conn.execute(
            "SELECT COUNT(*), SUM(paid_amount) FROM analytics_staging.stg_ukg_register"
        ).fetchone()
        mart_total = conn.execute(
            "SELECT SUM(ukg_paid_line_count), SUM(ukg_paid_amount) FROM analytics_marts.mart_store_labor_daily"
        ).fetchone()
        borrowed_net = conn.execute(
            "SELECT SUM(signed_amount) FROM analytics_intermediate.int_borrowed_labor_allocations"
        ).fetchone()
        exc_count = conn.execute(
            "SELECT COUNT(*) FROM analytics_marts.mart_payroll_reconciliation_exceptions"
        ).fetchone()
    finally:
        conn.close()

    assert stg_total is not None and mart_total is not None
    assert stg_total[0] == mart_total[0]
    assert stg_total[1] == mart_total[1]
    assert borrowed_net is not None and float(borrowed_net[0]) == 0.0
    assert exc_count is not None and exc_count[0] > 0


def test_dbt_singular_zero_sum_test_fails_when_allocation_is_imbalanced(tmp_path: Path) -> None:
    _client, _db_path, duckdb_path = _build_demo_client(tmp_path)

    # Deliberately break zero-sum invariant in raw DuckDB table to prove the dbt singular test catches it
    conn = duckdb.connect(str(duckdb_path))
    try:
        conn.execute(
            "DELETE FROM raw.borrowed_labor_allocations WHERE allocation_id = "
            "(SELECT allocation_id FROM raw.borrowed_labor_allocations LIMIT 1)"
        )
    finally:
        conn.close()

    env = os.environ.copy()
    env["UKG_DUCKDB_PATH"] = str(duckdb_path)
    dbt_bin = Path(sys.executable).parent / "dbt"
    proc = subprocess.run(
        [
            str(dbt_bin),
            "build",
            "--project-dir",
            "dbt",
            "--profiles-dir",
            "dbt",
            "--select",
            "int_borrowed_labor_allocations",
            "assert_borrowed_labor_zero_sum",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "assert_borrowed_labor_zero_sum" in proc.stdout


def test_api_store_filtering_and_weather_dip_labor_breach(tmp_path: Path) -> None:
    client, _, _ = _build_demo_client(tmp_path)

    resp = client.get("/api/stores/labor", params={"concept": "Oak & Ember", "store_code": "OE-AUS-02"})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["stores"]) == 1
    assert body["stores"][0]["store_code"] == "OE-AUS-02"

    dip_days = [d for d in body["daily"] if d["business_date"] == "2026-11-16"]
    assert len(dip_days) == 1
    assert dip_days[0]["labor_pct"] > dip_days[0]["target_labor_pct"] + 4.0

    exc_resp = client.get(
        "/api/exceptions",
        params={"store_code": "OE-AUS-02", "category": "LABOR_PCT_BREACH"},
    )
    assert exc_resp.status_code == 200
    assert any(e["exception_id"] == "LABOR_PCT|OE-AUS-02|2026-11-16" for e in exc_resp.json())

