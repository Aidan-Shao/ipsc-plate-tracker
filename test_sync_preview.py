from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import apple_calendar_sync
import db


class SyncPreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = db.DB_PATH
        db.DB_PATH = Path(self.temp_dir.name) / "test_app_state.sqlite3"
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_daily_summary_counts_all_active_plate_groups_when_auto_include_is_on(self) -> None:
        now = datetime.now().replace(microsecond=0, second=0)
        tomorrow = now + timedelta(days=1)

        db.create_plate(
            {
                "plate_name": "Synced Plate",
                "protocol_id": "cell_reports_2022",
                "start_datetime": now.isoformat(timespec="seconds"),
                "start_anchor_event_id": "day_minus1_seed",
                "plate_format": "24-well",
                "plate_count": 1,
                "seeding_density_value": 60000,
                "seeding_density_unit": "cells/well",
                "cell_line_name": "LineA",
                "branch_flags": {},
                "calendar_sync_enabled": True,
                "calendar_id": None,
            },
            [
                {
                    "protocol_event_id": "future_action",
                    "scheduled_start": tomorrow.isoformat(timespec="seconds"),
                    "scheduled_end": None,
                    "relative_day_label": "Day 1",
                    "action_required": True,
                    "action_kind": "refresh",
                    "recipe_selectable": True,
                    "display_title": "Refresh medium",
                    "display_note": None,
                }
            ],
        )

        db.create_plate(
            {
                "plate_name": "Unsynced Plate",
                "protocol_id": "cell_reports_2022",
                "start_datetime": now.isoformat(timespec="seconds"),
                "start_anchor_event_id": "day_minus1_seed",
                "plate_format": "24-well",
                "plate_count": 1,
                "seeding_density_value": 60000,
                "seeding_density_unit": "cells/well",
                "cell_line_name": "LineB",
                "branch_flags": {},
                "calendar_sync_enabled": False,
                "calendar_id": None,
            },
            [],
        )

        preview = apple_calendar_sync.get_sync_preview(
            {"sync_daily_summary": True, "summary_horizon_days": 2, "auto_include_active_plates": True}
        )
        self.assertEqual(preview["sync_enabled_plate_groups"], 2)
        self.assertEqual(len(preview["track_previews"]), 1)
        self.assertEqual(preview["track_previews"][0]["plate_group"], "Synced Plate")
        self.assertEqual(preview["action_preview_count"], 1)
        self.assertEqual(preview["info_preview_count"], 0)

        summary_by_date = {row["summary_date"]: row for row in preview["summary_previews"]}
        today_key = now.date().isoformat()
        tomorrow_key = tomorrow.date().isoformat()

        self.assertIn(today_key, summary_by_date)
        self.assertEqual(summary_by_date[today_key]["action_groups"], 0)
        self.assertEqual(summary_by_date[today_key]["no_action_groups"], 2)

        self.assertIn(tomorrow_key, summary_by_date)
        self.assertEqual(summary_by_date[tomorrow_key]["action_groups"], 1)
        self.assertEqual(summary_by_date[tomorrow_key]["no_action_groups"], 1)

    def test_no_sync_enabled_plate_groups_produces_no_preview_rows(self) -> None:
        now = datetime.now().replace(microsecond=0, second=0)
        db.create_plate(
            {
                "plate_name": "Unsynced Only",
                "protocol_id": "cell_reports_2022",
                "start_datetime": now.isoformat(timespec="seconds"),
                "start_anchor_event_id": "day_minus1_seed",
                "plate_format": "24-well",
                "plate_count": 1,
                "seeding_density_value": 60000,
                "seeding_density_unit": "cells/well",
                "cell_line_name": "LineC",
                "branch_flags": {},
                "calendar_sync_enabled": False,
                "calendar_id": None,
            },
            [
                {
                    "protocol_event_id": "future_action",
                    "scheduled_start": (now + timedelta(days=1)).isoformat(timespec="seconds"),
                    "scheduled_end": None,
                    "relative_day_label": "Day 1",
                    "action_required": True,
                    "action_kind": "refresh",
                    "recipe_selectable": True,
                    "display_title": "Refresh medium",
                    "display_note": None,
                }
            ],
        )

        preview = apple_calendar_sync.get_sync_preview(
            {"sync_daily_summary": True, "summary_horizon_days": 2, "auto_include_active_plates": False}
        )
        self.assertEqual(preview["sync_enabled_plate_groups"], 0)
        self.assertEqual(preview["track_previews"], [])
        self.assertEqual(preview["summary_previews"], [])

    def test_auto_include_active_plates_shows_unsynced_groups_in_preview(self) -> None:
        now = datetime.now().replace(microsecond=0, second=0)
        db.create_plate(
            {
                "plate_name": "Auto Included",
                "protocol_id": "cell_reports_2022",
                "start_datetime": now.isoformat(timespec="seconds"),
                "start_anchor_event_id": "day_minus1_seed",
                "plate_format": "24-well",
                "plate_count": 1,
                "seeding_density_value": 60000,
                "seeding_density_unit": "cells/well",
                "cell_line_name": "LineD",
                "branch_flags": {},
                "calendar_sync_enabled": False,
                "calendar_id": None,
            },
            [
                {
                    "protocol_event_id": "future_track",
                    "scheduled_start": (now + timedelta(days=1)).isoformat(timespec="seconds"),
                    "scheduled_end": None,
                    "relative_day_label": "Day 2",
                    "action_required": False,
                    "action_kind": "protocol_step",
                    "recipe_selectable": False,
                    "display_title": "Observe morphology",
                    "display_note": None,
                }
            ],
        )

        preview = apple_calendar_sync.get_sync_preview(
            {"sync_daily_summary": False, "summary_horizon_days": 2, "auto_include_active_plates": True}
        )
        self.assertEqual(preview["sync_enabled_plate_groups"], 1)
        self.assertEqual(len(preview["track_previews"]), 1)
        self.assertEqual(preview["track_previews"][0]["plate_group"], "Auto Included")
        self.assertEqual(preview["action_preview_count"], 0)
        self.assertEqual(preview["info_preview_count"], 1)

    def test_excluded_plate_does_not_return_to_preview(self) -> None:
        now = datetime.now().replace(microsecond=0, second=0)
        plate_id = db.create_plate(
            {
                "plate_name": "Excluded Plate",
                "protocol_id": "cell_reports_2022",
                "start_datetime": now.isoformat(timespec="seconds"),
                "start_anchor_event_id": "day_minus1_seed",
                "plate_format": "24-well",
                "plate_count": 1,
                "seeding_density_value": 60000,
                "seeding_density_unit": "cells/well",
                "cell_line_name": "LineE",
                "branch_flags": {},
                "calendar_sync_enabled": True,
                "calendar_sync_excluded": False,
                "calendar_id": None,
            },
            [
                {
                    "protocol_event_id": "future_track",
                    "scheduled_start": (now + timedelta(days=1)).isoformat(timespec="seconds"),
                    "scheduled_end": None,
                    "relative_day_label": "Day 3",
                    "action_required": False,
                    "action_kind": "protocol_step",
                    "recipe_selectable": False,
                    "display_title": "Keep culturing",
                    "display_note": None,
                }
            ],
        )

        db.update_plate(plate_id, calendar_sync_enabled=False, calendar_sync_excluded=True)

        preview = apple_calendar_sync.get_sync_preview(
            {"sync_daily_summary": False, "summary_horizon_days": 2, "auto_include_active_plates": True}
        )
        self.assertEqual(preview["sync_enabled_plate_groups"], 0)
        self.assertEqual(preview["track_previews"], [])


if __name__ == "__main__":
    unittest.main()
