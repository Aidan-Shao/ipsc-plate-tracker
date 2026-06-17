from __future__ import annotations

import sys
import threading
from datetime import datetime, timedelta

from db import (
    delete_plates_permanently,
    delete_daily_summary_link,
    delete_calendar_link,
    enable_calendar_sync_for_all_active_plates,
    get_calendar_link_by_schedule_event_id,
    get_daily_summary_link,
    get_plate,
    get_setting,
    list_calendar_links_to_delete,
    list_calendar_links_for_plate,
    list_daily_summary_links,
    list_future_sync_candidate_events,
    list_pending_action_events,
    list_plates,
    set_calendar_link_status,
    set_daily_summary_link_status,
    set_setting,
    update_plate,
    upsert_calendar_link,
    upsert_daily_summary_link,
)
from protocol_store import get_protocol_by_id

APPLE_CONFIG_KEY = "apple_calendar_config"
APPLE_PROVIDER = "apple_eventkit"
DEFAULT_CALENDAR_NAME = "iPSC Plates"

SOURCE_TYPE_LABELS = {
    0: "On My Mac",
    1: "Exchange",
    2: "CalDAV",
    3: "iCloud",
    4: "Subscribed",
    5: "Birthdays",
}

SOURCE_TYPE_PRIORITY = {
    3: 0,  # iCloud / MobileMe
    1: 1,  # Exchange
    2: 2,  # CalDAV
    0: 3,  # Local
    5: 4,  # Birthdays
    4: 5,  # Subscribed
}

try:
    from Foundation import NSDate
    from EventKit import (
        EKAuthorizationStatusAuthorized,
        EKAuthorizationStatusDenied,
        EKAuthorizationStatusFullAccess,
        EKAuthorizationStatusNotDetermined,
        EKAuthorizationStatusRestricted,
        EKAuthorizationStatusWriteOnly,
        EKCalendar,
        EKEntityTypeEvent,
        EKEvent,
        EKEventStore,
        EKSpanThisEvent,
    )
except ImportError:  # pragma: no cover
    NSDate = None
    EKAuthorizationStatusAuthorized = 3
    EKAuthorizationStatusDenied = 2
    EKAuthorizationStatusFullAccess = 3
    EKAuthorizationStatusNotDetermined = 0
    EKAuthorizationStatusRestricted = 1
    EKAuthorizationStatusWriteOnly = 4
    EKCalendar = None
    EKEntityTypeEvent = None
    EKEvent = None
    EKEventStore = None
    EKSpanThisEvent = None


def get_apple_config() -> dict:
    config = get_setting(
        APPLE_CONFIG_KEY,
        default={
            "target_mode": "managed",
            "calendar_name": DEFAULT_CALENDAR_NAME,
            "selected_calendar_id": "",
            "selected_source_id": "",
            "auto_include_active_plates": True,
            "auto_sync_on_create": True,
            "sync_daily_summary": True,
            "summary_horizon_days": 14,
        },
    )
    return dict(config or {})


def save_apple_config(config: dict) -> None:
    set_setting(APPLE_CONFIG_KEY, config)


def _ensure_eventkit() -> None:
    if sys.platform != "darwin":
        raise RuntimeError("Apple Calendar sync only runs on macOS.")
    if EKEventStore is None or EKEvent is None or EKCalendar is None or NSDate is None:
        raise RuntimeError("EventKit bridge is unavailable. Install dependencies from requirements.txt.")


def _new_event_store():
    _ensure_eventkit()
    return EKEventStore.alloc().init()


def _status_label(status_code: int) -> str:
    if status_code == EKAuthorizationStatusNotDetermined:
        return "not_determined"
    if status_code == EKAuthorizationStatusRestricted:
        return "restricted"
    if status_code == EKAuthorizationStatusDenied:
        return "denied"
    if status_code == EKAuthorizationStatusWriteOnly:
        return "write_only"
    if status_code in {EKAuthorizationStatusAuthorized, EKAuthorizationStatusFullAccess}:
        return "full_access"
    return f"unknown_{status_code}"


