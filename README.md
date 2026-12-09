# UKG to Toast labor reconciliation

[![CI](https://github.com/dallascrilley/ukg-payroll-register/actions/workflows/ci.yml/badge.svg)](https://github.com/dallascrilley/ukg-payroll-register/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Reconciles UKG-format payroll registers against Toast-format time punches for a fictional restaurant group, and shows an operator where the two systems disagree.

This is a personal project. All data is synthetic and generated from a fixed seed. It has no affiliation with UKG or Toast and contains no employer or customer data. The restaurant concepts (Oak & Ember, Copper Vine, Central Food Hall), stores, employees, punches, sales, and payroll registers are fictional.

Everything runs locally on SQLite, DuckDB, FastAPI, and a Next.js workbench.

## What it does

1. **Generates the data.** 120 employees across 8 stores and 3 concepts over 4 biweekly pay periods. With the default seed that is 4,349 Toast punches, 1,344 daily sales rows, and 894 payroll lines.
2. **Plants the problems a real reconciliation has to find.** Shifts worked at a sister store, rehires with a new Toast GUID, punches after termination, pay-rate drift, unmapped job codes and employees, hours and overtime variances, labor-percentage breaches on slow days, and a duplicate payroll export.
3. **Ingests idempotently.** Each file is tracked by SHA-256 hash in `ingestion_batches`, with created, updated, unchanged, and quarantined counts per batch. A repeated export is skipped.
4. **Resolves the employee crosswalk.** Toast employee GUIDs map to UKG employee IDs by manual override, then payroll ID, then email, then name and store. Anything left is flagged unmapped. Overrides persist and every change is written to an audit trail.
5. **Allocates borrowed labor.** A shift worked away from the home store produces a debit at the working store and a credit at the home store. The legs net to $0.00 per pay period and across the group.
6. **Flags exceptions** in seven categories: `POST_TERMINATION_PUNCH`, `PAY_RATE_DRIFT`, `UNMAPPED_EMPLOYEE`, `UNMAPPED_JOB_CODE`, `HOURS_VARIANCE`, `OVERTIME_ANOMALY`, and `LABOR_PCT_BREACH`. Operator triage notes survive a rerun.
7. **Models the result in dbt** (`dbt-duckdb`): four staging views, two intermediate views, and two marts (`mart_store_labor_daily`, `mart_payroll_reconciliation_exceptions`), with schema tests and three reconciliation tests, including one asserting that borrowed labor sums to zero.
8. **Serves an operator workbench.** A FastAPI API and a Next.js (TypeScript) screen for store labor percentage, UKG-versus-Toast variance, exception triage, crosswalk overrides, journal lines, batch history, and CSV exports.

## Run it

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/), and Node 22.12 or later.

```bash
uv sync
npm --prefix web install
```

Run the end-to-end demo. It generates the fixtures, loads all four pay periods plus the duplicate export, reconciles, then loads every file a second time to confirm no rows are duplicated:

```bash
uv run ukg-bridge demo --db /tmp/ukg_demo.sqlite --verify-idempotent
```

Build and test the dbt models against the DuckDB file the demo wrote:

```bash
uv run dbt build --project-dir dbt --profiles-dir dbt
```

Start the workbench in two terminals, then open `http://127.0.0.1:3000`:

```bash
uv run ukg-bridge serve --db /tmp/ukg_demo.sqlite --port 8000
npm --prefix web run dev
```

## Tests

```bash
uv run pytest -q                                   # 27 tests
uv run dbt build --project-dir dbt --profiles-dir dbt   # 66 models and tests
npm --prefix web run build && npm --prefix web test     # type check, build, 12 tests
```

CI runs all three on pull requests and on pushes to `master`.

## Layout

| Path | Contents |
| --- | --- |
| `src/register_bridge/` | Generator, ingestion, crosswalk and reconciliation engine, API, CLI |
| `dbt/` | Staging, intermediate, and mart models with tests |
| `web/` | Next.js operator workbench |
| `tests/` | pytest suite for the engine, API, and dbt build |
| `fixtures/` | A small checked-in sample register; generated fixtures are not committed |

## Limits

- It has not been run against a live UKG or Toast tenant or against real export files.
- It runs on local SQLite and DuckDB only. Nothing is deployed.
- It was built in December 2026 as a working study of one reconciliation problem.

## License

MIT. See [LICENSE](LICENSE).
