from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

APP_DATA_DIR_ENV = "IPSC_PROTOCOL_AGENT_DATA_DIR"


def _default_db_path() -> Path:
    override_dir = os.environ.get(APP_DATA_DIR_ENV, "").strip()
    if override_dir:
        data_dir = Path(override_dir).expanduser().resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir / "app_state.sqlite3"
    return Path(__file__).resolve().parent / "app_state.sqlite3"


DB_PATH = _default_db_path()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS plates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plate_name TEXT NOT NULL,
    protocol_id TEXT NOT NULL,
    start_datetime TEXT NOT NULL,
    start_anchor_event_id TEXT NOT NULL,
    plate_format TEXT NOT NULL CHECK (plate_format IN ('24-well', '6-well')),
    plate_count INTEGER NOT NULL DEFAULT 1 CHECK (plate_count > 0),
    seeding_density_value REAL,
    seeding_density_unit TEXT,
    cell_line_name TEXT,
    branch_flags_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'completed', 'discarded')),
    calendar_sync_enabled INTEGER NOT NULL DEFAULT 0 CHECK (calendar_sync_enabled IN (0, 1)),
    calendar_sync_excluded INTEGER NOT NULL DEFAULT 0 CHECK (calendar_sync_excluded IN (0, 1)),
    calendar_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plate_schedule_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plate_id INTEGER NOT NULL,
    protocol_event_id TEXT NOT NULL,
    scheduled_start TEXT NOT NULL,
    scheduled_end TEXT,
    relative_day_label TEXT NOT NULL,
    action_required INTEGER NOT NULL CHECK (action_required IN (0, 1)),
    action_kind TEXT NOT NULL,
    recipe_selectable INTEGER NOT NULL CHECK (recipe_selectable IN (0, 1)),
    display_title TEXT NOT NULL,
    display_note TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'skipped', 'cancelled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (plate_id) REFERENCES plates(id)
);

CREATE TABLE IF NOT EXISTS calendar_event_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plate_schedule_event_id INTEGER NOT NULL,
    provider TEXT NOT NULL,
    remote_calendar_id TEXT NOT NULL,
    remote_event_id TEXT NOT NULL,
    last_synced_at TEXT,
    sync_status TEXT NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('pending', 'synced', 'error', 'deleted')),
    last_error TEXT,
    FOREIGN KEY (plate_schedule_event_id) REFERENCES plate_schedule_events(id)
);

CREATE TABLE IF NOT EXISTS calendar_daily_summary_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    summary_date TEXT NOT NULL UNIQUE,
    remote_calendar_id TEXT NOT NULL,
    remote_event_id TEXT NOT NULL,
    last_synced_at TEXT,
    sync_status TEXT NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('pending', 'synced', 'error', 'deleted')),
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_library (
    reagent_name TEXT PRIMARY KEY,
    stock_value TEXT NOT NULL,
    stock_unit TEXT NOT NULL,
    notes TEXT,
    updated_at TEXT NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(SCHEMA_SQL)
        _run_migrations(conn)
        conn.commit()


def _run_migrations(conn: sqlite3.Connection) -> None:
    plate_columns = {row["name"] for row in conn.execute("PRAGMA table_info(plates)")}
    if "calendar_sync_excluded" not in plate_columns:
        conn.execute(
            """
            ALTER TABLE plates
            ADD COLUMN calendar_sync_excluded INTEGER NOT NULL DEFAULT 0 CHECK (calendar_sync_excluded IN (0, 1))
            """
        )


def create_plate(plate: dict, schedule_events: Iterable[dict]) -> int:
    timestamp = _now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO plates (
                plate_name, protocol_id, start_datetime, start_anchor_event_id, plate_format, plate_count,
                seeding_density_value, seeding_density_unit, cell_line_name, branch_flags_json,
                status, calendar_sync_enabled, calendar_sync_excluded, calendar_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                plate["plate_name"],
                plate["protocol_id"],
                plate["start_datetime"],
                plate["start_anchor_event_id"],
                plate["plate_format"],
                int(plate["plate_count"]),
                plate.get("seeding_density_value"),
                plate.get("seeding_density_unit"),
                plate.get("cell_line_name"),
                json.dumps(plate.get("branch_flags", {}), ensure_ascii=False),
                plate.get("status", "active"),
                1 if plate.get("calendar_sync_enabled") else 0,
                1 if plate.get("calendar_sync_excluded") else 0,
                plate.get("calendar_id"),
                timestamp,
                timestamp,
            ),
        )
        plate_id = int(cursor.lastrowid)
        _insert_schedule_events(conn, plate_id, schedule_events, timestamp)
        conn.commit()
        return plate_id


