from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta

import pandas as pd
import streamlit as st

from db import (
    close_plate,
    delete_stock_item,
    get_plate,
    get_stock_map,
    init_db,
    list_plate_calendar_overview,
    list_overdue_action_events,
    list_pending_action_events,
    list_pending_recipe_events,
    list_plates,
    list_schedule_events_for_plate,
    list_stock_items,
    list_upcoming_action_events,
    upsert_stock_item,
    update_schedule_event,
    create_plate,
    update_plate,
    list_calendar_links,
    list_daily_summary_links,
)
from apple_calendar_sync import (
    clear_plate_from_calendar,
    clear_plates_from_calendar,
    ensure_calendar,
    get_apple_config,
    get_apple_preflight,
    get_calendar_access_status,
    get_sync_preview,
    list_calendars,
    list_sources,
    purge_plate_group,
    purge_plate_groups,
    request_calendar_access,
    save_apple_config,
    sync_future_events,
)
from protocol_store import (
    DATA_PATH,
    event_display,
    event_search_blob,
    get_anchor_events,
    get_branch_options,
    get_event_by_id,
    get_protocol_by_id,
    get_protocols,
    protocol_search_blob,
    validate_protocol_schedule,
)
from recipe import SUPPORTED_STOCK_UNITS, render_recipe_calculator
from schedule_engine import expand_schedule


def combine_date_time(chosen_date: date, chosen_time: time) -> datetime:
    return datetime.combine(chosen_date, chosen_time.replace(second=0, microsecond=0))


def protocol_label(protocol: dict) -> str:
    return f"{protocol['protocol_name']} | {protocol['paper_title']}"


def plate_label(plate_row) -> str:
    return f"#{plate_row['id']} | {plate_row['plate_name']} | {plate_row['protocol_id']} | {plate_row['status']}"


def option_index_by_value(options: list[str], value: str) -> int:
    if value in options:
        return options.index(value)
    return 0


def queue_notice(level: str, message: str) -> None:
    st.session_state["plate_notice"] = {"level": level, "message": message}


def render_queued_notice() -> None:
    notice = st.session_state.pop("plate_notice", None)
    if not notice:
        return
    level = notice.get("level", "info")
    message = notice.get("message", "")
    if level == "success":
        st.success(message)
    elif level == "warning":
        st.warning(message)
    elif level == "error":
        st.error(message)
    else:
        st.info(message)


def build_action_events_df(rows: list) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["When", "Plate", "Protocol", "Action", "Stage", "Notes"])
    return pd.DataFrame(
        [
            {
                "When": row["scheduled_start"],
                "Plate": row["plate_name"],
                "Protocol": row["protocol_id"],
                "Action": row["action_kind"],
                "Stage": row["relative_day_label"],
                "Notes": row["display_title"],
            }
            for row in rows
        ]
    )


def build_plate_df(rows: list) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["Plate", "Protocol", "Plate count", "Format", "Cell line"])
    return pd.DataFrame(
        [
            {
                "Plate": row["plate_name"],
                "Protocol": row["protocol_id"],
                "Plate count": row["plate_count"],
                "Format": row["plate_format"],
                "Cell line": row["cell_line_name"] or "",
            }
            for row in rows
        ]
    )


def build_plate_calendar_overview_df(rows: list, auto_include_active_plates: bool) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(
            columns=[
                "Plate",
                "Status",
                "Protocol",
                "Calendar state",
                "Pending events",
                "Synced calendar events",
                "Sync errors",
            ]
        )
    items = []
    for row in rows:
        if row["calendar_sync_excluded"]:
            calendar_state = "Excluded"
        elif auto_include_active_plates and row["status"] == "active":
            calendar_state = "Included (Auto)"
        elif row["calendar_sync_enabled"]:
            calendar_state = "Included"
        else:
            calendar_state = "Not included"
        items.append(
            {
                "Plate": row["plate_name"],
                "Status": row["status"],
                "Protocol": row["protocol_id"],
                "Calendar state": calendar_state,
                "Pending events": int(row["pending_schedule_events"] or 0),
                "Synced calendar events": int(row["synced_calendar_events"] or 0),
                "Sync errors": int(row["errored_calendar_events"] or 0),
            }
        )
    return pd.DataFrame(items)


def build_stock_df(rows: list) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["Reagent", "Stock value", "Stock unit", "Notes"])
    return pd.DataFrame(
        [
            {
                "Reagent": row["reagent_name"],
                "Stock value": row["stock_value"],
                "Stock unit": row["stock_unit"],
                "Notes": row["notes"] or "",
            }
            for row in rows
        ]
    )


def event_additive_summary(event: dict) -> str:
    parts = []
    for additive in event.get("additives", []):
        parts.append(f"{additive['name']} {additive['target_value']:g} {additive['target_unit']}")
    for additive in event.get("fixed_dose_additives", []) or []:
        parts.append(f"{additive['name']} {additive['dose_value']:g} {additive['dose_unit']}")
    return "; ".join(parts) if parts else "None"


def event_base_medium(event: dict) -> str:
    return event.get("base_medium", "") or "Not specified"


def full_plate_media_ml(plate_format: str, plate_count: int) -> float:
    if plate_format == "24-well":
        return float(plate_count) * 12.0
    if plate_format == "6-well":
        return float(plate_count) * 12.0
    raise ValueError(f"Unsupported plate format: {plate_format}")


def event_missing_stocks(event: dict, stock_defaults: dict[str, dict]) -> list[str]:
    missing = []
    for additive in event.get("additives", []):
        reagent_name = additive.get("name", "").strip()
        stock_default = stock_defaults.get(reagent_name, {})
        if not stock_default.get("value") or not stock_default.get("unit"):
            missing.append(reagent_name)
    return missing


def build_recipe_groups(today_events: list) -> list[dict]:
    grouped: dict[tuple[str, str], dict] = {}
    for row in [item for item in today_events if item["recipe_selectable"]]:
        key = (row["protocol_id"], row["protocol_event_id"])
        protocol = get_protocol_by_id(row["protocol_id"])
        event = get_event_by_id(protocol, row["protocol_event_id"]) if protocol else None
        if event is None:
            continue
        group = grouped.setdefault(
            key,
            {
                "protocol": protocol,
                "event": event,
                "plate_groups": [],
                "total_plates": 0,
                "total_prep_ml": 0.0,
            },
        )
        group["plate_groups"].append(row)
        group["total_plates"] += int(row["plate_count"])
        group["total_prep_ml"] += full_plate_media_ml(row["plate_format"], int(row["plate_count"]))
    return list(grouped.values())