def get_calendar_access_status() -> dict:
    if sys.platform != "darwin":
        return {
            "status": "unsupported_platform",
            "detail": "Apple Calendar sync requires macOS.",
            "granted": False,
            "can_read": False,
            "code": None,
        }
    if EKEventStore is None:
        return {
            "status": "missing_bridge",
            "detail": "Install `pyobjc-core`, `pyobjc-framework-Cocoa`, and `pyobjc-framework-EventKit`.",
            "granted": False,
            "can_read": False,
            "code": None,
        }
    code = int(EKEventStore.authorizationStatusForEntityType_(EKEntityTypeEvent))
    label = _status_label(code)
    detail = {
        "not_determined": "Calendar permission has not been granted yet.",
        "restricted": "Calendar permission is restricted by system policy.",
        "denied": "Calendar permission is denied. Re-enable it in System Settings > Privacy & Security > Calendars.",
        "write_only": "Write-only access is present. Full access is recommended for list/update/delete sync.",
        "full_access": "Calendar full access is available.",
    }.get(label, f"Calendar authorization status code: {code}")
    return {
        "status": label,
        "detail": detail,
        "granted": label == "full_access",
        "can_read": label == "full_access",
        "code": code,
    }


def request_calendar_access(timeout_seconds: int = 20) -> dict:
    _ensure_eventkit()
    before = get_calendar_access_status()
    if before["granted"]:
        return before

    store = _new_event_store()
    done = threading.Event()
    callback_error: list[str] = []

    def completion(granted, error) -> None:
        if error:
            callback_error.append(str(error))
        done.set()

    store.requestAccessToEntityType_completion_(EKEntityTypeEvent, completion)
    finished = done.wait(timeout_seconds)
    after = get_calendar_access_status()
    if not finished:
        raise RuntimeError("Timed out while waiting for Calendar permission response.")
    if callback_error:
        after["detail"] = callback_error[0]
    return after


def get_apple_preflight(config: dict) -> list[dict]:
    access = get_calendar_access_status()
    checks = [
        {
            "check": "Running on macOS",
            "status": "ok" if sys.platform == "darwin" else "missing",
            "detail": sys.platform,
        },
        {
            "check": "EventKit bridge installed",
            "status": "ok" if EKEventStore is not None else "missing",
            "detail": "PyObjC EventKit packages available." if EKEventStore is not None else "Install dependencies from requirements.txt.",
        },
        {
            "check": "Calendar access",
            "status": access["status"],
            "detail": access["detail"],
        },
        {
            "check": "Target mode",
            "status": "ok",
            "detail": "Dedicated app calendar" if config.get("target_mode", "managed") == "managed" else "Existing macOS calendar",
        },
        {
            "check": "Plate selection mode",
            "status": "enabled" if config.get("auto_include_active_plates", True) else "manual",
            "detail": "All active plate groups auto-sync" if config.get("auto_include_active_plates", True) else "Only explicitly enabled plate groups sync",
        },
        {
            "check": "Auto sync after create",
            "status": "enabled" if config.get("auto_sync_on_create", True) else "disabled",
            "detail": "New plate groups try to sync immediately after creation." if config.get("auto_sync_on_create", True) else "Sync only when triggered manually.",
        },
        {
            "check": "Daily summary mode",
            "status": "enabled" if config.get("sync_daily_summary", True) else "disabled",
            "detail": f"Horizon: {int(config.get('summary_horizon_days', 14) or 14)} day(s)",
        },
    ]
    return checks


def _source_label(source) -> str:
    title = source.title() or "Untitled source"
    source_type = int(source.sourceType())
    return f"{title} [{SOURCE_TYPE_LABELS.get(source_type, str(source_type))}]"


def list_sources() -> list[dict]:
    if not get_calendar_access_status()["can_read"]:
        return []
    store = _new_event_store()
    rows = []
    for source in store.sources() or []:
        rows.append(
            {
                "id": source.sourceIdentifier(),
                "title": source.title() or "",
                "source_type": int(source.sourceType()),
                "source_type_label": SOURCE_TYPE_LABELS.get(int(source.sourceType()), str(int(source.sourceType()))),
                "label": _source_label(source),
            }
        )
    rows.sort(key=lambda row: (SOURCE_TYPE_PRIORITY.get(row["source_type"], 99), row["title"].lower(), row["id"]))
    return rows


