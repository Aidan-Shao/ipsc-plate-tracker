from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Iterable, Optional

from protocol_store import get_event_by_id, infer_branch_condition, parse_explicit_day

SCHEDULE_HORIZON_DAYS = 120
DAY_RANGE_RE = re.compile(r"^Day\s+(-?\d+)\s*[-to~]+\s*(\d+)", re.IGNORECASE)
DAY_ONWARD_RE = re.compile(r"^Day\s+(-?\d+)\s+onward$", re.IGNORECASE)


def infer_action_kind(event: dict) -> str:
    text = " ".join(
        [
            event.get("event_label", ""),
            event.get("operation", ""),
            event.get("note", ""),
            event.get("raw_added_factors", ""),
        ]
    ).lower()

    if "half-medium change" in text or "half medium change" in text:
        return "half_change"
    if "top-up" in text or "top up" in text:
        return "top_up"
    if "harvest" in text or "collect" in text:
        return "harvest"
    if "transfer" in text:
        return "transfer"
    if "refresh" in text:
        return "refresh"
    if "switch" in text:
        return "switch"
    if "seed" in text or "plate" in text:
        return "plate_setup"
    if "supplement" in text:
        return "supplement"
    return "protocol_step"


def infer_schedule_from_source(event: dict) -> tuple[Optional[dict], Optional[str]]:
    if event.get("schedule"):
        schedule = event["schedule"]
        if schedule.get("schedule_type") == "manual_review":
            reason = schedule.get("manual_review_reason") or "Schedule requires manual review."
            return None, f"{event.get('event_label', event.get('event_id', 'event'))}: {reason}"
        return schedule, None

    timepoint = str(event.get("timepoint", "")).strip()
    label_text = " ".join(
        [
            timepoint,
            event.get("event_label", ""),
            event.get("operation", ""),
            event.get("note", ""),
            event.get("raw_added_factors", ""),
        ]
    ).lower()

    branch_condition = infer_branch_condition(event)
    exact_day = parse_explicit_day(timepoint)
    range_match = DAY_RANGE_RE.match(timepoint)
    onward_match = DAY_ONWARD_RE.match(timepoint)
    action_kind = infer_action_kind(event)
    is_recipe_event = bool(event.get("selectable", False))
    action_required = is_recipe_event or action_kind in {"harvest", "transfer"}

    if exact_day is not None:
        if "every 3 days" in label_text:
            return (
                {
                    "schedule_type": "repeat_from_day",
                    "offset_day_start": exact_day,
                    "offset_day_end": None,
                    "repeat_every_days": 3,
                    "repeat_until_day": None,
                    "action_required": action_required,
                    "action_kind": action_kind,
                    "calendar_default": action_required,
                    "branch_condition": branch_condition,
                },
                None,
            )
        return (
            {
                "schedule_type": "single_day",
                "offset_day_start": exact_day,
                "offset_day_end": exact_day,
                "repeat_every_days": None,
                "repeat_until_day": exact_day,
                "action_required": action_required,
                "action_kind": action_kind,
                "calendar_default": action_required,
                "branch_condition": branch_condition,
            },
            None,
        )

    if range_match:
        start_day = int(range_match.group(1))
        end_day = int(range_match.group(2))
        if "every-other-day" in label_text or "every other day" in label_text:
            return (
                {
                    "schedule_type": "repeat_within_window",
                    "offset_day_start": start_day,
                    "offset_day_end": end_day,
                    "repeat_every_days": 2,
                    "repeat_until_day": end_day,
                    "action_required": action_required,
                    "action_kind": action_kind,
                    "calendar_default": action_required,
                    "branch_condition": branch_condition,
                },
                None,
            )
        if "every 3 days" in label_text:
            return (
                {
                    "schedule_type": "repeat_within_window",
                    "offset_day_start": start_day,
                    "offset_day_end": end_day,
                    "repeat_every_days": 3,
                    "repeat_until_day": end_day,
                    "action_required": action_required,
                    "action_kind": action_kind,
                    "calendar_default": action_required,
                    "branch_condition": branch_condition,
                },
                None,
            )
        if not is_recipe_event and action_kind not in {"harvest", "transfer"}:
            return (
                {
                    "schedule_type": "informational_only",
                    "offset_day_start": start_day,
                    "offset_day_end": end_day,
                    "repeat_every_days": None,
                    "repeat_until_day": end_day,
                    "action_required": False,
                    "action_kind": "informational",
                    "calendar_default": False,
                    "branch_condition": branch_condition,
                },
                None,
            )
        return None, f"Unsupported ranged event for automatic scheduling: {timepoint} | {event.get('event_label', '')}"

    if onward_match:
        start_day = int(onward_match.group(1))
        if "every 3 days" in label_text:
            return (
                {
                    "schedule_type": "repeat_from_day",
                    "offset_day_start": start_day,
                    "offset_day_end": None,
                    "repeat_every_days": 3,
                    "repeat_until_day": None,
                    "action_required": action_required,
                    "action_kind": action_kind,
                    "calendar_default": action_required,
                    "branch_condition": branch_condition,
                },
                None,
            )
        return (
            {
                "schedule_type": "single_day",
                "offset_day_start": start_day,
                "offset_day_end": start_day,
                "repeat_every_days": None,
                "repeat_until_day": start_day,
                "action_required": action_required,
                "action_kind": action_kind,
                "calendar_default": action_required,
                "branch_condition": branch_condition,
            },
            None,
        )

    if "every 3-4 days" in label_text:
        return None, f"Ambiguous repeat interval requires manual review: {timepoint} | {event.get('event_label', '')}"

    return None, f"Unsupported timepoint for automatic scheduling: {timepoint} | {event.get('event_label', '')}"