def sync_after_local_changes(action_label: str) -> None:
    config = get_apple_config()
    if not config.get("auto_sync_on_create", True):
        queue_notice("info", f"{action_label} Calendar auto-sync is currently off.")
        return

    access = get_calendar_access_status()
    if not access["can_read"]:
        queue_notice("info", f"{action_label} Grant Calendar access to sync updates automatically.")
        return

    try:
        result = sync_future_events(config)
    except Exception as exc:  # noqa: BLE001
        queue_notice("warning", f"{action_label} Calendar auto-sync failed: {exc}")
        return

    queue_notice(
        "success",
        f"{action_label} Apple Calendar updated: +{result['created']} / ~{result['updated']} / -{result['deleted']} track events.",
    )


def queue_purge_notice(result: dict, *, success_message: str) -> None:
    if result["errors"]:
        queue_notice("warning", success_message + " Some Apple Calendar deletions failed: " + " | ".join(result["errors"][:3]))
        return
    if result["warnings"]:
        queue_notice("warning", success_message + " " + " | ".join(result["warnings"][:3]))
        return
    queue_notice("success", success_message)


def render_missing_stock_alerts(today_events: list, stock_defaults: dict[str, dict]) -> None:
    missing_map: dict[str, set[str]] = {}
    for row in [item for item in today_events if item["recipe_selectable"]]:
        protocol = get_protocol_by_id(row["protocol_id"])
        event = get_event_by_id(protocol, row["protocol_event_id"]) if protocol else None
        if event is None:
            continue
        missing = event_missing_stocks(event, stock_defaults)
        if missing:
            key = f"{row['plate_name']} | {row['relative_day_label']} | {row['display_title']}"
            missing_map[key] = set(missing)

    if not missing_map:
        st.success("All recipe-capable events today have saved stock defaults.")
        return

    st.warning("Some of today's media changes are missing saved stock defaults.")
    stock_gap_rows = []
    for event_label, reagents in missing_map.items():
        stock_gap_rows.append(
            {
                "Today task": event_label,
                "Missing stock defaults": ", ".join(sorted(reagents)),
            }
        )
    st.dataframe(pd.DataFrame(stock_gap_rows), width="stretch", hide_index=True)


def build_today_bench_sheet(today_events: list, recipe_groups: list[dict], stock_defaults: dict[str, dict]) -> str:
    lines = [f"Today Bench Sheet - {date.today().isoformat()}", ""]
    lines.append("Action list:")
    if today_events:
        for row in today_events:
            protocol = get_protocol_by_id(row["protocol_id"])
            event = get_event_by_id(protocol, row["protocol_event_id"]) if protocol else None
            additives = event_additive_summary(event or {})
            lines.append(
                f"- {row['plate_name']} | {row['relative_day_label']} | {row['display_title']} | "
                f"{event_base_medium(event or {})} | {additives}"
            )
    else:
        lines.append("- No action-required plates today")

    lines.extend(["", "Batch recipes:"])
    if recipe_groups:
        for group in recipe_groups:
            missing = event_missing_stocks(group["event"], stock_defaults)
            missing_text = f" | Missing defaults: {', '.join(missing)}" if missing else ""
            lines.append(
                f"- {group['protocol']['protocol_id']} | {group['event']['timepoint']} | {group['event']['event_label']} | "
                f"{group['total_prep_ml']:.1f} mL | {event_base_medium(group['event'])} | {event_additive_summary(group['event'])}{missing_text}"
            )
    else:
        lines.append("- No batch recipes today")
    return "\n".join(lines)


def render_dashboard() -> None:
    st.subheader("Today Worklist")
    render_queued_notice()
    stock_defaults = get_stock_map()
    active_plates = list_plates(statuses=["active"])
    today_start = datetime.combine(date.today(), time.min)
    tomorrow_start = today_start + timedelta(days=1)
    next_week = today_start + timedelta(days=7)

    today_events = list_pending_action_events(today_start.isoformat(timespec="seconds"), tomorrow_start.isoformat(timespec="seconds"))
    overdue_events = list_overdue_action_events(today_start.isoformat(timespec="seconds"))
    upcoming_events = list_upcoming_action_events(today_start.isoformat(timespec="seconds"), next_week.isoformat(timespec="seconds"))

    active_plate_ids = {row["id"] for row in active_plates}
    action_plate_ids = {row["plate_id"] for row in today_events}
    no_action_plates = [row for row in active_plates if row["id"] in active_plate_ids - action_plate_ids]

    total_plate_count = sum(int(row["plate_count"]) for row in active_plates)
    action_plate_count = sum(int(row["plate_count"]) for row in active_plates if row["id"] in action_plate_ids)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Active plate groups", len(active_plates))
    c2.metric("Underlying plates", total_plate_count)
    c3.metric("Groups needing action today", len(action_plate_ids))
    c4.metric("Plates needing action today", action_plate_count)

    st.markdown("### Stock Check")
    render_missing_stock_alerts(today_events, stock_defaults)

    st.markdown("### Today Action List")
    if today_events:
        worklist_rows = []
        for row in today_events:
            protocol = get_protocol_by_id(row["protocol_id"])
            event = get_event_by_id(protocol, row["protocol_event_id"]) if protocol else None
            worklist_rows.append(
                {
                    "When": row["scheduled_start"],
                    "Plate": row["plate_name"],
                    "Protocol": row["protocol_id"],
                    "Stage": row["relative_day_label"],
                    "Action": row["display_title"],
                    "Base medium": event_base_medium(event or {}),
                    "Cytokines / factors": event_additive_summary(event or {}),
                }
            )
        st.dataframe(pd.DataFrame(worklist_rows), width="stretch", hide_index=True)
    else:
        st.info("No active plate groups require action today.")

    recipe_groups = build_recipe_groups(today_events)
    render_today_batch_recipe(recipe_groups, stock_defaults)

    st.markdown("### Bench Sheet")
    bench_sheet_text = build_today_bench_sheet(today_events, recipe_groups, stock_defaults)
    st.code(bench_sheet_text)

    if today_events:
        render_today_done_actions(today_events)

    st.markdown("### No Action Today")
    if no_action_plates:
        st.dataframe(build_plate_df(no_action_plates), width="stretch", hide_index=True)
    else:
        st.info("All active plate groups have at least one action today.")

    st.markdown("### Overdue")
    if overdue_events:
        st.warning("These action-required events are still pending before today.")
        st.dataframe(build_action_events_df(overdue_events), width="stretch", hide_index=True)
    else:
        st.success("No overdue action-required events.")

    st.markdown("### Upcoming 7 Days")
    if upcoming_events:
        st.dataframe(build_action_events_df(upcoming_events), width="stretch", hide_index=True)
    else:
        st.info("No upcoming action-required events in the next 7 days.")


