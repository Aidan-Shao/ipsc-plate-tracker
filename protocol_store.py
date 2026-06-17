from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional

import streamlit as st

DATA_PATH = Path(__file__).resolve().parent / "protocols.json"

BRANCH_OPTION_METADATA = {
    "female_hpsc_lines_only": {
        "label": "Female hPSC lines only",
        "description": "Enable events explicitly marked female-line-only in the source.",
    },
    "akt_transduction_branch": {
        "label": "AKT-transduction branch",
        "description": "Enable events explicitly marked AKT-branch-only in the source.",
    },
}


@st.cache_data
def load_protocols(path: Path = DATA_PATH) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def get_protocols(path: Path = DATA_PATH) -> List[dict]:
    return load_protocols(path).get("protocols", [])


def get_protocol_by_id(protocol_id: str, path: Path = DATA_PATH) -> Optional[dict]:
    for protocol in get_protocols(path):
        if protocol.get("protocol_id") == protocol_id:
            return protocol
    return None


def get_event_by_id(protocol: dict, event_id: str) -> Optional[dict]:
    for event in protocol.get("events", []):
        if event.get("event_id") == event_id:
            return event
    return None


def event_display(event: dict) -> str:
    return f"{event['timepoint']} | {event['event_label']}"


def event_search_blob(event: dict) -> str:
    chunks = [
        event.get("timepoint", ""),
        event.get("event_label", ""),
        event.get("base_medium", ""),
        event.get("raw_added_factors", ""),
        event.get("operation", ""),
        event.get("note", ""),
    ]
    for additive in event.get("additives", []):
        chunks.extend(
            [
                additive.get("name", ""),
                str(additive.get("target_value", "")),
                additive.get("target_unit", ""),
            ]
        )
    return " ".join(chunks).lower()


def protocol_search_blob(protocol: dict) -> str:
    chunks = [
        protocol.get("protocol_name", ""),
        protocol.get("paper_title", ""),
        protocol.get("journal", ""),
        protocol.get("doi", ""),
    ]
    for event in protocol.get("events", []):
        chunks.append(event_search_blob(event))
    return " ".join(chunks).lower()


def infer_branch_condition(event: dict) -> Optional[str]:
    text = " ".join(
        [
            event.get("event_label", ""),
            event.get("operation", ""),
            event.get("note", ""),
            event.get("raw_added_factors", ""),
            event.get("timepoint", ""),
        ]
    ).lower()

    if "female hpsc lines only" in text or "female-line-only" in text:
        return "female_hpsc_lines_only"
    if "akt-transduction branch only" in text or "akt branch" in text:
        return "akt_transduction_branch"
    return None


def get_branch_options(protocol: dict) -> List[dict]:
    found: List[dict] = []
    seen = set()
    for event in protocol.get("events", []):
        key = infer_branch_condition(event)
        if key and key not in seen and key in BRANCH_OPTION_METADATA:
            found.append({"key": key, **BRANCH_OPTION_METADATA[key]})
            seen.add(key)
    return found


EXACT_DAY_RE = re.compile(r"^Day\s+(-?\d+)$", re.IGNORECASE)


def parse_explicit_day(timepoint: str) -> Optional[int]:
    match = EXACT_DAY_RE.match(str(timepoint).strip())
    if not match:
        return None
    return int(match.group(1))


def get_anchor_events(protocol: dict) -> List[dict]:
    anchors = []
    for event in protocol.get("events", []):
        if parse_explicit_day(event.get("timepoint", "")) is not None:
            anchors.append(event)
    return anchors


def validate_protocol_schedule(protocol: dict) -> List[str]:
    errors: List[str] = []
    for event in protocol.get("events", []):
        schedule = event.get("schedule")
        if not schedule:
            errors.append(f"{protocol['protocol_id']}::{event['event_id']}: missing schedule metadata.")
            continue

        schedule_type = schedule.get("schedule_type")
        if not schedule_type:
            errors.append(f"{protocol['protocol_id']}::{event['event_id']}: missing schedule_type.")
            continue

        if schedule.get("action_required") not in {True, False}:
            errors.append(f"{protocol['protocol_id']}::{event['event_id']}: action_required must be boolean.")

        if schedule_type == "single_day" and schedule.get("offset_day_start") is None:
            errors.append(f"{protocol['protocol_id']}::{event['event_id']}: single_day requires offset_day_start.")

        if schedule_type == "repeat_from_day":
            if schedule.get("offset_day_start") is None:
                errors.append(f"{protocol['protocol_id']}::{event['event_id']}: repeat_from_day requires offset_day_start.")
            if schedule.get("repeat_every_days") is None:
                errors.append(f"{protocol['protocol_id']}::{event['event_id']}: repeat_from_day requires repeat_every_days.")

        if schedule_type == "repeat_within_window":
            if schedule.get("offset_day_start") is None or schedule.get("offset_day_end") is None:
                errors.append(
                    f"{protocol['protocol_id']}::{event['event_id']}: repeat_within_window requires offset_day_start and offset_day_end."
                )
            if schedule.get("repeat_every_days") is None:
                errors.append(
                    f"{protocol['protocol_id']}::{event['event_id']}: repeat_within_window requires repeat_every_days."
                )

        if schedule_type == "manual_review" and not schedule.get("manual_review_reason"):
            errors.append(f"{protocol['protocol_id']}::{event['event_id']}: manual_review requires manual_review_reason.")
    return errors