def _insert_schedule_events(conn: sqlite3.Connection, plate_id: int, schedule_events: Iterable[dict], timestamp: str) -> None:
    rows = [
        (
            plate_id,
            event["protocol_event_id"],
            event["scheduled_start"],
            event.get("scheduled_end"),
            event["relative_day_label"],
            1 if event["action_required"] else 0,
            event["action_kind"],
            1 if event["recipe_selectable"] else 0,
            event["display_title"],
            event.get("display_note"),
            event.get("status", "pending"),
            timestamp,
            timestamp,
        )
        for event in schedule_events
    ]
    if rows:
        conn.executemany(
            """
            INSERT INTO plate_schedule_events (
                plate_id, protocol_event_id, scheduled_start, scheduled_end, relative_day_label,
                action_required, action_kind, recipe_selectable, display_title, display_note, status,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )


def list_plates(statuses: Optional[Iterable[str]] = None) -> list[sqlite3.Row]:
    query = "SELECT * FROM plates"
    params: list[object] = []
    if statuses:
        placeholders = ", ".join("?" for _ in statuses)
        query += f" WHERE status IN ({placeholders})"
        params.extend(statuses)
    query += " ORDER BY created_at DESC, id DESC"
    with get_connection() as conn:
        return list(conn.execute(query, params))


def list_stock_items() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(conn.execute("SELECT * FROM stock_library ORDER BY reagent_name COLLATE NOCASE ASC"))


def get_stock_map() -> dict[str, dict]:
    return {
        row["reagent_name"]: {
            "value": row["stock_value"],
            "unit": row["stock_unit"],
            "notes": row["notes"] or "",
        }
        for row in list_stock_items()
    }


def upsert_stock_item(reagent_name: str, stock_value: str, stock_unit: str, notes: Optional[str] = None) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO stock_library (reagent_name, stock_value, stock_unit, notes, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(reagent_name) DO UPDATE SET
                stock_value = excluded.stock_value,
                stock_unit = excluded.stock_unit,
                notes = excluded.notes,
                updated_at = excluded.updated_at
            """,
            (reagent_name, stock_value, stock_unit, notes, _now_iso()),
        )
        conn.commit()


def delete_stock_item(reagent_name: str) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM stock_library WHERE reagent_name = ?", (reagent_name,))
        conn.commit()


def update_plate(
    plate_id: int,
    *,
    calendar_sync_enabled: Optional[bool] = None,
    calendar_sync_excluded: Optional[bool] = None,
    calendar_id: Optional[str] = None,
) -> None:
    fields = []
    params: list[object] = []
    if calendar_sync_enabled is not None:
        fields.append("calendar_sync_enabled = ?")
        params.append(1 if calendar_sync_enabled else 0)
    if calendar_sync_excluded is not None:
        fields.append("calendar_sync_excluded = ?")
        params.append(1 if calendar_sync_excluded else 0)
    if calendar_id is not None:
        fields.append("calendar_id = ?")
        params.append(calendar_id)
    if not fields:
        return
    fields.append("updated_at = ?")
    params.append(_now_iso())
    params.append(plate_id)
    with get_connection() as conn:
        conn.execute(f"UPDATE plates SET {', '.join(fields)} WHERE id = ?", params)
        conn.commit()


