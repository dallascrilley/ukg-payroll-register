#!/usr/bin/env python3
"""Generate deterministic synthetic multi-store hospitality fixtures for the UKG <-> Toast bridge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from register_bridge.generator import DEFAULT_SEED, generate_hospitality_fixtures


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate deterministic synthetic UKG and Toast POS hospitality fixtures."
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("fixtures/generated"),
        help="Destination directory for generated CSV fixtures (default: fixtures/generated).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Deterministic PRNG seed (default: {DEFAULT_SEED}).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    manifest = generate_hospitality_fixtures(out_dir=args.out_dir, seed=args.seed)
    summary = {
        "out_dir": str(manifest.out_dir),
        "seed": manifest.seed,
        "employees": manifest.employee_count,
        "stores": manifest.store_count,
        "concepts": manifest.concept_count,
        "pay_periods": manifest.period_count,
        "toast_punches": manifest.toast_punch_count,
        "toast_sales_rows": manifest.toast_sales_count,
        "ukg_payroll_lines": manifest.ukg_payroll_line_count,
        "seeded_anomalies": manifest.seeded_anomalies,
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
