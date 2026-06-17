from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import db


class StockLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = db.DB_PATH
        db.DB_PATH = Path(self.temp_dir.name) / "test_app_state.sqlite3"
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_upsert_and_get_stock_map(self) -> None:
        db.upsert_stock_item("IL-3", "10", "μg/mL", "Freezer A")
        db.upsert_stock_item("SCF", "100", "ng/mL", None)

        stock_map = db.get_stock_map()
        self.assertEqual(stock_map["IL-3"]["value"], "10")
        self.assertEqual(stock_map["IL-3"]["unit"], "μg/mL")
        self.assertEqual(stock_map["IL-3"]["notes"], "Freezer A")
        self.assertEqual(stock_map["SCF"]["value"], "100")
        self.assertEqual(stock_map["SCF"]["unit"], "ng/mL")

    def test_upsert_replaces_existing_value(self) -> None:
        db.upsert_stock_item("G-CSF", "10", "μg/mL", None)
        db.upsert_stock_item("G-CSF", "20", "μg/mL", "Updated")

        stock_map = db.get_stock_map()
        self.assertEqual(stock_map["G-CSF"]["value"], "20")
        self.assertEqual(stock_map["G-CSF"]["notes"], "Updated")


if __name__ == "__main__":
    unittest.main()
