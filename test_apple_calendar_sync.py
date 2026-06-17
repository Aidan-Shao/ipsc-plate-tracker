from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import apple_calendar_sync
import db


class AppleCalendarSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = db.DB_PATH
        db.DB_PATH = Path(self.temp_dir.name) / "test_app_state.sqlite3"
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_default_config_is_apple_calendar_focused(self) -> None:
        config = apple_calendar_sync.get_apple_config()
        self.assertEqual(config["target_mode"], "managed")
        self.assertEqual(config["calendar_name"], "iPSC Plates")
        self.assertTrue(config["auto_include_active_plates"])
        self.assertTrue(config["auto_sync_on_create"])
        self.assertTrue(config["sync_daily_summary"])
        self.assertEqual(config["summary_horizon_days"], 14)

    def test_preflight_reports_calendar_access_state(self) -> None:
        preflight = apple_calendar_sync.get_apple_preflight(apple_calendar_sync.get_apple_config())
        by_check = {row["check"]: row for row in preflight}
        self.assertIn("Calendar access", by_check)
        self.assertIn("Target mode", by_check)
        self.assertIn("Daily summary mode", by_check)


if __name__ == "__main__":
    unittest.main()
