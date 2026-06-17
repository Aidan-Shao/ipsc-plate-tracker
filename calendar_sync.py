from __future__ import annotations

import json
from pathlib import Path
from typing import Optional
from datetime import datetime, timedelta, timezone

import requests

from db import (
    delete_daily_summary_link,
    get_calendar_link_by_schedule_event_id,
    get_daily_summary_link,
    get_setting,
    list_daily_summary_links,
    list_calendar_links_to_delete,
    list_future_sync_candidate_events,
    list_pending_action_events,
    list_plates,
    set_calendar_link_status,
    set_daily_summary_link_status,
    set_setting,
    upsert_daily_summary_link,
    upsert_calendar_link,
)
from protocol_store import get_protocol_by_id

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
GRAPH_CONFIG_KEY = "ms_graph_config"
TOKEN_CACHE_PATH = Path(__file__).resolve().parent / "msal_token_cache.json"

try:
    import msal
except ImportError:  # pragma: no cover
    msal = None


def get_graph_config() -> dict:
    config = get_setting(
        GRAPH_CONFIG_KEY,
        default={
            "client_id": "",
            "authority": "https://login.microsoftonline.com/common",
            "calendar_name": "iPSC Plates",
            "selected_calendar_id": "",
            "sync_daily_summary": True,
            "summary_horizon_days": 14,
        },
    )
    return dict(config or {})


def save_graph_config(config: dict) -> None:
    set_setting(GRAPH_CONFIG_KEY, config)


def clear_token_cache() -> None:
    if TOKEN_CACHE_PATH.exists():
        TOKEN_CACHE_PATH.unlink()


def get_graph_preflight(config: dict) -> list[dict]:
    checks: list[dict] = []
    checks.append(
        {
            "check": "MSAL installed",
            "status": "ok" if msal is not None else "missing",
            "detail": "Python package `msal` is available." if msal is not None else "Install dependencies from requirements.txt.",
        }
    )
    client_id = config.get("client_id", "").strip()
    checks.append(
        {
            "check": "Client ID configured",
            "status": "ok" if client_id else "missing",
            "detail": client_id or "Enter the Microsoft Graph Application (client) ID.",
        }
    )
    authority = config.get("authority", "").strip()
    checks.append(
        {
            "check": "Authority configured",
            "status": "ok" if authority else "missing",
            "detail": authority or "Set authority, usually https://login.microsoftonline.com/common",
        }
    )
    calendar_name = config.get("calendar_name", "").strip()
    checks.append(
        {
            "check": "Calendar name configured",
            "status": "ok" if calendar_name else "missing",
            "detail": calendar_name or "Set the Outlook calendar name to create or reuse.",
        }
    )
    checks.append(
        {
            "check": "Daily summary mode",
            "status": "enabled" if config.get("sync_daily_summary", True) else "disabled",
            "detail": f"Horizon: {int(config.get('summary_horizon_days', 14) or 14)} day(s)",
        }
    )
    checks.append(
        {
            "check": "Token cache present",
            "status": "ok" if TOKEN_CACHE_PATH.exists() else "missing",
            "detail": str(TOKEN_CACHE_PATH) if TOKEN_CACHE_PATH.exists() else "No cached Graph token yet.",
        }
    )
    return checks


def _ensure_msal() -> None:
    if msal is None:
        raise RuntimeError("The 'msal' package is not installed. Run pip install -r requirements.txt.")


def _load_token_cache():
    _ensure_msal()
    cache = msal.SerializableTokenCache()
    if TOKEN_CACHE_PATH.exists():
        cache.deserialize(TOKEN_CACHE_PATH.read_text(encoding="utf-8"))
    return cache


def _save_token_cache(cache) -> None:
    if cache.has_state_changed:
        TOKEN_CACHE_PATH.write_text(cache.serialize(), encoding="utf-8")


def _get_public_client_app(config: dict):
    _ensure_msal()
    client_id = config.get("client_id", "").strip()
    authority = config.get("authority", "").strip()
    if not client_id:
        raise RuntimeError("Microsoft Graph client ID is required.")
    if not authority:
        raise RuntimeError("Microsoft Graph authority is required.")
    cache = _load_token_cache()
    app = msal.PublicClientApplication(client_id=client_id, authority=authority, token_cache=cache)
    return app, cache


