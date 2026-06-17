# Implementation Blueprint

## Purpose

This document converts the MVP product spec into an implementation-oriented plan for the current Streamlit codebase.

It answers:

- what should be built first
- what should be refactored out of the current app
- how protocol schedule data should be represented
- how the database and sync layers should fit together

## Current Code Reuse

The current app already contains reusable logic in `app.py`:

- protocol loading
- unit normalization
- unit-family safety checks
- recipe calculation
- event search helpers

These should be reused, not rewritten.

### Reuse Candidates

Keep and extract:

- `load_protocols`
- `normalize_unit`
- `convert_to_base`
- `calculate_recipe`
- `event_search_blob`
- `protocol_search_blob`

### UI That Should Be Reworked

The current UI is single-flow and assumes:

- user picks one protocol
- user picks one event
- user manually enters stock values

That is still useful for the recipe view, but no longer sufficient as the top-level app structure.

## Recommended Module Split

### `app.py`

Top-level Streamlit entrypoint only.

Responsibilities:

- page routing
- high-level session state
- shared navigation

### `protocol_store.py`

Responsibilities:

- load protocol templates
- validate protocol schema shape
- expose protocol lookup helpers

### `recipe.py`

Responsibilities:

- unit normalization
- unit conversion
- recipe calculation
- bench instruction formatting

### `schedule_engine.py`

Responsibilities:

- expand protocol templates into plate schedule events
- apply branch filters
- derive daily action state
- determine whether an event is recipe-selectable

### `db.py`

Responsibilities:

- SQLite connection setup
- schema migration
- CRUD helpers

### `plates.py`

Responsibilities:

- create plate instance
- update plate metadata
- change plate status
- regenerate future schedule events

### `calendar_sync.py`

Responsibilities:

- token handling
- target calendar discovery or creation
- create/update/delete Outlook events
- track sync status and errors

### `views/`

Suggested view files:

- `views/dashboard.py`
- `views/plates.py`
- `views/recipe.py`
- `views/calendar.py`
- `views/protocols.py`

## Database Design

SQLite is sufficient for MVP.

### Schema SQL Draft

```sql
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

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
```

## Plate Lifecycle Rules

### Create

When a plate is created:

1. persist the plate
2. resolve the selected protocol anchor event
3. generate future schedule events
4. optionally sync action-required events

### Update

If the user edits only display metadata such as:

- plate name
- cell line name

Then:

- update local rows
- update synced Outlook event titles and descriptions

If the user edits schedule-affecting metadata such as:

- start datetime
- anchor
- branch flags
- protocol

Then:

1. keep historical completed events
2. delete or replace future pending schedule events
3. reconcile Outlook future events

### Status Changes

- `paused`: keep history, suppress future sync and dashboard alerts
- `completed`: keep history, delete future pending events
- `discarded`: keep history, delete future pending events

## Protocol Scheduling Schema

The current protocol data is event-centric but not fully schedulable.

### Suggested Extension Shape

Each event in `protocols.json` should support:

```json
{
  "event_id": "day9_half_change",
  "timepoint": "Day 9",
  "event_label": "Half-medium change with GM-CSF",
  "selectable": true,
  "base_medium": "Stemline II",
  "raw_added_factors": "SCF 50 ng/mL; FLT3L 50 ng/mL; GM-CSF 25 ng/mL",
  "additives": [],
  "operation": "Half-medium change with listed factors.",
  "schedule": {
    "schedule_type": "single_day",
    "offset_day_start": 9,
    "offset_day_end": 9,
    "repeat_every_days": null,
    "repeat_until_day": null,
    "action_required": true,
    "action_kind": "half_change",
    "calendar_default": true,
    "branch_condition": null
  }
}
```

### Supported `schedule_type`

Recommended MVP values:

- `single_day`
- `window`
- `repeat_from_day`
- `repeat_within_window`
- `informational_only`

### Semantics

#### `single_day`

Used for exact events such as:

- Day 0 switch
- Day 4 transfer
- Day 12 maturation start

#### `window`

Used only when the source truly defines a bounded window.

For example:

- Day 2-4 branch-specific supplement

This should not silently expand to daily events unless the data explicitly says daily application is required. If ambiguous, mark for manual handling.

#### `repeat_from_day`

Used for events like:

- Day 15 onward every 3 days

This requires:

- `offset_day_start`
- `repeat_every_days`