def render_today_batch_recipe(recipe_groups: list[dict], stock_defaults: dict[str, dict]) -> None:
    st.markdown("### Batch Recipe For Today")
    if not recipe_groups:
        st.info("No recipe-capable medium changes are ready for batch calculation today.")
        return

    summary_rows = []
    for group in recipe_groups:
        event = group["event"]
        missing = event_missing_stocks(event, stock_defaults)
        summary_rows.append(
            {
                "Protocol": group["protocol"]["protocol_id"],
                "Stage": event["timepoint"],
                "Event": event["event_label"],
                "Plate groups": len(group["plate_groups"]),
                "Underlying plates": group["total_plates"],
                "Suggested prep volume (mL)": f"{group['total_prep_ml']:.1f}",
                "Base medium": event_base_medium(event),
                "Cytokines / factors": event_additive_summary(event),
                "Missing stock defaults": ", ".join(missing) if missing else "",
            }
        )

    st.dataframe(pd.DataFrame(summary_rows), width="stretch", hide_index=True)

    labels = [
        f"{group['protocol']['protocol_id']} | {group['event']['timepoint']} | {group['event']['event_label']} | {group['total_prep_ml']:.1f} mL"
        for group in recipe_groups
    ]
    selected_label = st.selectbox("Calculate today's batch mix", labels, key="today_batch_recipe_selector")
    selected_group = recipe_groups[labels.index(selected_label)]
    st.caption(
        "Default assumption: one full 24-well plate or one full 6-well plate both use 12 mL total medium. "
        "You can still override the prep batch volume below if needed."
    )
    render_recipe_calculator(
        selected_group["protocol"],
        selected_group["event"],
        key_prefix=f"today_batch_{selected_group['protocol']['protocol_id']}_{selected_group['event']['event_id']}",
        default_plate_format="24-well",
        default_plate_count=max(1, int(selected_group["total_plates"])),
        default_prep_volume_ml=float(selected_group["total_prep_ml"]),
        lock_plate_defaults=False,
        stock_defaults=stock_defaults,
        default_volume_mode="Use prep batch volume",
    )


def render_today_done_actions(today_events: list) -> None:
    st.markdown("### Mark Today Done")
    labels = [
        f"#{row['id']} | {row['plate_name']} | {row['relative_day_label']} | {row['display_title']}"
        for row in today_events
    ]
    selected_labels = st.multiselect(
        "Select completed tasks",
        options=labels,
        key="today_done_multiselect",
    )
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Mark selected tasks done", disabled=not selected_labels):
            selected_rows = [today_events[labels.index(label)] for label in selected_labels]
            for row in selected_rows:
                update_schedule_event(int(row["id"]), status="done")
            sync_after_local_changes(f"Marked {len(selected_rows)} today task(s) as done.")
            st.rerun()
    with c2:
        if st.button("Skip selected tasks", disabled=not selected_labels):
            selected_rows = [today_events[labels.index(label)] for label in selected_labels]
            for row in selected_rows:
                update_schedule_event(int(row["id"]), status="skipped")
            sync_after_local_changes(f"Skipped {len(selected_rows)} today task(s).")
            st.rerun()


def render_create_plate(protocols: list[dict]) -> None:
    st.markdown("### Create Plate Group")
    with st.form("create_plate_form"):
        selected_protocol_label = st.selectbox(
            "Protocol",
            [protocol_label(protocol) for protocol in protocols],
        )
        selected_protocol = protocols[[protocol_label(protocol) for protocol in protocols].index(selected_protocol_label)]
        branch_options = get_branch_options(selected_protocol)
        anchor_events = get_anchor_events(selected_protocol)

        plate_name = st.text_input("Plate group name")
        c1, c2 = st.columns(2)
        with c1:
            start_date = st.date_input("Start date", value=date.today())
        with c2:
            start_time = st.time_input("Start time", value=time(hour=9, minute=0))

        anchor_labels = [event_display(event) for event in anchor_events]
        selected_anchor_label = st.selectbox("Start anchor", anchor_labels)
        selected_anchor = anchor_events[anchor_labels.index(selected_anchor_label)]

        c3, c4 = st.columns(2)
        with c3:
            plate_format = st.selectbox("Plate format", ["24-well", "6-well"])
        with c4:
            plate_count = st.number_input("Plate count", min_value=1, value=1, step=1)

        cell_line_name = st.text_input("Cell line name")

        selected_branch_keys = []
        seeding_density_value = 0.0
        seeding_density_unit = "cells/well"
        with st.expander("Optional advanced plate details"):
            c6, c7 = st.columns(2)
            with c6:
                seeding_density_value = st.number_input("Seeding density", min_value=0.0, value=0.0, step=1000.0)
            with c7:
                seeding_density_unit = st.text_input("Density unit", value="cells/well")

            if branch_options:
                selected_branch_keys = st.multiselect(
                    "Branch options",
                    options=[option["key"] for option in branch_options],
                    format_func=lambda key: next(option["label"] for option in branch_options if option["key"] == key),
                )

        submitted = st.form_submit_button("Create plate group")
        st.caption("New plate groups are included in Apple Calendar sync automatically.")

    if not submitted:
        return

    if not plate_name.strip():
        st.error("Plate group name is required.")
        return

    start_datetime = combine_date_time(start_date, start_time)
    branch_flags = {key: True for key in selected_branch_keys}
    try:
        schedule_events, warnings = expand_schedule(
            protocol=selected_protocol,
            start_datetime=start_datetime,
            anchor_event_id=selected_anchor["event_id"],
            branch_flags=branch_flags,
        )
    except Exception as exc:  # noqa: BLE001
        st.error(f"Failed to generate schedule: {exc}")
        return

    plate_id = create_plate(
        {
            "plate_name": plate_name.strip(),
            "protocol_id": selected_protocol["protocol_id"],
            "start_datetime": start_datetime.isoformat(timespec="seconds"),
            "start_anchor_event_id": selected_anchor["event_id"],
            "plate_format": plate_format,
            "plate_count": int(plate_count),
            "seeding_density_value": None if float(seeding_density_value) <= 0 else float(seeding_density_value),
            "seeding_density_unit": seeding_density_unit.strip() or None,
            "cell_line_name": cell_line_name.strip() or None,
            "branch_flags": branch_flags,
            "calendar_sync_enabled": True,
            "calendar_id": None,
        },
        schedule_events,
    )
    queue_notice("success", f"Created plate group #{plate_id} with {len(schedule_events)} scheduled events.")
    if warnings:
        queue_notice("warning", "Manual review still needed for: " + " | ".join(warnings[:3]))

    config = get_apple_config()
    access = get_calendar_access_status()
    if config.get("auto_sync_on_create", True):
        if access["can_read"]:
            try:
                result = sync_future_events(config)
            except Exception as exc:  # noqa: BLE001
                queue_notice("warning", f"Plate group was created, but Apple Calendar auto-sync failed: {exc}")
            else:
                queue_notice(
                    "success",
                    "Apple Calendar auto-sync complete. "
                    f"Track events: +{result['created']} / ~{result['updated']} / -{result['deleted']}."
                )
        else:
            queue_notice("info", "Plate group was created. Grant Apple Calendar access on the Calendar page once, then sync will run automatically next time.")
    st.rerun()


