# UKG ↔ Toast HR and Labor Reconciliation Bridge

This is a personal project built on 100% synthetic hospitality data to model a UKG-to-Toast POS HR and labor reconciliation bridge, with no UKG, Toast, or client affiliation and no live employer or customer data.

Everything runs locally at $0 infrastructure cost using SQLite (default, PostgreSQL-compatible via SQLAlchemy), DuckDB (`dbt-duckdb`), FastAPI, and a Next.js TypeScript operator workbench. The restaurant concepts (**Oak & Ember**, **Copper Vine**, and **Central Food Hall**), stores, employees, punches, sales, and payroll registers are entirely fictional and deterministically generated.

## Architecture

1. **Deterministic Synthetic Hospitality Generator (`scripts/generate_fixtures.py`, `src/register_bridge/generator.py`)**
   - Generates reproducible data across **120 employees**, **8 stores**, **3 fictional concepts**, and **4 biweekly pay periods** (`4,300+` Toast punches, `1,344` daily Toast net sales rows by daypart, UKG HR roster snapshots, and UKG payroll registers).
   - Seeds realistic multi-store anomalies: borrowed-store shifts across sister concepts, employee rehires with new Toast GUIDs, post-termination punches, pay-rate drift (`>$0.01`), unmapped Toast job codes, fallback/unmapped Toast employee GUIDs, UKG-vs-Toast hours and overtime variances, slow-day labor % breaches, and an intentional duplicate payroll register export.

2. **Multi-Source Ingestion & Idempotent Bridge Engine (`src/register_bridge/`)**
   - Keeps backwards compatibility with `register_bridge.load_register` and `fixtures/synthetic-ukg-register.csv`.
   - Tracks SHA-256 file content hashes in `ingestion_batches` with per-row `created`, `updated`, `unchanged`, and `quarantined` counts (`quarantined_records` table) and `DUPLICATE_SKIPPED` protection on repeated exports.
   - **Crosswalk Resolver (`reconcile.py`):** Deterministically resolves `toast_employee_guid -> ukg_employee_id` (`OVERRIDE` -> `HIGH` via Payroll ID -> `MEDIUM` via Email -> `LOW` via Name + Store -> `UNMAPPED`) and maps Toast job codes to UKG job codes with manual override persistence (`crosswalk_overrides`) and an immutable `audit_trail`.
   - **Borrowed-Store Zero-Sum Labor Allocator:** Emits balanced `DEBIT` (working store) and `CREDIT` (home store) journal legs that net strictly to `$0.00` per pay period and across the enterprise.
   - **Reconciliation Exception Engine:** Flags `POST_TERMINATION_PUNCH`, `PAY_RATE_DRIFT`, `UNMAPPED_EMPLOYEE`, `UNMAPPED_JOB_CODE`, `HOURS_VARIANCE`, `OVERTIME_ANOMALY`, and `LABOR_PCT_BREACH` while preserving operator triage notes across reruns.

3. **dbt Analytics & Data-Quality Layer (`dbt/` using `dbt-duckdb`)**
   - Staging views: `stg_ukg_employees`, `stg_ukg_register`, `stg_toast_punches`, `stg_toast_sales`.
   - Intermediate views: `int_employee_crosswalk`, `int_borrowed_labor_allocations`.
   - Mart tables: `mart_store_labor_daily`, `mart_payroll_reconciliation_exceptions`.
   - Generic schema tests (`unique`, `not_null`, `relationships`, `accepted_values`) plus singular SQL reconciliation tests (`assert_borrowed_labor_zero_sum`, `assert_no_lost_paid_lines`, `assert_no_negative_store_metrics`).

4. **FastAPI Operator API & Next.js Workbench (`src/register_bridge/api.py`, `api/main.py`, `web/`)**
   - FastAPI endpoints for overview KPIs, store labor % vs. Toast net sales, UKG-vs-Toast variance, exception filtering/triage (`PATCH /api/exceptions/{id}`), live crosswalk overrides (`POST /api/crosswalk/overrides`), borrowed-labor journal lines, batch history, audit trail, and CSV exports (`/api/exports/gl-adjustments.csv`, `/api/exports/payroll-exceptions.csv`).
   - Next.js (TypeScript) operator UI for reviewing store labor performance, triaging exceptions, resolving unmapped Toast employees/job codes, and inspecting balanced GL adjustments.

## Quickstart & Verification

### 1. Install dependencies

```bash
uv sync
npm --prefix web install
```

### 2. Run the full automated test suite

```bash
uv run pytest -v
```

Legacy `unittest` compatibility check also remains supported:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

### 3. Run the deterministic end-to-end demo (with idempotency check)

```bash
uv run ukg-bridge demo --db /tmp/ukg_demo.sqlite --verify-idempotent
```

This generates synthetic fixtures, ingests all 4 pay periods plus the duplicate export, resolves crosswalks, computes zero-sum borrowed-labor allocations, detects all anomaly categories, re-ingests every file to prove zero duplicate rows, and syncs raw tables to `/tmp/ukg_demo.duckdb`.

### 4. Build and test the dbt-duckdb models

```bash
uv run dbt build --project-dir dbt --profiles-dir dbt
```

### 5. Build and test the Next.js operator workbench

```bash
npm --prefix web run build && npm --prefix web test
```

### 6. Run the interactive operator workbench locally

Start the FastAPI backend in one terminal:

```bash
uv run ukg-bridge serve --db /tmp/ukg_demo.sqlite --port 8000
```

Start the Next.js frontend in a second terminal:

```bash
npm --prefix web run dev
```

Then open `http://127.0.0.1:3000`.
