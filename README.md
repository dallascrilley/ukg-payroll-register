# UKG to Toast labor reconciliation

Compares payroll against time punches for a restaurant group and shows where the two disagree.

![The workbench, showing labor cost, variance and open exceptions for each store](docs/workbench.png)

The stores, people and numbers are made up. The files follow UKG and Toast formats, but I haven't run this against a real account for either one. It's a personal project from December 2026, and isn't affiliated with UKG or Toast.

## The problem

Payroll lives in one system and time punches in another. They use different employee IDs. People pick up shifts at other stores, get rehired under a new ID, or clock in after they've left. Someone has to explain the difference every pay period.

## What it does

1. **Loads each file once.** Files are tracked by hash, so loading the same export twice changes nothing.
2. **Matches employees across systems.** It tries a manual override, then payroll ID, then email, then name and store. Anyone left over goes to a person.
3. **Moves borrowed labor to the right store.** If someone works a shift at another store, that store gets the cost and the home store gets a credit. The two always net to zero.
4. **Flags what doesn't add up,** such as pay rate changes, punches after termination, unmapped people and jobs, and hours or overtime that don't match.
5. **Gives someone a screen to work from.** They can sort exceptions, leave notes and fix matches. Notes survive a rerun.

The demo covers 120 employees, 8 stores and 4 pay periods. It has 4,349 punches and 894 payroll lines, and finds 63 exceptions.

## Run it

You need Python 3.12+, [uv](https://docs.astral.sh/uv/) and Node 22.12+.

```bash
uv sync
npm --prefix web install
uv run ukg-bridge demo --db /tmp/ukg_demo.sqlite --verify-idempotent
```

That creates the data, reconciles it, then loads every file again to prove nothing is duplicated. To open the workbench, run these in two terminals and go to `http://127.0.0.1:3000`:

```bash
uv run ukg-bridge serve --db /tmp/ukg_demo.sqlite --port 8000
npm --prefix web run dev
```

## Tests

```bash
uv run pytest -q                                        # 27 tests
uv run dbt build --project-dir dbt --profiles-dir dbt   # 66 models and checks
npm --prefix web run build && npm --prefix web test     # build and 12 tests
```

Run the demo before `dbt build`, because dbt reads the database the demo creates. CI runs all of these.

## Where to look

| Path | What's there |
| --- | --- |
| `src/register_bridge/reconcile.py` | Employee matching, borrowed labor and exceptions |
| `src/register_bridge/ingestion.py` | File loading and duplicate detection |
| `dbt/` | Reporting models, including a check that borrowed labor nets to zero |
| `web/` | The workbench, in Next.js |

It runs on your machine with SQLite and DuckDB. Nothing is hosted.

Built with AI coding agents, with my direction and review. MIT license.