def start_device_flow(config: dict) -> dict:
    app, cache = _get_public_client_app(config)
    flow = app.initiate_device_flow(scopes=["User.Read", "Calendars.ReadWrite", "offline_access"])
    _save_token_cache(cache)
    if "user_code" not in flow:
        raise RuntimeError(f"Failed to start device flow: {json.dumps(flow, ensure_ascii=False)}")
    return flow


def complete_device_flow(config: dict, flow: dict) -> dict:
    app, cache = _get_public_client_app(config)
    result = app.acquire_token_by_device_flow(flow)
    _save_token_cache(cache)
    if "access_token" not in result:
        raise RuntimeError(result.get("error_description") or json.dumps(result, ensure_ascii=False))
    return result


def get_access_token(config: dict) -> str:
    app, cache = _get_public_client_app(config)
    accounts = app.get_accounts()
    if accounts:
        result = app.acquire_token_silent(["User.Read", "Calendars.ReadWrite", "offline_access"], account=accounts[0])
        _save_token_cache(cache)
        if result and "access_token" in result:
            return result["access_token"]
    raise RuntimeError("No cached Microsoft Graph access token. Complete device login first.")


def _graph_request(method: str, path: str, token: str, *, payload: Optional[dict] = None, expected_statuses=(200, 201, 202, 204)):
    response = requests.request(
        method,
        f"{GRAPH_BASE_URL}{path}",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=45,
    )
    if response.status_code not in expected_statuses:
        raise RuntimeError(f"Graph API error {response.status_code}: {response.text}")
    if response.status_code == 204 or not response.content:
        return None
    return response.json()


def list_calendars(config: dict) -> list[dict]:
    token = get_access_token(config)
    body = _graph_request("GET", "/me/calendars", token)
    return body.get("value", []) if body else []


def ensure_calendar(config: dict) -> dict:
    token = get_access_token(config)
    calendars = list_calendars(config)
    selected_id = config.get("selected_calendar_id", "").strip()
    if selected_id:
        for calendar in calendars:
            if calendar.get("id") == selected_id:
                return calendar

    target_name = config.get("calendar_name", "iPSC Plates").strip() or "iPSC Plates"
    for calendar in calendars:
        if calendar.get("name") == target_name:
            config["selected_calendar_id"] = calendar["id"]
            save_graph_config(config)
            return calendar

    created = _graph_request("POST", "/me/calendars", token, payload={"name": target_name}, expected_statuses=(201,))
    config["selected_calendar_id"] = created["id"]
    save_graph_config(config)
    return created


def _build_event_payload(row, config: dict) -> dict:
    protocol = get_protocol_by_id(row["protocol_id"])
    protocol_name = protocol["protocol_name"] if protocol else row["protocol_id"]
    note = row["display_note"] or ""
    body_lines = [
        f"Plate group: {row['plate_name']}",
        f"Protocol: {protocol_name}",
        f"Stage: {row['relative_day_label']}",
        f"Action: {row['action_kind']}",
        f"Plate count / format: {row['plate_count']} / {row['plate_format']}",
        f"Cell line: {row['cell_line_name'] or 'Not set'}",
        f"Recipe available in app: {'Yes' if row['recipe_selectable'] else 'No'}",
    ]
    if note:
        body_lines.append(f"Notes: {note}")

    start_dt_local = datetime.fromisoformat(row["scheduled_start"]).astimezone()
    end_dt_local = (
        datetime.fromisoformat(row["scheduled_end"]).astimezone()
        if row["scheduled_end"]
        else start_dt_local + timedelta(minutes=30)
    )
    start_utc = start_dt_local.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    end_utc = end_dt_local.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")

    return {
        "subject": f"[Plate] {row['plate_name']} | {row['action_kind']} | {row['relative_day_label']}",
        "body": {
            "contentType": "Text",
            "content": "\n".join(body_lines),
        },
        "start": {"dateTime": start_utc, "timeZone": "UTC"},
        "end": {"dateTime": end_utc, "timeZone": "UTC"},
        "categories": ["iPSC Plates"],
        "location": {"displayName": "Plate workflow"},
        "allowNewTimeProposals": False,
    }