def render_plate_detail(protocols: list[dict], plate_row) -> None:
    plate_id = int(plate_row["id"])
    protocol = get_protocol_by_id(plate_row["protocol_id"])
    if protocol is None:
        st.error(f"Protocol not found for plate group #{plate_id}.")
        return

    branch_flags = json.loads(plate_row["branch_flags_json"] or "{}")
    start_datetime = datetime.fromisoformat(plate_row["start_datetime"])

    st.markdown("### Plate Group Detail")
    st.write(f"**Plate group:** {plate_row['plate_name']}")
    st.write(f"**Protocol:** {protocol['protocol_name']}")
    st.write(f"**Start datetime:** {plate_row['start_datetime']}")
    st.write(f"**Anchor event:** {plate_row['start_anchor_event_id']}")
    st.write(f"**Format / count:** {plate_row['plate_format']} / {plate_row['plate_count']}")
    st.write(f"**Cell line:** {plate_row['cell_line_name'] or 'Not set'}")
    density_text = ""
    if plate_row["seeding_density_value"]:
        density_text = f"{plate_row['seeding_density_value']:g} {plate_row['seeding_density_unit'] or ''}".strip()
    st.write(f"**Seeding density:** {density_text or 'Not set'}")
    st.write(f"**Status:** {plate_row['status']}")
    st.write(f"**Calendar sync enabled:** {'Yes' if plate_row['calendar_sync_enabled'] else 'No'}")
    if branch_flags:
        st.write(f"**Enabled branches:** {', '.join(sorted(branch_flags))}")

    _, warnings = expand_schedule(
        protocol=protocol,
        start_datetime=start_datetime,
        anchor_event_id=plate_row["start_anchor_event_id"],
        branch_flags=branch_flags,
    )
    if warnings:
        with st.expander("Protocol events requiring manual review"):
            for warning in warnings:
                st.write(f"- {warning}")

    schedule_events = list_schedule_events_for_plate(plate_id)
    schedule_df = pd.DataFrame(
        [
            {
                "ID": row["id"],
                "When": row["scheduled_start"],
                "Action": row["action_kind"],
                "Stage": row["relative_day_label"],
                "Recipe": "Yes" if row["recipe_selectable"] else "No",
                "Status": row["status"],
                "Title": row["display_title"],
            }
            for row in schedule_events
        ]
    )
    st.markdown("### Schedule")
    st.dataframe(schedule_df, width="stretch", hide_index=True)

    pending_events = [row for row in schedule_events if row["status"] == "pending"]
    if pending_events:
        pending_labels = [
            f"#{row['id']} | {row['scheduled_start']} | {row['display_title']} | {row['action_kind']}" for row in pending_events
        ]
        selected_pending_label = st.selectbox("Manual override target event", pending_labels)
        selected_pending = pending_events[pending_labels.index(selected_pending_label)]

        c1, c2 = st.columns(2)
        with c1:
            if st.button("Skip selected event", key=f"skip_event_{plate_id}"):
                update_schedule_event(int(selected_pending["id"]), status="skipped")
                sync_after_local_changes("Skipped one scheduled event.")
                st.rerun()
        with c2:
            if st.button("Mark selected event done", key=f"done_event_{plate_id}"):
                update_schedule_event(int(selected_pending["id"]), status="done")
                sync_after_local_changes("Marked one scheduled event as done.")
                st.rerun()

        with st.form(f"move_event_form_{plate_id}"):
            current_dt = datetime.fromisoformat(selected_pending["scheduled_start"])
            move_date = st.date_input("Move selected event to date", value=current_dt.date())
            move_time = st.time_input("Move selected event to time", value=current_dt.time().replace(second=0, microsecond=0))
            move_submitted = st.form_submit_button("Move selected event")
        if move_submitted:
            moved_dt = combine_date_time(move_date, move_time)
            update_schedule_event(
                int(selected_pending["id"]),
                scheduled_start=moved_dt.isoformat(timespec="seconds"),
                display_note=((selected_pending["display_note"] or "") + " Manually rescheduled.").strip(),
            )
            sync_after_local_changes("Rescheduled one scheduled event.")
            st.rerun()

    with st.expander("Advanced sync override"):
        with st.form(f"sync_settings_{plate_id}"):
            sync_enabled = st.checkbox("Include this plate group in Apple Calendar sync", value=bool(plate_row["calendar_sync_enabled"]))
            sync_save = st.form_submit_button("Save sync override")
        if sync_save:
            update_plate(plate_id, calendar_sync_enabled=sync_enabled)
            sync_after_local_changes("Saved one plate sync override.")
            st.rerun()

    st.markdown("### Plate Group Lifecycle")

    c3, c4 = st.columns(2)
    with c3:
        if st.button("Close as completed", key=f"close_completed_{plate_id}"):
            close_plate(plate_id, "completed")
            sync_after_local_changes("Closed one plate as completed.")
            st.rerun()
    with c4:
        if st.button("Close as discarded", key=f"close_discarded_{plate_id}"):
            close_plate(plate_id, "discarded")
            sync_after_local_changes("Closed one plate as discarded.")
            st.rerun()

    st.markdown("### Clear Plate Group")
    if st.button("Delete this plate group completely", key=f"purge_plate_{plate_id}"):
        result = purge_plate_group(plate_id, get_apple_config())
        queue_purge_notice(
            result,
            success_message=(
                f"Deleted {result['plates_deleted']} plate group from the app and removed "
                f"{result['events_removed']} Apple Calendar events."
            ),
        )
        st.rerun()


