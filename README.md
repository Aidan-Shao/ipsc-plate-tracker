# Plate Tracker + Protocol Recipe Calculator (Streamlit)

Local Streamlit app for:

- tracking plate groups against source-constrained iPSC/hPSC-to-neutrophil protocols
- showing which plates need action today
- applying basic local schedule overrides
- calculating daily reagent recipes from protocol events

Outlook sync is now scaffolded for explicitly schedulable future action events, but still depends on user-provided Microsoft Graph app configuration and only syncs plate groups with sync enabled.

## Scope
- Plate group creation and local persistence
- Local schedule generation from source-constrained protocol events
- Dashboard of today / overdue / upcoming action-required events
- Basic manual override: skip event, move event date, close plate group
- Daily medium/reagent recipe calculation using `C1V1 = C2V2`
- Unit-safe concentration conversion for supported units
- Optional Gemini panel for secondary sanity check
- No biological prediction logic
- Microsoft Graph / Outlook device-login flow scaffold
- Dedicated Outlook calendar creation or reuse
- Sync of future action-required events for sync-enabled plate groups
- Optional daily summary sync showing both action-needed and no-action plate groups
- Local sync preview so the user can inspect what would sync before authenticating

## Install
1. Open terminal.
2. Install dependencies:
   ```bash
   cd "/Users/kunmingshao/Desktop/ipsc_neu_differentiation protocol compare/ipsc_protocol_agent"
   python3 -m pip install -r requirements.txt
   ```

## Run
```bash
cd "/Users/kunmingshao/Desktop/ipsc_neu_differentiation protocol compare/ipsc_protocol_agent"
python3 -m streamlit run app.py
```

## macOS Desktop Release
The packaged `.app` is meant to be self-contained. End users should not need to install Python, `pip`, or any package manually.

Important distribution constraints:
- A plain PyInstaller `.app` is not enough for zero-terminal distribution on other Macs.
- To avoid the macOS `"... is damaged and can't be opened"` Gatekeeper error, the app must be signed with an Apple `Developer ID Application` certificate and notarized by Apple.
- The current build machine is `arm64`. An `arm64` artifact only supports Apple Silicon Macs. If you need Intel support, build an `x86_64` or `universal2` release.

Build commands:
```bash
cd "/Users/kunmingshao/Desktop/ipsc_neu_differentiation protocol compare/ipsc_protocol_agent"

# Local smoke build only. This is not suitable for non-technical users.
python3 build_release.py --allow-unsigned

# Signed + notarized release for real distribution.
export APPLE_DEVELOPER_IDENTITY="Developer ID Application: Your Name (TEAMID)"
export APPLE_NOTARY_PROFILE="your-notarytool-profile"
python3 build_release.py
```

Behavior of `build_release.py`:
- Refuses to produce a misleading "final release" zip unless signing credentials are present, unless `--allow-unsigned` is used explicitly.
- Names artifacts with the actual macOS architecture.
- Adds macOS bundle metadata such as app version and Calendar usage description.
- Verifies the bundle with `codesign` and checks Gatekeeper with `spctl`.

## File Structure
- `app.py`: Streamlit entrypoint and page routing
- `protocol_store.py`: protocol loading, search, anchors, branch discovery
- `schedule_engine.py`: local schedule generation from protocol events
- `db.py`: SQLite persistence for plate groups and schedule events
- `recipe.py`: recipe calculator and unit-safe conversion logic
- `calendar_sync.py`: Microsoft Graph auth and Outlook sync helpers
- `protocols.json`: local structured protocol data (source-constrained)
- `PRODUCT_SPEC.md`: product-level MVP scope and defaults
- `IMPLEMENTATION_BLUEPRINT.md`: implementation plan and schema blueprint
- `OUTLOOK_SETUP.md`: Microsoft Graph / Outlook app registration and sync setup
- `GRAPH_APP_TEMPLATE.md`: concrete Microsoft Entra app registration checklist

## Protocol Data Storage
Protocol content is stored in `protocols.json` under `protocols[].events[]`.

Each event includes:
- `timepoint`
- `event_label`
- `selectable` (only executable preparation events are selectable)
- `base_medium`
- `additives` (target concentration + unit)
- optional `fixed_dose_additives`
- source text fields (`raw_added_factors`, `operation`, optional `note`)

## Event Modeling
- Events remain modeled as source-constrained day/stage/event rows.
- Non-addition steps remain preserved in data and marked `selectable: false`.
- Recipe calculation still only uses `selectable: true` events.
- Local scheduling currently auto-expands only source patterns that are explicit enough to do safely.
- Ambiguous protocol timing stays visible as manual-review warnings instead of being silently guessed.
- Only explicitly schedulable action-required events are eligible for Outlook sync.

## Outlook Sync Setup
1. Register a Microsoft Graph public client application in Azure / Microsoft Entra.
2. Grant delegated `Calendars.ReadWrite` and `User.Read` permissions.
3. In the app's `Calendar` page, enter:
   - Microsoft Graph client ID
   - authority, usually `https://login.microsoftonline.com/common`
   - desired app calendar name
4. Start device login, complete the Microsoft sign-in flow, then sync future events.

The app only syncs plate groups where Outlook sync is enabled. It can sync:

- future pending action-required schedule events
- optional daily summary events that list both action-needed and no-action plate groups

## Calculation Rules
- Uses final prep volume (including optional overage).
- Default mode: number of wells with 24-well assumptions (500 μL/well default).
- Supports manual total final volume override.
- For each additive, stock volume is computed by `V1 = (C2/C1) * V2`.
- Remaining base medium volume is `V2 - sum(additive volumes)`.
- Blocks invalid inputs (missing, non-numeric, <=0, incompatible unit families, impossible direct dilution, negative base medium).
- Warns on very small pipetting volumes.

Supported concentration units:
- `ng/mL`, `μg/mL`, `mg/mL`
- `nM`, `μM`, `mM`, `M`, `mmol/L`

## How to Add a New Protocol
1. Edit `/Users/kunmingshao/Desktop/protocols.json`.
2. Add a new item in `protocols` with unique `protocol_id`.
3. Add `events` with source-constrained details.
4. Mark only executable preparation events as `selectable: true`.
5. Keep non-preparation events as `selectable: false`.
6. If you want plate scheduling support, ensure the event timing is explicit enough for safe local expansion or add structured schedule metadata later.
7. Restart Streamlit app.

## Word Parsing Assumptions
- Source file used: `/Users/kunmingshao/Desktop/four_neutrophil_protocols.docx`.
- Structured protocol content was taken from the 4 summary tables in the DOCX.
- Rows with explicit additive concentrations were mapped to selectable preparation events.
- Rows marked as none/no new factors/remove were retained but set non-selectable.
- Branch-only steps (for example AKT branch; female-line-only VEGF) were preserved as separate events with notes.

## Important Note
This tool is for plate tracking, protocol lookup, schedule support, and recipe calculation only. It does not predict differentiation outcomes, efficiency, maturity, or biology.
