"""Checks for the synthetic payroll-register load."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from register_bridge import load_register
from register_bridge.bridge import RegisterError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic-ukg-register.csv"


class LoadRegisterTest(unittest.TestCase):
    def test_loads_three_synthetic_lines(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "warehouse.sqlite"
            written = load_register(FIXTURE, db_path)
            self.assertEqual(written, 3)
            with sqlite3.connect(db_path) as connection:
                total = connection.execute("SELECT SUM(CAST(hours AS REAL)) FROM earning_lines").fetchone()
            self.assertIsNotNone(total)
            self.assertAlmostEqual(total[0], 122.5)

    def test_second_load_does_not_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "warehouse.sqlite"
            load_register(FIXTURE, db_path)
            written = load_register(FIXTURE, db_path)
            self.assertEqual(written, 3)

    def test_bad_amount_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "bad.csv"
            source.write_text(
                "EmployeeNumber,PayGroup,EarningCode,Hours,Amount,PeriodEnd,OrgUnit\n"
                "E-1001,WEEKLY,REG,40.00,not-money,2026-11-20,STORE-01\n",
                encoding="utf-8",
            )
            db_path = Path(directory) / "warehouse.sqlite"
            with self.assertRaises(RegisterError):
                load_register(source, db_path)
            self.assertFalse(db_path.exists())


if __name__ == "__main__":
    unittest.main()