def render_plates_page(protocols: list[dict]) -> None:
    render_queued_notice()
    render_create_plate(protocols)

    st.markdown("### Existing Plate Groups")
    all_plates = list_plates()
    if not all_plates:
        st.info("No plate groups created yet.")
        return

    archived_plate_ids = [int(row["id"]) for row in all_plates if row["status"] in {"completed", "discarded"}]
    if archived_plate_ids:
        if st.button(f"Clear archived plate groups from the app ({len(archived_plate_ids)})", key="purge_archived_plate_groups"):
            result = purge_plate_groups(archived_plate_ids, get_apple_config())
            queue_purge_notice(
                result,
                success_message=(
                    f"Deleted {result['plates_deleted']} archived plate groups from the app and removed "
                    f"{result['events_removed']} Apple Calendar events."
                ),
            )
            st.rerun()

    st.dataframe(build_plate_df(all_plates), width="stretch", hide_index=True)
    plate_labels = [plate_label(row) for row in all_plates]
    selected_plate_label = st.selectbox("Open plate group", plate_labels)
    selected_plate = all_plates[plate_labels.index(selected_plate_label)]
    render_plate_detail(protocols, selected_plate)


def render_schedule_recipe_mode(protocols: list[dict]) -> None:
    stock_defaults = get_stock_map()
    pending_recipe_events = list_pending_recipe_events(limit=300)
    if not pending_recipe_events:
        st.info("No pending recipe-capable schedule events are available yet.")
        return

    labels = [
        f"{row['scheduled_start']} | {row['plate_name']} | {row['display_title']} | {row['relative_day_label']}"
        for row in pending_recipe_events
    ]
    selected_label = st.selectbox("Select a plate schedule event", labels)
    selected_row = pending_recipe_events[labels.index(selected_label)]
    protocol = get_protocol_by_id(selected_row["protocol_id"])
    if protocol is None:
        st.error("Protocol not found for the selected schedule event.")
        return
    event = get_event_by_id(protocol, selected_row["protocol_event_id"])
    if event is None:
        st.error("Protocol event not found for the selected schedule event.")
        return

    st.caption(
        "This scheduled recipe defaults to full-plate medium volume based on the stored plate format. "
        "You can still override the prep batch volume below if needed."
    )
    render_recipe_calculator(
        protocol,
        event,
        key_prefix=f"schedule_recipe_{selected_row['id']}",
        default_plate_format=selected_row["plate_format"],
        default_plate_count=int(selected_row["plate_count"]),
        default_prep_volume_ml=full_plate_media_ml(selected_row["plate_format"], int(selected_row["plate_count"])),
        lock_plate_defaults=True,
        stock_defaults=stock_defaults,
    )


def render_direct_recipe_mode(protocols: list[dict]) -> None:
    stock_defaults = get_stock_map()
    query = st.text_input("Quick search/jump (protocol, day/stage/event, reagent)", key="direct_recipe_query").strip().lower()
    filtered_protocols = [protocol for protocol in protocols if not query or query in protocol_search_blob(protocol)]
    if not filtered_protocols:
        st.warning("No protocol matches the current search query.")
        return

    protocol_labels = [protocol_label(protocol) for protocol in filtered_protocols]
    selected_protocol_label = st.selectbox("Select protocol", protocol_labels, key="direct_recipe_protocol")
    protocol = filtered_protocols[protocol_labels.index(selected_protocol_label)]

    selectable_events = [event for event in protocol.get("events", []) if event.get("selectable", False)]
    if query:
        selectable_events = [event for event in selectable_events if query in event_search_blob(event)]
    if not selectable_events:
        st.warning("No executable preparation events match the current query.")
        return

    event_labels = [event_display(event) for event in selectable_events]
    selected_event_label = st.selectbox("Select event", event_labels, key="direct_recipe_event")
    event = selectable_events[event_labels.index(selected_event_label)]
    render_recipe_calculator(
        protocol,
        event,
        key_prefix=f"direct_recipe_{protocol['protocol_id']}_{event['event_id']}",
        default_plate_format="24-well",
        default_plate_count=1,
        default_prep_volume_ml=12.0,
        lock_plate_defaults=False,
        stock_defaults=stock_defaults,
        default_volume_mode="Use prep batch volume",
    )


def render_recipe_page(protocols: list[dict]) -> None:
    st.subheader("Recipe")
    mode = st.radio(
        "Recipe mode",
        ["From scheduled plate event", "Direct protocol lookup"],
        horizontal=True,
    )
    if mode == "From scheduled plate event":
        render_schedule_recipe_mode(protocols)
    else:
        render_direct_recipe_mode(protocols)


def render_protocols_page(protocols: list[dict]) -> None:
    st.subheader("Protocols")
    st.caption(f"Source-constrained protocol data file: {DATA_PATH}")
    protocol_labels = [protocol_label(protocol) for protocol in protocols]
    selected_label = st.selectbox("Browse protocol", protocol_labels)
    protocol = protocols[protocol_labels.index(selected_label)]

    st.write(f"**Journal:** {protocol.get('journal', '')}")
    st.write(f"**Year:** {protocol.get('year', '')}")
    st.write(f"**DOI:** {protocol.get('doi', '')}")
    if protocol.get("link"):
        st.write(f"**Link:** {protocol['link']}")

    branch_options = get_branch_options(protocol)
    if branch_options:
        st.markdown("### Branch Options")
        for option in branch_options:
            st.write(f"- {option['label']}: {option['description']}")

    validation_errors = validate_protocol_schedule(protocol)
    if validation_errors:
        st.warning("Schedule metadata still has validation issues.")
        for error in validation_errors:
            st.write(f"- {error}")
    else:
        st.success("Schedule metadata validation passed for this protocol.")

    event_df = pd.DataFrame(
        [
            {
                "Timepoint": event["timepoint"],
                "Event": event["event_label"],
                "Recipe selectable": "Yes" if event.get("selectable") else "No",
                "Base medium": event.get("base_medium", ""),
                "Factors": event.get("raw_added_factors", ""),
                "Note": event.get("note", ""),
            }
            for event in protocol.get("events", [])
        ]
    )
    st.markdown("### Events")
    st.dataframe(event_df, width="stretch", hide_index=True)


