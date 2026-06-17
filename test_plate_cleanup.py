from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import apple_calendar_sync
import db


class PlateCleanupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = db.DB_PATH
        db.DB_PATH = Path(self.temp_dir.name) / "test_app_state.sqlite3"
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _create_plate_with_calendar_links(self) -> int:
        now = datetime.now().replace(microsecond=0, second=0)
        plate_id = db.create_plate(
            {
                "plate_name": "Cleanup Plate",
                "protocol_id": "cell_reports_2022",
                "start_datetime": now.isoformat(timespec="seconds"),
                "start_anchor_event_id": "day_minus1_seed",
                "plate_format": "24-well",
                "plate_count": 1,
                "seeding_density_value": 60000,
                "seeding_density_unit": "cells/well",
                "cell_line_name": "LineZ",
                "branch_flags": {},
                "calendar_sync_enabled": True,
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
                },
                {
                    "protocol_event_id": "future_info",
                    "scheduled_start": (now + timedelta(days=2)).isoformat(timespec="seconds"),
                    "scheduled_end": None,
                    "relative_day_label": "Day 2",
                    "action_required": False,
                    "action_kind": "protocol_step",
                    "recipe_selectable": False,
                    "display_title": "Observe cells",
                    "display_note": None,
                },
            ],
        )
        for row in db.list_schedule_events_for_plate(plate_id):
            db.upsert_calendar_link(
                int(row["id"]),
                provider=apple_calendar_sync.APPLE_PROVIDER,
                remote_calendar_id="calendar-1",
                remote_event_id=f"event-{row['id']}",
                sync_status="synced",
            )
        return plate_id

    def test_delete_plates_permanently_removes_plate_schedule_and_links(self) -> None:
        plate_id = self._create_plate_with_calendar_links()

        deleted = db.delete_plates_permanently([plate_id])

        self.assertEqual(deleted, 1)
        self.assertIsNone(db.get_plate(plate_id))
        self.assertEqual(db.list_schedule_events_for_plate(plate_id), [])
        self.assertEqual(db.list_calendar_links(), [])

    def test_purge_plate_groups_deletes_local_records_without_calendar_access(self) -> None:
        plate_id = self._create_plate_with_calendar_links()

        with patch.object(
            apple_calendar_sync,
            "get_calendar_access_status",
            return_value={
                "status": "denied",
                "detail": "Calendar permission is denied.",
                "granted": False,
                "can_read": False,
                "code": 2,
            },
        ):
            result = apple_calendar_sync.purge_plate_groups([plate_id], apple_calendar_sync.get_apple_config())

        self.assertEqual(result["plates_deleted"], 1)
        self.assertEqual(result["events_removed"], 0)
        self.assertEqual(result["plate_names"], ["Cleanup Plate"])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertEqual(result["errors"], [])
        self.assertIsNone(db.get_plate(plate_id))
        self.assertEqual(db.list_schedule_events_for_plate(plate_id), [])
        self.assertEqual(db.list_calendar_links(), [])


if __name__ == "__main__":
    unittest.main()