def _calendar_to_dict(calendar) -> dict:
    source = calendar.source()
    source_type = int(source.sourceType()) if source else -1
    return {
        "id": calendar.calendarIdentifier(),
        "title": calendar.title() or "",
        "allows_modifications": bool(calendar.allowsContentModifications()),
        "source_id": source.sourceIdentifier() if source else "",
        "source_title": source.title() if source else "",
        "source_type": source_type,
        "source_type_label": SOURCE_TYPE_LABELS.get(source_type, str(source_type)),
        "label": f"{calendar.title() or 'Untitled'} | {source.title() if source else 'Unknown source'} [{SOURCE_TYPE_LABELS.get(source_type, str(source_type))}]",
    }


def list_calendars(include_read_only: bool = False) -> list[dict]:
    if not get_calendar_access_status()["can_read"]:
        return []
    store = _new_event_store()
    rows = []
    for calendar in store.calendarsForEntityType_(EKEntityTypeEvent) or []:
        row = _calendar_to_dict(calendar)
        if not include_read_only and not row["allows_modifications"]:
            continue
        rows.append(row)
    rows.sort(key=lambda row: (row["title"].lower(), row["source_title"].lower(), row["id"]))
    return rows


def _get_source_by_id(store, source_id: str):
    if not source_id:
        return None
    for source in store.sources() or []:
        if source.sourceIdentifier() == source_id:
            return source
    return None


def _select_best_source(store, source_id: str):
    source = _get_source_by_id(store, source_id)
    if source is not None:
        return source

    candidates = list(store.sources() or [])
    if not candidates:
        return None
    candidates.sort(
        key=lambda item: (
            SOURCE_TYPE_PRIORITY.get(int(item.sourceType()), 99),
            (item.title() or "").lower(),
            item.sourceIdentifier(),
        )
    )
    return candidates[0]


def ensure_calendar(config: dict) -> dict:
    access = get_calendar_access_status()
    if not access["can_read"]:
        raise RuntimeError(access["detail"])

    store = _new_event_store()
    target_mode = config.get("target_mode", "managed")

    if target_mode == "existing":
        calendar_id = (config.get("selected_calendar_id") or "").strip()
        if not calendar_id:
            raise RuntimeError("Select an existing macOS calendar first.")
        calendar = store.calendarWithIdentifier_(calendar_id)
        if calendar is None:
            raise RuntimeError("The selected macOS calendar could not be found.")
        if not calendar.allowsContentModifications():
            raise RuntimeError("The selected macOS calendar is read-only.")
        return _calendar_to_dict(calendar)

    calendar_name = (config.get("calendar_name") or DEFAULT_CALENDAR_NAME).strip() or DEFAULT_CALENDAR_NAME
    selected_source_id = (config.get("selected_source_id") or "").strip()
    for calendar in store.calendarsForEntityType_(EKEntityTypeEvent) or []:
        if not calendar.allowsContentModifications():
            continue
        if (calendar.title() or "").strip() != calendar_name:
            continue
        source = calendar.source()
        if selected_source_id and source and source.sourceIdentifier() != selected_source_id:
            continue
        return _calendar_to_dict(calendar)

    source = _select_best_source(store, selected_source_id)
    if source is None:
        raise RuntimeError("No writable calendar source is available in macOS Calendar.")

    calendar = EKCalendar.calendarWithEventStore_(store)
    calendar.setTitle_(calendar_name)
    calendar.setSource_(source)
    success, error = store.saveCalendar_commit_error_(calendar, True, None)
    if not success:
        raise RuntimeError(str(error) if error else "Failed to create the target macOS calendar.")
    return _calendar_to_dict(calendar)


def _nsdate_for(dt: datetime):
    return NSDate.dateWithTimeIntervalSince1970_(dt.timestamp())


def _build_event_title(row) -> str:
    prefix = "[Plate Action]" if row["action_required"] else "[Plate Track]"
    return f"{prefix} {row['plate_name']} | {row['relative_day_label']} | {row['display_title']}"


def _build_event_notes(row) -> str:
    protocol = get_protocol_by_id(row["protocol_id"])
    protocol_name = protocol["protocol_name"] if protocol else row["protocol_id"]
    lines = [
        f"Plate group: {row['plate_name']}",
        f"Protocol: {protocol_name}",
        f"Stage: {row['relative_day_label']}",
        f"Event: {row['display_title']}",
        f"Action: {row['action_kind']}",
        f"Needs action: {'Yes' if row['action_required'] else 'No'}",
        f"Plate count / format: {row['plate_count']} / {row['plate_format']}",
        f"Cell line: {row['cell_line_name'] or 'Not set'}",
        f"Recipe available in app: {'Yes' if row['recipe_selectable'] else 'No'}",
    ]
    if row["display_note"]:
        lines.append(f"Notes: {row['display_note']}")
    return "\n".join(lines)