def render_calendar_page() -> None:
    st.subheader("Calendar")
    st.caption("Apple Calendar setup is reduced to permission plus one sync button.")
    with st.expander("How it works"):
        st.write("1. Run the app on macOS.")
        st.write("2. Click the permission button below to grant Calendar access to the app or terminal that launched Streamlit.")
        st.write("3. New plate groups are included in sync automatically.")
        st.write("4. The app creates or reuses the `iPSC Plates` calendar by default.")
        st.write("5. Click one button to sync the full track into macOS Calendar.")
        st.write("If permission stays denied, open System Settings > Privacy & Security > Calendars and re-enable access.")

    config = get_apple_config()
    preflight = get_apple_preflight(config)
    access = get_calendar_access_status()

    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("Permission", "Ready" if access["granted"] else "Needs access")
    with c2:
        st.metric("Auto include active plates", "On" if config.get("auto_include_active_plates", True) else "Manual")
    with c3:
        st.metric("Auto sync after create", "On" if config.get("auto_sync_on_create", True) else "Off")

    if access["granted"]:
        st.success(access["detail"])
    else:
        st.warning(access["detail"])

    c4, c5, c6 = st.columns(3)
    with c4:
        if st.button("Request / refresh Calendar access"):
            try:
                access = request_calendar_access()
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not request Calendar access: {exc}")
            else:
                if access["granted"]:
                    st.success("Calendar full access is available.")
                else:
                    st.warning(access["detail"])
    with c5:
        if st.button("Create / reuse iPSC Plates calendar"):
            try:
                calendar = ensure_calendar(config)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not prepare the Apple Calendar target: {exc}")
            else:
                st.success(f"Using calendar: {calendar.get('title')}")
    with c6:
        if st.button("One-click sync full tracks to Apple Calendar", type="primary"):
            try:
                result = sync_future_events(config)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Sync failed: {exc}")
            else:
                st.success(
                    "Sync complete. "
                    f"Track events: +{result['created']} / ~{result['updated']} / -{result['deleted']}. "
                    f"Daily summaries: +{result['summary_created']} / ~{result['summary_updated']} / -{result['summary_deleted']}."
                )
                st.write(f"Target calendar: **{result['calendar_title']}**")
                if result["errors"]:
                    st.warning("Some events failed to sync.")
                    for error in result["errors"]:
                        st.write(f"- {error}")

    with st.form("apple_calendar_quick_settings_form"):
        calendar_name = st.text_input("Calendar name", value=config.get("calendar_name", "iPSC Plates"))
        auto_include_active_plates = st.checkbox(
            "Automatically include all active plate groups",
            value=bool(config.get("auto_include_active_plates", True)),
        )
        auto_sync_on_create = st.checkbox(
            "Automatically sync right after creating a plate group",
            value=bool(config.get("auto_sync_on_create", True)),
        )
        sync_daily_summary = st.checkbox(
            "Sync daily summary events (includes no-action plate groups)",
            value=bool(config.get("sync_daily_summary", True)),
        )
        summary_horizon_days = st.number_input(
            "Daily summary horizon (days)",
            min_value=1,
            max_value=60,
            value=int(config.get("summary_horizon_days", 14) or 14),
            step=1,
        )
        config_saved = st.form_submit_button("Save quick settings")

    if config_saved:
        updated_config = {
            "target_mode": config.get("target_mode", "managed"),
            "calendar_name": calendar_name.strip() or "iPSC Plates",
            "selected_calendar_id": config.get("selected_calendar_id", ""),
            "selected_source_id": config.get("selected_source_id", ""),
            "auto_include_active_plates": bool(auto_include_active_plates),
            "auto_sync_on_create": bool(auto_sync_on_create),
            "sync_daily_summary": bool(sync_daily_summary),
            "summary_horizon_days": int(summary_horizon_days),
        }
        save_apple_config(updated_config)
        config = updated_config
        st.success("Apple Calendar quick settings saved.")

    with st.expander("Diagnostics"):
        st.dataframe(
            pd.DataFrame([{"Check": row["check"], "Status": row["status"], "Detail": row["detail"]} for row in preflight]),
            width="stretch",
            hide_index=True,
        )

    preview = get_sync_preview(config)
    c3, c4, c5, c6 = st.columns(4)
    c3.metric("Plate groups included", preview["sync_enabled_plate_groups"])
    c4.metric("Future track events", len(preview["track_previews"]))
    c5.metric("Action events", preview["action_preview_count"])
    c6.metric("Informational events", preview["info_preview_count"])

    st.markdown("### Track Preview")
    if preview["track_previews"]:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Schedule event ID": row["schedule_event_id"],
                        "When": row["when"],
                        "Plate group": row["plate_group"],
                        "Protocol": row["protocol_id"],
                        "Needs action": "Yes" if row["action_required"] else "No",
                        "Action": row["action_kind"],
                        "Stage": row["stage"],
                        "Title": row["display_title"],
                        "Calendar title": row["subject"],
                    }
                    for row in preview["track_previews"]
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No future track events are currently available to sync.")

    if config.get("sync_daily_summary", True):
        if preview["summary_previews"]:
            st.write("Daily summary events that would sync:")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Date": row["summary_date"],
                            "Action groups": row["action_groups"],
                            "No-action groups": row["no_action_groups"],
                            "Calendar title": row["subject"],
                        }
                        for row in preview["summary_previews"]
                    ]
                ),
                width="stretch",
                hide_index=True,
            )
        else:
            st.info("No daily summary events would be generated with the current settings.")

    if access["can_read"]:
        sources = list_sources()
        calendars = list_calendars()
        mode_options = {
            "Dedicated app calendar": "managed",
            "Existing macOS calendar": "existing",
        }
        reverse_mode_options = {value: key for key, value in mode_options.items()}
        mode_labels = list(mode_options.keys())
        selected_mode_label = reverse_mode_options.get(config.get("target_mode", "managed"), "Dedicated app calendar")
        existing_calendar_labels = ["Select a writable calendar"] + [row["label"] for row in calendars]
        existing_calendar_values = [""] + [row["id"] for row in calendars]
        source_labels = ["Auto-select best writable account"] + [row["label"] for row in sources]
        source_values = [""] + [row["id"] for row in sources]

        with st.expander("Advanced target calendar settings"):
            with st.form("apple_calendar_advanced_settings_form"):
                target_mode_label = st.selectbox(
                    "Target calendar mode",
                    options=mode_labels,
                    index=option_index_by_value(mode_labels, selected_mode_label),
                )
                target_mode = mode_options[target_mode_label]

                if target_mode == "managed":
                    advanced_calendar_name = st.text_input("Dedicated calendar name", value=config.get("calendar_name", "iPSC Plates"))
                    selected_source_id = source_values[
                        st.selectbox(
                            "Source account for dedicated calendar",
                            options=list(range(len(source_labels))),
                            index=option_index_by_value(source_values, config.get("selected_source_id", "")),
                            format_func=lambda idx: source_labels[idx],
                        )
                    ]
                    selected_calendar_id = ""
                else:
                    advanced_calendar_name = config.get("calendar_name", "iPSC Plates")
                    selected_source_id = ""
                    selected_calendar_id = existing_calendar_values[
                        st.selectbox(
                            "Writable macOS calendar",
                            options=list(range(len(existing_calendar_labels))),
                            index=option_index_by_value(existing_calendar_values, config.get("selected_calendar_id", "")),
                            format_func=lambda idx: existing_calendar_labels[idx],
                        )
                    ]

                advanced_saved = st.form_submit_button("Save advanced target settings")

            if advanced_saved:
                updated_config = {
                    "target_mode": target_mode,
                    "calendar_name": advanced_calendar_name.strip() or "iPSC Plates",
                    "selected_calendar_id": selected_calendar_id,
                    "selected_source_id": selected_source_id,
                    "auto_include_active_plates": bool(config.get("auto_include_active_plates", True)),
                    "auto_sync_on_create": bool(config.get("auto_sync_on_create", True)),
                    "sync_daily_summary": bool(config.get("sync_daily_summary", True)),
                    "summary_horizon_days": int(config.get("summary_horizon_days", 14) or 14),
                }
                save_apple_config(updated_config)
                st.success("Advanced target settings saved.")

            if sources:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"Source": row["title"], "Type": row["source_type_label"], "ID": row["id"]}
                            for row in sources
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
            if calendars:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Calendar": row["title"],
                                "Source": row["source_title"],
                                "Source type": row["source_type_label"],
                                "ID": row["id"],
                            }
                            for row in calendars
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )

    links = [row for row in list_calendar_links() if row["provider"] == "apple_eventkit"]
    st.markdown("### Sync State")
    if links:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Schedule event ID": row["plate_schedule_event_id"],
                        "Remote calendar ID": row["remote_calendar_id"],
                        "Remote event ID": row["remote_event_id"],
                        "Status": row["sync_status"],
                        "Last error": row["last_error"] or "",
                    }
                    for row in links
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No Apple Calendar sync links have been created yet.")

    summary_links = list_daily_summary_links()
    st.markdown("### Daily Summary Sync State")
    if summary_links:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Summary date": row["summary_date"],
                        "Remote calendar ID": row["remote_calendar_id"],
                        "Remote event ID": row["remote_event_id"],
                        "Status": row["sync_status"],
                        "Last error": row["last_error"] or "",
                    }
                    for row in summary_links
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No daily summary calendar links have been created yet.")


