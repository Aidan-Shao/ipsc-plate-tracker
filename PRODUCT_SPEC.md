# Plate Tracker + Outlook Sync MVP Spec

## Goal

Build a local-first Streamlit app that:

- lets the user create and manage plate instances
- tracks which protocol each plate follows
- computes whether a plate needs a medium-related action on a given day
- shows a daily dashboard of active plates
- syncs required action events to Outlook Calendar

The app should remain protocol-source-constrained and must not invent protocol steps, timings, reagent logic, or branch logic.

## Non-Goals

- No biological prediction
- No cloud backend in MVP
- No multi-user collaboration in MVP
- No protocol authoring from free text in MVP
- No automatic inference of undocumented branch rules

## Product Model

The app has three distinct layers:

1. Protocol template layer
   Stores source-constrained protocol definitions derived from `protocols.json`.
2. Plate instance layer
   Stores actual user-created plates with protocol assignment and experiment metadata.
3. Calendar sync layer
   Stores the mapping between local schedule events and Outlook events.

These layers must stay separate so protocol lookup logic is not mixed with plate lifecycle state.

## Key Concepts

### Protocol Template

A protocol template is a structured representation of a paper-specific workflow.

It includes:

- paper metadata
- source-constrained event definitions
- branch conditions explicitly present in the source
- schedule metadata used to expand future actions

### Recipe Event

A recipe event is an event that can be used for calculation of daily reagent preparation.

Rules:

- only executable preparation events can be recipe events
- non-addition and non-preparation steps are not recipe events
- this preserves the current project constraint

### Schedule Event

A schedule event is a timeline event associated with a plate instance.

It may represent:

- medium change
- half change
- top-up
- transfer
- harvest
- no action today
- branch-specific action

Schedule events are for dashboard and calendar purposes. They do not automatically become recipe events.

### Plate Instance

A plate instance is a real experiment tracked by the user.

Minimum fields:

- `plate_name`
- `protocol_id`
- `start_datetime`
- `start_anchor`
- `plate_format`
- `plate_count`
- `seeding_density`
- `cell_line_name`
- `branch_flags`
- `status`

## Default MVP Assumptions

These are recommended defaults unless the user overrides them:

- platform remains Streamlit
- local persistence uses SQLite
- Outlook sync uses Microsoft Graph delegated auth
- a dedicated Outlook calendar is used, for example `iPSC Plates`
- calendar sync includes only action-required events
- no-action days are visible in the app dashboard, not in Outlook by default
- one record may represent a group of identical plates via `plate_count`
- start time is tied to a user-selectable protocol anchor, not hardcoded to Day 0

## User Workflows

### 1. Create Plate

User fills:

- plate name
- protocol
- start datetime
- start anchor
- plate format: `24-well` or `6-well`
- plate count
- seeding density
- cell line name
- branch options
- whether Outlook sync is enabled

After save:

- app creates a plate instance
- app expands the protocol into schedule events
- app shows upcoming events
- app optionally syncs action-required events to Outlook

### 2. Daily Review

Dashboard shows:

- total active plate groups
- total underlying plate count
- plates requiring action today
- plates with no action today
- plates overdue for action

For each plate shown today:

- plate name
- protocol
- day/stage
- action summary
- whether recipe calculation is available

### 3. Plate Update

User can edit:

- name
- branch flags
- status
- plate count
- calendar sync enabled flag

Changing time anchor or start time should trigger schedule regeneration and calendar reconciliation.

### 4. Plate Completion or Discard

User marks a plate as:

- completed
- discarded
- paused

This should:

- update local state
- stop future dashboard alerts where appropriate
- remove or update future Outlook events

## Data Model

### SQLite Tables

#### `plates`

- `id`
- `plate_name`
- `protocol_id`
- `start_datetime`
- `start_anchor_event_id`
- `plate_format`
- `plate_count`
- `seeding_density_value`
- `seeding_density_unit`
- `cell_line_name`
- `branch_flags_json`
- `status`
- `calendar_sync_enabled`
- `calendar_id`
- `created_at`
- `updated_at`

#### `plate_schedule_events`

- `id`
- `plate_id`
- `protocol_event_id`
- `scheduled_start`
- `scheduled_end`
- `relative_day_label`
- `action_required`
- `action_kind`
- `recipe_selectable`
- `display_title`
- `display_note`
- `status`
- `created_at`
- `updated_at`