def sync_future_events(config: dict) -> dict:
    token = get_access_token(config)
    calendar = ensure_calendar(config)
    calendar_id = calendar["id"]

    created = 0
    updated = 0
    deleted = 0
    summary_created = 0
    summary_updated = 0
    summary_deleted = 0
    errors: list[str] = []

    from datetime import datetime

    now_iso = datetime.now().isoformat(timespec="seconds")
    for row in list_future_sync_candidate_events(now_iso):
        payload = _build_event_payload(row, config)
        link = get_calendar_link_by_schedule_event_id(int(row["id"]))
        try:
            if link and link["remote_event_id"]:
                _graph_request(
                    "PATCH",
                    f"/me/calendars/{calendar_id}/events/{link['remote_event_id']}",
                    token,
                    payload=payload,
                    expected_statuses=(200,),
                )
                upsert_calendar_link(
                    int(row["id"]),
                    provider="microsoft_graph",
                    remote_calendar_id=calendar_id,
                    remote_event_id=link["remote_event_id"],
                    sync_status="synced",
                    last_error=None,
                )
                updated += 1
            else:
                created_body = _graph_request(
                    "POST",
                    f"/me/calendars/{calendar_id}/events",
                    token,
                    payload=payload,
                    expected_statuses=(201,),
                )
                upsert_calendar_link(
                    int(row["id"]),
                    provider="microsoft_graph",
                    remote_calendar_id=calendar_id,
                    remote_event_id=created_body["id"],
                    sync_status="synced",
                    last_error=None,
                )
                created += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"schedule_event_id={row['id']}: {exc}")
            upsert_calendar_link(
                int(row["id"]),
                provider="microsoft_graph",
                remote_calendar_id=calendar_id,
                remote_event_id=link["remote_event_id"] if link else "",
                sync_status="error",
                last_error=str(exc),
            )

    for link in list_calendar_links_to_delete():
        try:
            _graph_request(
                "DELETE",
                f"/me/calendars/{link['remote_calendar_id']}/events/{link['remote_event_id']}",
                token,
                expected_statuses=(204,),
            )
            set_calendar_link_status(int(link["plate_schedule_event_id"]), "deleted", None)
            deleted += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"delete schedule_event_id={link['plate_schedule_event_id']}: {exc}")
            set_calendar_link_status(int(link["plate_schedule_event_id"]), "error", str(exc))

    if config.get("sync_daily_summary", True):
        summary_result = _sync_daily_summary_events(config, token, calendar_id)
        summary_created += summary_result["created"]
        summary_updated += summary_result["updated"]
        summary_deleted += summary_result["deleted"]
        errors.extend(summary_result["errors"])
    else:
        summary_result = _delete_all_daily_summary_events(token)
        summary_deleted += summary_result["deleted"]
        errors.extend(summary_result["errors"])

    return {
        "calendar_id": calendar_id,
        "created": created,
        "updated": updated,
        "deleted": deleted,
        "summary_created": summary_created,
        "summary_updated": summary_updated,
        "summary_deleted": summary_deleted,
        "errors": errors,
    }


def get_sync_preview(config: dict) -> dict:
    now = datetime.now()
    now_iso = now.isoformat(timespec="seconds")
    action_rows = list_future_sync_candidate_events(now_iso)
    sync_enabled_active_plates = [row for row in list_plates(statuses=["active"]) if row["calendar_sync_enabled"]]
    sync_enabled_active_by_id = {int(row["id"]): row for row in sync_enabled_active_plates}
    action_previews = []
    for row in action_rows:
        payload = _build_event_payload(row, config)
        action_previews.append(
            {
                "schedule_event_id": int(row["id"]),
                "plate_group": row["plate_name"],
                "protocol_id": row["protocol_id"],
                "when": row["scheduled_start"],
                "action_kind": row["action_kind"],
                "stage": row["relative_day_label"],
                "subject": payload["subject"],
            }
        )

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
                if int(row["plate_id"]) in sync_enabled_active_by_id
            ]
            action_plate_ids = {int(row["plate_id"]) for row in action_for_day}
            no_action_rows = [
                row for plate_id, row in sync_enabled_active_by_id.items() if plate_id not in action_plate_ids
            ]
            if not action_for_day and not no_action_rows:
                continue
            payload = _build_daily_summary_payload(day.isoformat(), action_for_day, no_action_rows)
            summary_previews.append(
                {
                    "summary_date": day.isoformat(),
                    "subject": payload["subject"],
                    "action_groups": len(action_plate_ids),
                    "no_action_groups": len(no_action_rows),
                }
            )

    return {
        "action_previews": action_previews,
        "summary_previews": summary_previews,
        "sync_enabled_plate_groups": len(sync_enabled_active_plates),
    }