def render_calendar_tracks_page() -> None:
    st.subheader("Calendar Tracks")
    st.caption("Hide old plate groups from Apple Calendar or delete the plate groups completely from the app.")
    render_queued_notice()

    config = get_apple_config()
    access = get_calendar_access_status()
    overview_rows = list_plate_calendar_overview()
    completed_plate_ids = [int(row["id"]) for row in overview_rows if row["status"] == "completed"]
    archived_plate_ids = [int(row["id"]) for row in overview_rows if row["status"] in {"completed", "discarded"}]

    st.markdown("### Hide From Apple Calendar")
    c_top1, c_top2 = st.columns(2)
    with c_top1:
        if st.button(f"Remove all completed plates from Apple Calendar ({len(completed_plate_ids)})", disabled=not completed_plate_ids):
            try:
                result = clear_plates_from_calendar(completed_plate_ids, config)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not remove completed plates from Apple Calendar: {exc}")
            else:
                if result["errors"]:
                    queue_notice("warning", "Completed plates were excluded, but some calendar deletions failed: " + " | ".join(result["errors"][:3]))
                else:
                    queue_notice(
                        "success",
                        f"Removed {result['events_removed']} calendar events across {result['plates_cleared']} completed plate groups."
                    )
                st.rerun()
    with c_top2:
        if st.button(f"Remove all completed + discarded plates ({len(archived_plate_ids)})", disabled=not archived_plate_ids):
            try:
                result = clear_plates_from_calendar(archived_plate_ids, config)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not remove archived plates from Apple Calendar: {exc}")
            else:
                if result["errors"]:
                    queue_notice("warning", "Archived plates were excluded, but some calendar deletions failed: " + " | ".join(result["errors"][:3]))
                else:
                    queue_notice(
                        "success",
                        f"Removed {result['events_removed']} calendar events across {result['plates_cleared']} archived plate groups."
                    )
                st.rerun()

    st.markdown("### Delete From App")
    c_top3, c_top4 = st.columns(2)
    with c_top3:
        if st.button(f"Delete all completed plate groups from the app ({len(completed_plate_ids)})", disabled=not completed_plate_ids):
            result = purge_plate_groups(completed_plate_ids, config)
            queue_purge_notice(
                result,
                success_message=(
                    f"Deleted {result['plates_deleted']} completed plate groups from the app and removed "
                    f"{result['events_removed']} Apple Calendar events."
                ),
            )
            st.rerun()
    with c_top4:
        if st.button(
            f"Delete all completed + discarded plate groups from the app ({len(archived_plate_ids)})",
            disabled=not archived_plate_ids,
        ):
            result = purge_plate_groups(archived_plate_ids, config)
            queue_purge_notice(
                result,
                success_message=(
                    f"Deleted {result['plates_deleted']} archived plate groups from the app and removed "
                    f"{result['events_removed']} Apple Calendar events."
                ),
            )
            st.rerun()

    st.dataframe(
        build_plate_calendar_overview_df(overview_rows, bool(config.get("auto_include_active_plates", True))),
        width="stretch",
        hide_index=True,
    )

    if not overview_rows:
        st.info("No plate groups have been created yet.")
        return

    labels = [
        f"#{row['id']} | {row['plate_name']} | {row['protocol_id']} | {row['status']}"
        for row in overview_rows
    ]
    selected_label = st.selectbox("Manage plate group", labels)
    selected_row = overview_rows[labels.index(selected_label)]
    plate_id = int(selected_row["id"])

    st.write(f"**Plate group:** {selected_row['plate_name']}")
    st.write(f"**Status:** {selected_row['status']}")
    st.write(f"**Pending schedule events:** {int(selected_row['pending_schedule_events'] or 0)}")
    st.write(f"**Synced calendar events:** {int(selected_row['synced_calendar_events'] or 0)}")
    st.write(f"**Calendar excluded:** {'Yes' if selected_row['calendar_sync_excluded'] else 'No'}")

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("Remove this plate from Apple Calendar", key=f"remove_calendar_plate_{plate_id}"):
            try:
                result = clear_plate_from_calendar(plate_id, config)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not remove this plate from Apple Calendar: {exc}")
            else:
                if result["errors"]:
                    queue_notice("warning", "Plate was excluded, but some calendar deletions failed: " + " | ".join(result["errors"][:3]))
                else:
                    queue_notice(
                        "success",
                        f"Removed {result['removed']} calendar events for {result['plate_name']}. "
                        "The plate record remains in the app and is now excluded from future auto-sync."
                    )
                st.rerun()
    with c2:
        if st.button("Delete this plate group completely", key=f"purge_calendar_plate_{plate_id}"):
            result = purge_plate_group(plate_id, config)
            queue_purge_notice(
                result,
                success_message=(
                    f"Deleted {result['plates_deleted']} plate group from the app and removed "
                    f"{result['events_removed']} Apple Calendar events."
                ),
            )
            st.rerun()
    with c3:
        if st.button("Re-include and sync this plate", key=f"resync_calendar_plate_{plate_id}"):
            update_plate(plate_id, calendar_sync_enabled=True, calendar_sync_excluded=False)
            if access["can_read"]:
                try:
                    result = sync_future_events(config)
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Plate was re-included, but sync failed: {exc}")
                else:
                    queue_notice(
                        "success",
                        f"Re-included {selected_row['plate_name']} and synced "
                        f"+{result['created']} / ~{result['updated']} / -{result['deleted']} track events."
                    )
                    st.rerun()
            else:
                queue_notice("info", "Plate was re-included. Grant Calendar access, then run sync from the Calendar page.")
                st.rerun()