#### `calendar_event_links`

- `id`
- `plate_schedule_event_id`
- `provider`
- `remote_calendar_id`
- `remote_event_id`
- `last_synced_at`
- `sync_status`
- `last_error`

#### `app_settings`

- `key`
- `value_json`

## Protocol Template Schema Extension

Current `protocols.json` is sufficient for lookup and recipe calculation, but not stable scheduling.

Each protocol event should be extended with schedule fields such as:

- `schedule_type`
- `offset_day_start`
- `offset_day_end`
- `repeat_every_days`
- `repeat_until_day`
- `action_required`
- `action_kind`
- `branch_condition`
- `calendar_default`

### Example Intent

- `Day 4` switch event
  - exact single-day action
- `Day 15 onward every 3 days`
  - repeating action beginning on day 15
- `Day 2-4 female line only`
  - branch-gated windowed event
- `Harvest`
  - action event, but not recipe event

## Scheduling Rules

### Rule 1: Source-Constrained Expansion

Schedule generation must only use rules explicitly represented in structured protocol data.

If source wording is ambiguous, the protocol data should be marked for manual clarification rather than inferred silently.

### Rule 2: Separate Scheduling from Calculation

- schedule engine decides if an action exists on a day
- recipe calculator only activates for recipe-selectable events

### Rule 3: Branches Are Explicit

Branch-only schedule events must only be expanded when the user selected the matching branch flags.

### Rule 4: Forward Regeneration

If a plate start date, anchor, or branch changes:

- all future unsatisfied schedule events are regenerated
- existing synced Outlook events are updated or replaced

### Rule 5: No-Action Representation

No-action days may exist in derived daily views, but should not be treated as executable recipe events.

## Outlook Sync MVP

### Auth

- use Microsoft Graph delegated auth
- use `Calendars.ReadWrite`
- store token cache locally

### Calendar Strategy

- create or reuse a dedicated calendar for the app
- sync only future action-required events by default

### Event Title Pattern

Recommended title:

`[Plate] <plate_name> | <action_kind> | <protocol day/stage>`

Example:

`[Plate] HL60 Batch A | Half change | Day 9`

### Event Body

Should include:

- plate name
- cell line name
- protocol name
- plate count and format
- action type
- event note
- whether recipe calculation is available in app

### Sync Operations

Need to support:

- create event
- update event
- delete event
- resync all future events for one plate

## Streamlit MVP Pages

### Dashboard

- today summary
- overdue summary
- upcoming actions

### Plates

- create plate form
- active plates table
- plate detail view

### Today Recipe

- select a plate schedule event
- jump into existing calculator using linked recipe event

### Calendar

- Outlook connection status
- target calendar selection
- sync now
- sync errors

### Protocol Admin

- read-only protocol browser in MVP
- no freeform editing unless explicitly added later

## Open Product Decisions

These decisions still require user confirmation:

1. Should Outlook contain no-action days or only action-required days?
2. Should one plate record usually represent one physical plate or a group of identical plates?
3. Which anchors should be offered on create: only source-defined anchors or a simplified subset?
4. For open-ended protocol stages, should scheduling stop at a default protocol end day or continue until manually closed?
5. Should harvest events sync to Outlook even when no reagent preparation is involved?

## Recommended Defaults

Recommended answers for MVP:

1. Outlook syncs only action-required days.
2. One record may represent a group of identical plates.
3. Offer source-defined anchors only.
4. Use protocol-defined default end where available; otherwise require manual plate completion.
5. Yes, harvest should sync because it is operationally important.

## Delivery Phases

### Phase 1

- add SQLite persistence
- add plate CRUD
- add schedule generation
- add daily dashboard

### Phase 2

- add Outlook auth
- add calendar creation and sync
- add event reconciliation

### Phase 3

- connect schedule events back into recipe calculator
- polish error states
- add resync and archive flows

## Acceptance Criteria for MVP

- user can create a plate with required metadata
- app persists the plate locally
- app expands the assigned protocol into future schedule events
- app dashboard correctly shows which plates need action today
- app can connect to Outlook
- app can create Outlook events for future action-required schedule events
- modifying a plate updates future local schedule and synced Outlook events
- no non-preparation event is exposed as a recipe calculation event