def _configure_event(event, calendar, *, title: str, notes: str, start_dt: datetime, end_dt: datetime) -> None:
    event.setCalendar_(calendar)
    event.setTitle_(title)
    event.setNotes_(notes)
    event.setLocation_("Plate workflow")
    event.setStartDate_(_nsdate_for(start_dt))
    event.setEndDate_(_nsdate_for(end_dt))


def _save_event(store, event) -> tuple[bool, str | None]:
    success, error = store.saveEvent_span_commit_error_(event, EKSpanThisEvent, True, None)
    return bool(success), str(error) if error else None


def _remove_event(store, event) -> tuple[bool, str | None]:
    success, error = store.removeEvent_span_commit_error_(event, EKSpanThisEvent, True, None)
    return bool(success), str(error) if error else None


def _build_daily_summary_title(summary_date: str, action_rows: list, no_action_rows: list) -> str:
    action_count = sum(int(row["plate_count"]) for row in action_rows)
    no_action_count = sum(int(row["plate_count"]) for row in no_action_rows)
    return f"[Plate Daily] {summary_date} | {action_count} need action | {no_action_count} no action"


def _build_daily_summary_notes(summary_date: str, action_rows: list, no_action_rows: list) -> str:
    lines = [f"Date: {summary_date}", "", "Needs action:"]
    if action_rows:
        for row in action_rows:
            lines.append(
                f"- {row['plate_name']} ({row['plate_count']} x {row['plate_format']}) | {row['action_kind']} | {row['relative_day_label']}"
            )
    else:
        lines.append("- None")

    lines.extend(["", "No action:"])
    if no_action_rows:
        for row in no_action_rows:
            lines.append(f"- {row['plate_name']} ({row['plate_count']} x {row['plate_format']})")
    else:
        lines.append("- None")
    return "\n".join(lines)


def sync_future_events(config: dict) -> dict:
    if config.get("auto_include_active_plates", True):
        enable_calendar_sync_for_all_active_plates()

    calendar_info = ensure_calendar(config)
    store = _new_event_store()
    calendar = store.calendarWithIdentifier_(calendar_info["id"])
    if calendar is None:
        raise RuntimeError("Target macOS calendar is no longer available.")

    created = 0
    updated = 0
    deleted = 0
    summary_created = 0
    summary_updated = 0
    summary_deleted = 0
    errors: list[str] = []

    now_iso = datetime.now().isoformat(timespec="seconds")
    included_plate_ids = {int(row["id"]) for row in _selected_active_plates(config)}
    for row in list_future_sync_candidate_events(now_iso):
        if int(row["plate_id"]) not in included_plate_ids:
            continue
        link = get_calendar_link_by_schedule_event_id(int(row["id"]))
        existing_event = None
        if link and link["remote_event_id"]:
            existing_event = store.eventWithIdentifier_(link["remote_event_id"])
        event = existing_event or EKEvent.eventWithEventStore_(store)

        start_dt = datetime.fromisoformat(row["scheduled_start"])
        end_dt = datetime.fromisoformat(row["scheduled_end"]) if row["scheduled_end"] else start_dt + timedelta(minutes=30)
        _configure_event(
            event,
            calendar,
            title=_build_event_title(row),
            notes=_build_event_notes(row),
            start_dt=start_dt,
            end_dt=end_dt,
        )
        ok, error = _save_event(store, event)
        if ok:
            upsert_calendar_link(
                int(row["id"]),
                provider=APPLE_PROVIDER,
                remote_calendar_id=calendar_info["id"],
                remote_event_id=event.eventIdentifier(),
                sync_status="synced",
                last_error=None,
            )
            if existing_event is None:
                created += 1
            else:
                updated += 1
            continue

        errors.append(f"schedule_event_id={row['id']}: {error or 'Unknown EventKit save failure'}")
        upsert_calendar_link(
            int(row["id"]),
            provider=APPLE_PROVIDER,
            remote_calendar_id=calendar_info["id"],
            remote_event_id=link["remote_event_id"] if link else "",
            sync_status="error",
            last_error=error,
        )

    for link in list_calendar_links_to_delete():
        if link["provider"] != APPLE_PROVIDER:
            continue
        try:
            existing_event = store.eventWithIdentifier_(link["remote_event_id"]) if link["remote_event_id"] else None
            if existing_event is not None:
                ok, error = _remove_event(store, existing_event)
                if not ok:
                    raise RuntimeError(error or "Unknown EventKit delete failure")
            set_calendar_link_status(int(link["plate_schedule_event_id"]), "deleted", None)
            deleted += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"delete schedule_event_id={link['plate_schedule_event_id']}: {exc}")
            set_calendar_link_status(int(link["plate_schedule_event_id"]), "error", str(exc))

    if config.get("sync_daily_summary", True):
        summary_result = _sync_daily_summary_events(config, store, calendar)
        summary_created += summary_result["created"]
        summary_updated += summary_result["updated"]
        summary_deleted += summary_result["deleted"]
        errors.extend(summary_result["errors"])
    else:
        summary_result = _delete_all_daily_summary_events(store)
        summary_deleted += summary_result["deleted"]
        errors.extend(summary_result["errors"])

    return {
        "calendar_id": calendar_info["id"],
        "calendar_title": calendar_info["title"],
        "created": created,
        "updated": updated,
        "deleted": deleted,
        "summary_created": summary_created,
        "summary_updated": summary_updated,
        "summary_deleted": summary_deleted,
        "errors": errors,
    }