def _build_daily_summary_payload(summary_date: str, action_rows: list, no_action_rows: list) -> dict:
    action_count = sum(int(row["plate_count"]) for row in action_rows)
    no_action_count = sum(int(row["plate_count"]) for row in no_action_rows)
    subject = f"[Plate Daily] {summary_date} | {action_count} need action | {no_action_count} no action"

    body_lines = [f"Date: {summary_date}", ""]
    body_lines.append("Needs action:")
    if action_rows:
        for row in action_rows:
            body_lines.append(
                f"- {row['plate_name']} ({row['plate_count']} x {row['plate_format']}) | {row['action_kind']} | {row['relative_day_label']}"
            )
    else:
        body_lines.append("- None")

    body_lines.append("")
    body_lines.append("No action:")
    if no_action_rows:
        for row in no_action_rows:
            body_lines.append(
                f"- {row['plate_name']} ({row['plate_count']} x {row['plate_format']})"
            )
    else:
        body_lines.append("- None")

    start_local = datetime.fromisoformat(f"{summary_date}T08:00:00").astimezone()
    end_local = start_local + timedelta(minutes=30)
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")

    return {
        "subject": subject,
        "body": {"contentType": "Text", "content": "\n".join(body_lines)},
        "start": {"dateTime": start_utc, "timeZone": "UTC"},
        "end": {"dateTime": end_utc, "timeZone": "UTC"},
        "categories": ["iPSC Plates", "Daily Summary"],
        "location": {"displayName": "Plate workflow"},
        "allowNewTimeProposals": False,
    }


def _sync_daily_summary_events(config: dict, token: str, calendar_id: str) -> dict:
    created = 0
    updated = 0
    deleted = 0
    errors: list[str] = []

    horizon_days = max(1, int(config.get("summary_horizon_days", 14) or 14))
    active_plates = [row for row in list_plates(statuses=["active"]) if row["calendar_sync_enabled"]]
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
        payload = _build_daily_summary_payload(summary_date, action_rows, no_action_rows)
        link = get_daily_summary_link(summary_date)
        try:
            if link and link["remote_event_id"]:
                _graph_request(
                    "PATCH",
                    f"/me/calendars/{calendar_id}/events/{link['remote_event_id']}",
                    token,
                    payload=payload,
                    expected_statuses=(200,),
                )
                upsert_daily_summary_link(
                    summary_date,
                    remote_calendar_id=calendar_id,
                    remote_event_id=link["remote_event_id"],
                    sync_status="synced",
                    last_error=None,
                )
                updated += 1
            else:
                created_body = _graph_request(
                    "POST",
                    f"/me/calendars/{calendar_id}/events",
                    token,
                    payload=payload,
                    expected_statuses=(201,),
                )
                upsert_daily_summary_link(
                    summary_date,
                    remote_calendar_id=calendar_id,
                    remote_event_id=created_body["id"],
                    sync_status="synced",
                    last_error=None,
                )
                created += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"daily_summary {summary_date}: {exc}")
            upsert_daily_summary_link(
                summary_date,
                remote_calendar_id=calendar_id,
                remote_event_id=link["remote_event_id"] if link else "",
                sync_status="error",
                last_error=str(exc),
            )

    for link in list_daily_summary_links():
        summary_date = link["summary_date"]
        if summary_date not in desired_dates and link["sync_status"] in {"synced", "error"}:
            try:
                _graph_request(
                    "DELETE",
                    f"/me/calendars/{link['remote_calendar_id']}/events/{link['remote_event_id']}",
                    token,
                    expected_statuses=(204,),
                )
                set_daily_summary_link_status(summary_date, "deleted", None)
                delete_daily_summary_link(summary_date)
                deleted += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"delete daily_summary {summary_date}: {exc}")
                set_daily_summary_link_status(summary_date, "error", str(exc))

    return {"created": created, "updated": updated, "deleted": deleted, "errors": errors}


def _delete_all_daily_summary_events(token: str) -> dict:
    deleted = 0
    errors: list[str] = []
    for link in list_daily_summary_links():
        try:
            _graph_request(
                "DELETE",
                f"/me/calendars/{link['remote_calendar_id']}/events/{link['remote_event_id']}",
                token,
                expected_statuses=(204,),
            )
            delete_daily_summary_link(link["summary_date"])
            deleted += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"delete daily_summary {link['summary_date']}: {exc}")
            set_daily_summary_link_status(link["summary_date"], "error", str(exc))
    return {"deleted": deleted, "errors": errors}