def expand_schedule(
    protocol: dict,
    start_datetime: datetime,
    anchor_event_id: str,
    branch_flags: dict[str, bool],
    horizon_days: int = SCHEDULE_HORIZON_DAYS,
) -> tuple[list[dict], list[str]]:
    anchor_event = get_event_by_id(protocol, anchor_event_id)
    if anchor_event is None:
        raise ValueError(f"Unknown anchor event: {anchor_event_id}")

    anchor_day = parse_explicit_day(anchor_event.get("timepoint", ""))
    if anchor_day is None:
        raise ValueError("Anchor event must have an explicit single-day timepoint.")

    generated: list[dict] = []
    warnings: list[str] = []
    horizon_end = start_datetime + timedelta(days=horizon_days)

    for event in protocol.get("events", []):
        schedule, warning = infer_schedule_from_source(event)
        if warning:
            warnings.append(warning)
            continue
        if not schedule:
            continue

        branch_condition = schedule.get("branch_condition")
        if branch_condition and not branch_flags.get(branch_condition, False):
            continue

        occurrences = _expand_schedule_occurrences(
            schedule=schedule,
            anchor_day=anchor_day,
            start_datetime=start_datetime,
            horizon_end=horizon_end,
        )
        for when in occurrences:
            if when < start_datetime:
                continue
            generated.append(
                {
                    "protocol_event_id": event["event_id"],
                    "scheduled_start": when.isoformat(timespec="seconds"),
                    "scheduled_end": None,
                    "relative_day_label": event["timepoint"],
                    "action_required": bool(schedule.get("action_required", False)),
                    "action_kind": schedule.get("action_kind", infer_action_kind(event)),
                    "recipe_selectable": bool(event.get("selectable", False) and schedule.get("action_required", False)),
                    "display_title": event["event_label"],
                    "display_note": _build_display_note(event, schedule),
                }
            )

    generated.sort(key=lambda item: (item["scheduled_start"], item["protocol_event_id"]))
    return generated, warnings


def _build_display_note(event: dict, schedule: dict) -> Optional[str]:
    parts = []
    if event.get("operation"):
        parts.append(event["operation"])
    if event.get("note"):
        parts.append(event["note"])
    if schedule.get("branch_condition"):
        parts.append(f"Branch: {schedule['branch_condition']}")
    return " ".join(parts).strip() or None


def _expand_schedule_occurrences(
    schedule: dict,
    anchor_day: int,
    start_datetime: datetime,
    horizon_end: datetime,
) -> Iterable[datetime]:
    schedule_type = schedule.get("schedule_type")
    start_day = schedule.get("offset_day_start")
    end_day = schedule.get("offset_day_end")
    every_days = schedule.get("repeat_every_days")

    if schedule_type == "single_day":
        yield start_datetime + timedelta(days=int(start_day) - anchor_day)
        return

    if schedule_type == "repeat_within_window":
        current_day = int(start_day)
        last_day = int(end_day)
        step = int(every_days)
        while current_day <= last_day:
            yield start_datetime + timedelta(days=current_day - anchor_day)
            current_day += step
        return

    if schedule_type == "repeat_from_day":
        current_day = int(start_day)
        step = int(every_days)
        while True:
            when = start_datetime + timedelta(days=current_day - anchor_day)
            if when > horizon_end:
                break
            yield when
            current_day += step
        return

    if schedule_type == "informational_only":
        when = start_datetime + timedelta(days=int(start_day) - anchor_day)
        if when <= horizon_end:
            yield when