def _selected_active_plates(config: dict) -> list:
    active_plates = [row for row in list_plates(statuses=["active"]) if not row["calendar_sync_excluded"]]
    if config.get("auto_include_active_plates", True):
        return active_plates
    return [row for row in active_plates if row["calendar_sync_enabled"]]


def _clear_plate_links_with_store(store, plate_id: int) -> dict:
    plate = get_plate(plate_id)
    if plate is None:
        raise RuntimeError(f"Plate group #{plate_id} was not found.")

    removed = 0
    errors: list[str] = []

    update_plate(plate_id, calendar_sync_enabled=False, calendar_sync_excluded=True)

    for link in list_calendar_links_for_plate(plate_id):
        if link["provider"] != APPLE_PROVIDER:
            continue
        try:
            existing_event = store.eventWithIdentifier_(link["remote_event_id"]) if link["remote_event_id"] else None
            if existing_event is not None:
                ok, error = _remove_event(store, existing_event)
                if not ok:
                    raise RuntimeError(error or "Unknown EventKit delete failure")
            delete_calendar_link(int(link["plate_schedule_event_id"]))
            removed += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"schedule_event_id={link['plate_schedule_event_id']}: {exc}")
            set_calendar_link_status(int(link["plate_schedule_event_id"]), "error", str(exc))

    return {
        "plate_id": plate_id,
        "plate_name": plate["plate_name"],
        "removed": removed,
        "errors": errors,
    }


def clear_plate_from_calendar(plate_id: int, config: dict | None = None) -> dict:
    access = get_calendar_access_status()
    if not access["can_read"]:
        raise RuntimeError(access["detail"])

    store = _new_event_store()
    result = _clear_plate_links_with_store(store, plate_id)
    follow_up = sync_future_events(config or get_apple_config())
    result["summary_created"] = follow_up["summary_created"]
    result["summary_updated"] = follow_up["summary_updated"]
    result["summary_deleted"] = follow_up["summary_deleted"]
    result["errors"].extend(follow_up["errors"])
    return result


def clear_plates_from_calendar(plate_ids: list[int], config: dict | None = None) -> dict:
    access = get_calendar_access_status()
    if not access["can_read"]:
        raise RuntimeError(access["detail"])

    unique_plate_ids = sorted({int(plate_id) for plate_id in plate_ids})
    if not unique_plate_ids:
        return {
            "plates_cleared": 0,
            "events_removed": 0,
            "plate_names": [],
            "summary_created": 0,
            "summary_updated": 0,
            "summary_deleted": 0,
            "errors": [],
        }

    store = _new_event_store()
    events_removed = 0
    errors: list[str] = []
    plate_names: list[str] = []

    for plate_id in unique_plate_ids:
        result = _clear_plate_links_with_store(store, plate_id)
        events_removed += int(result["removed"])
        plate_names.append(result["plate_name"])
        errors.extend(result["errors"])

    follow_up = sync_future_events(config or get_apple_config())
    errors.extend(follow_up["errors"])
    return {
        "plates_cleared": len(unique_plate_ids),
        "events_removed": events_removed,
        "plate_names": plate_names,
        "summary_created": follow_up["summary_created"],
        "summary_updated": follow_up["summary_updated"],
        "summary_deleted": follow_up["summary_deleted"],
        "errors": errors,
    }