def enable_calendar_sync_for_all_active_plates() -> int:
    timestamp = _now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            UPDATE plates
            SET calendar_sync_enabled = 1, updated_at = ?
            WHERE status = 'active' AND calendar_sync_enabled = 0 AND calendar_sync_excluded = 0
            """,
            (timestamp,),
        )
        conn.commit()
        return int(cursor.rowcount or 0)


def get_plate(plate_id: int) -> Optional[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute("SELECT * FROM plates WHERE id = ?", (plate_id,)).fetchone()


def list_schedule_events_for_plate(plate_id: int, include_completed: bool = True) -> list[sqlite3.Row]:
    query = "SELECT * FROM plate_schedule_events WHERE plate_id = ?"
    params: list[object] = [plate_id]
    if not include_completed:
        query += " AND status = 'pending'"
    query += " ORDER BY scheduled_start ASC, id ASC"
    with get_connection() as conn:
        return list(conn.execute(query, params))


def list_pending_action_events(start_iso: str, end_iso: str) -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(
            conn.execute(
                """
                SELECT pse.*, p.plate_name, p.plate_count, p.plate_format, p.cell_line_name, p.protocol_id
                FROM plate_schedule_events pse
                JOIN plates p ON p.id = pse.plate_id
                WHERE p.status = 'active'
                  AND pse.status = 'pending'
                  AND pse.action_required = 1
                  AND pse.scheduled_start >= ?
                  AND pse.scheduled_start < ?
                ORDER BY pse.scheduled_start ASC, pse.id ASC
                """,
                (start_iso, end_iso),
            )
        )


def list_overdue_action_events(before_iso: str) -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(
            conn.execute(
                """
                SELECT pse.*, p.plate_name, p.plate_count, p.plate_format, p.cell_line_name, p.protocol_id
                FROM plate_schedule_events pse
                JOIN plates p ON p.id = pse.plate_id
                WHERE p.status = 'active'
                  AND pse.status = 'pending'
                  AND pse.action_required = 1
                  AND pse.scheduled_start < ?
                ORDER BY pse.scheduled_start ASC, pse.id ASC
                """,
                (before_iso,),
            )
        )


def list_upcoming_action_events(start_iso: str, end_iso: str) -> list[sqlite3.Row]:
    return list_pending_action_events(start_iso, end_iso)


def list_pending_recipe_events(limit: int = 200) -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(
            conn.execute(
                """
                SELECT pse.*, p.plate_name, p.plate_count, p.plate_format, p.cell_line_name, p.protocol_id
                FROM plate_schedule_events pse
                JOIN plates p ON p.id = pse.plate_id
                WHERE p.status = 'active'
                  AND pse.status = 'pending'
                  AND pse.recipe_selectable = 1
                ORDER BY pse.scheduled_start ASC, pse.id ASC
                LIMIT ?
                """,
                (limit,),
            )
        )


def list_future_sync_candidate_events(start_iso: str) -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(
            conn.execute(
                """
                SELECT pse.*, p.plate_name, p.plate_count, p.plate_format, p.cell_line_name, p.protocol_id, p.calendar_id
                FROM plate_schedule_events pse
                JOIN plates p ON p.id = pse.plate_id
                WHERE p.status = 'active'
                  AND pse.status = 'pending'
                  AND pse.scheduled_start >= ?
                ORDER BY pse.scheduled_start ASC, pse.id ASC
                """,
                (start_iso,),
            )
        )


def list_calendar_links() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(conn.execute("SELECT * FROM calendar_event_links ORDER BY id ASC"))


def list_calendar_links_for_plate(plate_id: int) -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(
            conn.execute(
                """
                SELECT cel.*, pse.plate_id, pse.display_title, pse.relative_day_label, pse.scheduled_start
                FROM calendar_event_links cel
                JOIN plate_schedule_events pse ON pse.id = cel.plate_schedule_event_id
                WHERE pse.plate_id = ?
                ORDER BY pse.scheduled_start ASC, cel.id ASC
                """,
                (plate_id,),
            )
        )


def list_daily_summary_links() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(conn.execute("SELECT * FROM calendar_daily_summary_links ORDER BY summary_date ASC"))


def get_calendar_link_by_schedule_event_id(schedule_event_id: int) -> Optional[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM calendar_event_links WHERE plate_schedule_event_id = ?",
            (schedule_event_id,),
        ).fetchone()


def upsert_calendar_link(
    schedule_event_id: int,
    *,
    provider: str,
    remote_calendar_id: str,
    remote_event_id: str,
    sync_status: str,
    last_error: Optional[str] = None,
) -> None:
    existing = get_calendar_link_by_schedule_event_id(schedule_event_id)
    timestamp = _now_iso()
    with get_connection() as conn:
        if existing:
            conn.execute(
                """
                UPDATE calendar_event_links
                SET provider = ?, remote_calendar_id = ?, remote_event_id = ?, last_synced_at = ?, sync_status = ?, last_error = ?
                WHERE plate_schedule_event_id = ?
                """,
                (
                    provider,
                    remote_calendar_id,
                    remote_event_id,
                    timestamp,
                    sync_status,
                    last_error,
                    schedule_event_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO calendar_event_links (
                    plate_schedule_event_id, provider, remote_calendar_id, remote_event_id, last_synced_at, sync_status, last_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    schedule_event_id,
                    provider,
                    remote_calendar_id,
                    remote_event_id,
                    timestamp,
                    sync_status,
                    last_error,
                ),
            )
        conn.commit()


def set_calendar_link_status(schedule_event_id: int, sync_status: str, last_error: Optional[str] = None) -> None:
    timestamp = _now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE calendar_event_links
            SET last_synced_at = ?, sync_status = ?, last_error = ?
            WHERE plate_schedule_event_id = ?
            """,
            (timestamp, sync_status, last_error, schedule_event_id),
        )
        conn.commit()