It ends either at:

- explicit `repeat_until_day`
- a protocol-level end day
- manual plate closure

#### `informational_only`

Used for timeline entries the app should know about but should not sync by default and should not expose as recipe events.

Examples:

- no medium change today
- observation milestone

## Anchor Model

The user should choose a start anchor from source-defined event IDs only.

Examples:

- `day_minus1_seed`
- `day0_chir`
- `day7_plate_ebs`

The selected `start_datetime` means:

`this real-world timestamp corresponds to this protocol event`

Then all future schedule dates are derived relative to that mapping.

## Schedule Expansion Algorithm

Recommended MVP algorithm:

1. load protocol
2. collect events allowed by branch flags
3. find anchor event
4. compute day offset of each schedulable event relative to anchor
5. generate concrete future datetimes
6. mark each generated item with:
   - `action_required`
   - `action_kind`
   - `recipe_selectable`
   - `display_title`
   - `display_note`

### Important Constraint

If the protocol source does not explicitly specify enough timing structure to safely expand an event, the event must be flagged for manual review instead of auto-generated with guessed logic.

## Recipe Integration

The existing calculator should eventually operate on a selected `plate_schedule_event`.

Flow:

1. user opens Dashboard or Today Recipe
2. selects a pending schedule event with `recipe_selectable = true`
3. app resolves back to:
   - protocol
   - protocol event
   - base medium
   - additives
4. app reuses current recipe calculation logic

This preserves the current safety rule that only proper preparation events become executable calculation steps.

## Outlook Sync Design

### Local Settings

Store in `app_settings`:

- tenant mode
- selected calendar id
- sync defaults
- token cache path reference if needed

### Sync Scope

MVP sync target:

- only future pending schedule events
- only where `action_required = true`
- optionally include harvest if marked action-required

### Idempotency Strategy

Each local schedule row should map to at most one remote Outlook event.

Rules:

- if no link exists, create
- if link exists, update
- if local event becomes ineligible, delete remote event and mark link deleted

### Event Payload Shape

Recommended title:

`[Plate] {plate_name} | {action_kind} | {relative_day_label}`

Recommended body fields:

- plate name
- protocol name
- cell line
- plate format and count
- action note
- recipe availability

## Migration Plan for `protocols.json`

Do not rewrite all protocol content at once without structure.

Recommended approach:

1. preserve existing fields
2. add a new nested `schedule` object per event
3. migrate one protocol at a time
4. validate with a script before app load

### Validation Rules

For events with `schedule`:

- `schedule_type` must be present
- `action_required` must be boolean
- `action_kind` must be non-empty

For `repeat_from_day`:

- `offset_day_start` required
- `repeat_every_days` required

For `single_day`:

- `offset_day_start` required
- `offset_day_end` should equal `offset_day_start`

## First Implementation Slice

Build this first before Outlook sync:

1. add SQLite schema and helpers
2. create plate form
3. persist plate rows
4. add minimal schedule metadata for one protocol
5. generate schedule rows locally
6. display Dashboard for today and upcoming events

This gives a usable local product before dealing with auth and remote sync complexity.

## Second Implementation Slice

1. add protocol schema validation
2. migrate all four protocols
3. integrate Today Recipe with generated schedule events

## Third Implementation Slice

1. add Outlook auth
2. add dedicated calendar setup
3. sync future action-required events
4. implement resync on plate edits

## Main Product Tradeoffs

### Tradeoff 1: One Record vs One Physical Plate

Recommended:

- one record can represent a group of identical plates

Reason:

- reduces repetitive data entry
- matches common experimental batching

Risk:

- if plates diverge later, the user must split them manually

### Tradeoff 2: No-Action Days in Calendar

Recommended:

- do not sync no-action days

Reason:

- keeps Outlook usable

Risk:

- the calendar alone no longer tells the full story; the app dashboard remains the source for inactive days

### Tradeoff 3: Open-Ended Maintenance Stages

Recommended:

- continue scheduling until manual completion unless the protocol data explicitly defines an end

Reason:

- safer than inventing a stop day

Risk:

- requires disciplined plate closing by the user

## Immediate Next Step

If proceeding into implementation, the next concrete task should be:

- create the SQLite layer
- create the `plates` UI
- add a small `schedule` block to one protocol as a pilot
- verify that a created plate produces correct local daily events