def purge_plate_group(plate_id: int, config: dict | None = None) -> dict:
    return purge_plate_groups([plate_id], config)


def purge_plate_groups(plate_ids: list[int], config: dict | None = None) -> dict:
    unique_plate_ids = sorted({int(plate_id) for plate_id in plate_ids})
    if not unique_plate_ids:
        return {
            "plates_deleted": 0,
            "events_removed": 0,
            "plate_names": [],
            "summary_created": 0,
            "summary_updated": 0,
            "summary_deleted": 0,
            "warnings": [],
            "errors": [],
        }

    access = get_calendar_access_status()
    store = _new_event_store() if access["can_read"] else None

    events_removed = 0
    plate_names: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []
    found_plate_ids: list[int] = []

    for plate_id in unique_plate_ids:
        plate = get_plate(plate_id)
        if plate is None:
            continue
        found_plate_ids.append(plate_id)
        plate_names.append(plate["plate_name"])

        local_link_count = len(list_calendar_links_for_plate(plate_id))
        if store is not None:
            result = _clear_plate_links_with_store(store, plate_id)
            events_removed += int(result["removed"])
            errors.extend(result["errors"])
        elif local_link_count:
            warnings.append(
                f"{plate['plate_name']}: Calendar access unavailable, so only the local plate record was deleted."
            )

    plates_deleted = delete_plates_permanently(found_plate_ids)

    summary_created = 0
    summary_updated = 0
    summary_deleted = 0
    if store is not None:
        follow_up = sync_future_events(config or get_apple_config())
        summary_created = int(follow_up["summary_created"])
        summary_updated = int(follow_up["summary_updated"])
        summary_deleted = int(follow_up["summary_deleted"])
        errors.extend(follow_up["errors"])

    return {
        "plates_deleted": plates_deleted,
        "events_removed": events_removed,
        "plate_names": plate_names,
        "summary_created": summary_created,
        "summary_updated": summary_updated,
        "summary_deleted": summary_deleted,
        "warnings": warnings,
        "errors": errors,
    }


def get_sync_preview(config: dict) -> dict:
    now = datetime.now()
    now_iso = now.isoformat(timespec="seconds")
    included_plates = _selected_active_plates(config)
    included_by_id = {int(row["id"]): row for row in included_plates}

    future_rows = [
        row
        for row in list_future_sync_candidate_events(now_iso)
        if int(row["plate_id"]) in included_by_id
    ]

    track_previews = []
    action_preview_count = 0
    info_preview_count = 0
    for row in future_rows:
        title = _build_event_title(row)
        track_previews.append(
            {
                "schedule_event_id": int(row["id"]),
                "plate_group": row["plate_name"],
                "protocol_id": row["protocol_id"],
                "when": row["scheduled_start"],
                "action_kind": row["action_kind"],
                "stage": row["relative_day_label"],
                "display_title": row["display_title"],
                "action_required": bool(row["action_required"]),
                "subject": title,
            }
        )
        if row["action_required"]:
            action_preview_count += 1
        else:
            info_preview_count += 1

    summary_previews = []
    if config.get("sync_daily_summary", True):
        horizon_days = max(1, int(config.get("summary_horizon_days", 14) or 14))
        today = now.date()
        for offset in range(horizon_days):
            day = today + timedelta(days=offset)
            day_start = datetime.combine(day, datetime.min.time())
            day_end = day_start + timedelta(days=1)
            action_for_day = [
                row
                for row in list_pending_action_events(
                    day_start.isoformat(timespec="seconds"),
                    day_end.isoformat(timespec="seconds"),
                )
                if int(row["plate_id"]) in included_by_id
            ]
            action_plate_ids = {int(row["plate_id"]) for row in action_for_day}
            no_action_rows = [row for plate_id, row in included_by_id.items() if plate_id not in action_plate_ids]
            if not action_for_day and not no_action_rows:
                continue
            summary_previews.append(
                {
                    "summary_date": day.isoformat(),
                    "subject": _build_daily_summary_title(day.isoformat(), action_for_day, no_action_rows),
                    "action_groups": len(action_plate_ids),
                    "no_action_groups": len(no_action_rows),
                }
            )

    return {
        "sync_enabled_plate_groups": len(included_plates),
        "track_previews": track_previews,
        "action_preview_count": action_preview_count,
        "info_preview_count": info_preview_count,
        "summary_previews": summary_previews,
    }