def render_stocks_page(protocols: list[dict]) -> None:
    st.subheader("Stocks")
    st.caption("Save common cytokine stock concentrations once. Recipe calculations will auto-fill them everywhere.")
    render_queued_notice()

    stock_rows = list_stock_items()
    stock_defaults = get_stock_map()
    st.dataframe(build_stock_df(stock_rows), width="stretch", hide_index=True)

    today_start = datetime.combine(date.today(), time.min)
    tomorrow_start = today_start + timedelta(days=1)
    today_events = list_pending_action_events(today_start.isoformat(timespec="seconds"), tomorrow_start.isoformat(timespec="seconds"))
    today_missing_rows = []
    for row in [item for item in today_events if item["recipe_selectable"]]:
        protocol = get_protocol_by_id(row["protocol_id"])
        event = get_event_by_id(protocol, row["protocol_event_id"]) if protocol else None
        if event is None:
            continue
        missing = event_missing_stocks(event, stock_defaults)
        if missing:
            today_missing_rows.append(
                {
                    "Today task": f"{row['plate_name']} | {row['relative_day_label']} | {row['display_title']}",
                    "Missing stock defaults": ", ".join(missing),
                }
            )
    if today_missing_rows:
        st.markdown("### Missing For Today")
        st.dataframe(pd.DataFrame(today_missing_rows), width="stretch", hide_index=True)

    suggested_reagents = sorted(
        {
            additive.get("name", "").strip()
            for protocol in protocols
            for event in protocol.get("events", [])
            for additive in event.get("additives", [])
            if additive.get("name", "").strip()
        }
    )

    with st.form("stock_library_form"):
        custom_reagent_name = ""
        if suggested_reagents:
            reagent_name = st.selectbox(
                "Reagent",
                options=suggested_reagents + ["Custom reagent"],
                index=0,
            )
        else:
            reagent_name = "Custom reagent"
        if reagent_name == "Custom reagent":
            custom_reagent_name = st.text_input("Custom reagent name")
        c1, c2 = st.columns(2)
        with c1:
            stock_value = st.text_input("Stock concentration value", placeholder="e.g. 10")
        with c2:
            stock_unit = st.selectbox("Stock unit", SUPPORTED_STOCK_UNITS, index=SUPPORTED_STOCK_UNITS.index("μM"))
        notes = st.text_input("Notes (optional)", placeholder="Tube / freezer location")
        save_stock = st.form_submit_button("Save stock default")

    if save_stock:
        final_reagent_name = (custom_reagent_name if reagent_name == "Custom reagent" else reagent_name or "").strip()
        if not final_reagent_name:
            st.error("Reagent name is required.")
        elif not stock_value.strip():
            st.error("Stock concentration value is required.")
        else:
            upsert_stock_item(final_reagent_name, stock_value.strip(), stock_unit, notes.strip() or None)
            queue_notice("success", f"Saved stock default for {final_reagent_name}.")
            st.rerun()

    if stock_rows:
        existing_labels = [f"{row['reagent_name']} | {row['stock_value']} {row['stock_unit']}" for row in stock_rows]
        selected_label = st.selectbox("Delete stock default", existing_labels)
        selected_row = stock_rows[existing_labels.index(selected_label)]
        if st.button("Delete selected stock default"):
            delete_stock_item(selected_row["reagent_name"])
            queue_notice("warning", f"Deleted stock default for {selected_row['reagent_name']}.")
            st.rerun()


def main() -> None:
    st.set_page_config(page_title="Plate Tracker + Protocol Recipe Calculator", layout="wide")
    init_db()

    st.title("Plate Tracker + Protocol Recipe Calculator")
    st.caption("Local-first plate scheduling and recipe support with optional Apple Calendar sync for full differentiation tracks.")

    protocols = get_protocols()
    if not protocols:
        st.error("No protocol entries found in protocols.json")
        st.stop()

    with st.sidebar:
        page = st.radio("Navigate", ["Dashboard", "Plates", "Recipe", "Stocks", "Protocols", "Calendar", "Calendar Tracks"])

    if page == "Dashboard":
        render_dashboard()
    elif page == "Plates":
        render_plates_page(protocols)
    elif page == "Recipe":
        render_recipe_page(protocols)
    elif page == "Stocks":
        render_stocks_page(protocols)
    elif page == "Protocols":
        render_protocols_page(protocols)
    elif page == "Calendar":
        render_calendar_page()
    else:
        render_calendar_tracks_page()


if __name__ == "__main__":
    main()