def delete_calendar_link(schedule_event_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM calendar_event_links WHERE plate_schedule_event_id = ?", (schedule_event_id,))
        conn.commit()


def get_daily_summary_link(summary_date: str) -> Optional[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM calendar_daily_summary_links WHERE summary_date = ?",
            (summary_date,),
        ).fetchone()


def upsert_daily_summary_link(
    summary_date: str,
    *,
    remote_calendar_id: str,
    remote_event_id: str,
    sync_status: str,
    last_error: Optional[str] = None,
) -> None:
    existing = get_daily_summary_link(summary_date)
    timestamp = _now_iso()
    with get_connection() as conn:
        if existing:
            conn.execute(
                """
                UPDATE calendar_daily_summary_links
                SET remote_calendar_id = ?, remote_event_id = ?, last_synced_at = ?, sync_status = ?, last_error = ?
                WHERE summary_date = ?
                """,
                (remote_calendar_id, remote_event_id, timestamp, sync_status, last_error, summary_date),
            )
        else:
            conn.execute(
                """
                INSERT INTO calendar_daily_summary_links (
                    summary_date, remote_calendar_id, remote_event_id, last_synced_at, sync_status, last_error
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (summary_date, remote_calendar_id, remote_event_id, timestamp, sync_status, last_error),
            )
        conn.commit()


def set_daily_summary_link_status(summary_date: str, sync_status: str, last_error: Optional[str] = None) -> None:
    timestamp = _now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE calendar_daily_summary_links
            SET last_synced_at = ?, sync_status = ?, last_error = ?
            WHERE summary_date = ?
            """,
            (timestamp, sync_status, last_error, summary_date),
        )
        conn.commit()


def delete_daily_summary_link(summary_date: str) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM calendar_daily_summary_links WHERE summary_date = ?", (summary_date,))
        conn.commit()


def list_calendar_links_to_delete() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(
            conn.execute(
                """
                SELECT cel.*, pse.status AS schedule_status, pse.action_required, p.status AS plate_status, p.calendar_sync_enabled, p.calendar_sync_excluded
                FROM calendar_event_links cel
                JOIN plate_schedule_events pse ON pse.id = cel.plate_schedule_event_id
                JOIN plates p ON p.id = pse.plate_id
                WHERE cel.sync_status IN ('synced', 'error')
                  AND (
                    p.status != 'active'
                    OR p.calendar_sync_enabled = 0
                    OR p.calendar_sync_excluded = 1
                    OR pse.status != 'pending'
                  )
                ORDER BY cel.id ASC
                """
            )
        )


def list_plate_calendar_overview() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return list(
            conn.execute(
                """
                SELECT
                    p.*,
                    COUNT(DISTINCT pse.id) AS total_schedule_events,
                    SUM(CASE WHEN pse.status = 'pending' THEN 1 ELSE 0 END) AS pending_schedule_events,
                    SUM(CASE WHEN cel.sync_status = 'synced' THEN 1 ELSE 0 END) AS synced_calendar_events,
                    SUM(CASE WHEN cel.sync_status = 'error' THEN 1 ELSE 0 END) AS errored_calendar_events
                FROM plates p
                LEFT JOIN plate_schedule_events pse ON pse.plate_id = p.id
                LEFT JOIN calendar_event_links cel ON cel.plate_schedule_event_id = pse.id
                GROUP BY p.id
                ORDER BY p.created_at DESC, p.id DESC
                """
            )
        )


def get_setting(key: str, default: Optional[dict] = None):
    with get_connection() as conn:
        row = conn.execute("SELECT value_json FROM app_settings WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    return json.loads(row["value_json"])


def set_setting(key: str, value) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value_json)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
            """,
            (key, json.dumps(value, ensure_ascii=False)),
        )
        conn.commit()


def update_schedule_event(
    schedule_event_id: int,
    *,
    scheduled_start: Optional[str] = None,
    status: Optional[str] = None,
    display_note: Optional[str] = None,
) -> None:
    fields = []
    params: list[object] = []
    if scheduled_start is not None:
        fields.append("scheduled_start = ?")
        params.append(scheduled_start)
    if status is not None:
        fields.append("status = ?")
        params.append(status)
    if display_note is not None:
        fields.append("display_note = ?")
        params.append(display_note)
    fields.append("updated_at = ?")
    params.append(_now_iso())
    params.append(schedule_event_id)
    with get_connection() as conn:
        conn.execute(
            f"UPDATE plate_schedule_events SET {', '.join(fields)} WHERE id = ?",
            params,
        )
        conn.commit()


def close_plate(plate_id: int, new_status: str) -> None:
    timestamp = _now_iso()
    with get_connection() as conn:
        conn.execute(
            "UPDATE plates SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, timestamp, plate_id),
        )
        conn.execute(
            """
            UPDATE plate_schedule_events
            SET status = 'cancelled', updated_at = ?
            WHERE plate_id = ? AND status = 'pending'
            """,
            (timestamp, plate_id),
        )
        conn.commit()


def delete_plate_permanently(plate_id: int) -> bool:
    return delete_plates_permanently([plate_id]) > 0


def delete_plates_permanently(plate_ids: Iterable[int]) -> int:
    unique_plate_ids = sorted({int(plate_id) for plate_id in plate_ids})
    if not unique_plate_ids:
        return 0

    deleted = 0
    with get_connection() as conn:
        for plate_id in unique_plate_ids:
            schedule_event_ids = [
                int(row["id"])
                for row in conn.execute(
                    "SELECT id FROM plate_schedule_events WHERE plate_id = ?",
                    (plate_id,),
                )
            ]
            if schedule_event_ids:
                placeholders = ", ".join("?" for _ in schedule_event_ids)
                conn.execute(
                    f"DELETE FROM calendar_event_links WHERE plate_schedule_event_id IN ({placeholders})",
                    schedule_event_ids,
                )
            conn.execute("DELETE FROM plate_schedule_events WHERE plate_id = ?", (plate_id,))
            cursor = conn.execute("DELETE FROM plates WHERE id = ?", (plate_id,))
            deleted += int(cursor.rowcount or 0)
        conn.commit()
    return deleted