def _sync_daily_summary_events(config: dict, store, calendar) -> dict:
    created = 0
    updated = 0
    deleted = 0
    errors: list[str] = []

    horizon_days = max(1, int(config.get("summary_horizon_days", 14) or 14))
    active_plates = _selected_active_plates(config)
    active_by_id = {int(row["id"]): row for row in active_plates}
    today = datetime.now().date()
    desired_dates: set[str] = set()

    for offset in range(horizon_days):
        day = today + timedelta(days=offset)
        day_start = datetime.combine(day, datetime.min.time())
        day_end = day_start + timedelta(days=1)
        action_rows = [
            row
            for row in list_pending_action_events(
                day_start.isoformat(timespec="seconds"),
                day_end.isoformat(timespec="seconds"),
            )
            if int(row["plate_id"]) in active_by_id
        ]
        action_plate_ids = {int(row["plate_id"]) for row in action_rows}
        no_action_rows = [row for plate_id, row in active_by_id.items() if plate_id not in action_plate_ids]
        if not action_rows and not no_action_rows:
            continue

        summary_date = day.isoformat()
        desired_dates.add(summary_date)
        link = get_daily_summary_link(summary_date)
        existing_event = None
        if link and link["remote_event_id"]:
            existing_event = store.eventWithIdentifier_(link["remote_event_id"])
        event = existing_event or EKEvent.eventWithEventStore_(store)

        _configure_event(
            event,
            calendar,
            title=_build_daily_summary_title(summary_date, action_rows, no_action_rows),
            notes=_build_daily_summary_notes(summary_date, action_rows, no_action_rows),
            start_dt=datetime.fromisoformat(f"{summary_date}T08:00:00"),
            end_dt=datetime.fromisoformat(f"{summary_date}T08:30:00"),
        )
        ok, error = _save_event(store, event)
        if ok:
            upsert_daily_summary_link(
                summary_date,
                remote_calendar_id=calendar.calendarIdentifier(),
                remote_event_id=event.eventIdentifier(),
                sync_status="synced",
                last_error=None,
            )
            if existing_event is None:
                created += 1
            else:
                updated += 1
            continue

        errors.append(f"daily_summary={summary_date}: {error or 'Unknown EventKit save failure'}")
        upsert_daily_summary_link(
            summary_date,
            remote_calendar_id=calendar.calendarIdentifier(),
            remote_event_id=link["remote_event_id"] if link else "",
            sync_status="error",
            last_error=error,
        )

    for link in list_daily_summary_links():
        if link["summary_date"] in desired_dates:
            continue
        try:
            existing_event = store.eventWithIdentifier_(link["remote_event_id"]) if link["remote_event_id"] else None
            if existing_event is not None:
                ok, error = _remove_event(store, existing_event)
                if not ok:
                    raise RuntimeError(error or "Unknown EventKit delete failure")
            delete_daily_summary_link(link["summary_date"])
            deleted += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"delete daily_summary={link['summary_date']}: {exc}")
            set_daily_summary_link_status(link["summary_date"], "error", str(exc))

    return {
        "created": created,
        "updated": updated,
        "deleted": deleted,
        "errors": errors,
    }


def _delete_all_daily_summary_events(store) -> dict:
    deleted = 0
    errors: list[str] = []
    for link in list_daily_summary_links():
        try:
            existing_event = store.eventWithIdentifier_(link["remote_event_id"]) if link["remote_event_id"] else None
            if existing_event is not None:
                ok, error = _remove_event(store, existing_event)
                if not ok:
                    raise RuntimeError(error or "Unknown EventKit delete failure")
            delete_daily_summary_link(link["summary_date"])
            deleted += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"delete daily_summary={link['summary_date']}: {exc}")
            set_daily_summary_link_status(link["summary_date"], "error", str(exc))
    return {"deleted": deleted, "errors": errors}
