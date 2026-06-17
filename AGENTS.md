# AGENTS.md

## Project Rules
- Protocol data are source-constrained to `/Users/kunmingshao/Desktop/four_neutrophil_protocols.docx` and curated into `protocols.json`.
- Do not invent protocol steps, reagents, concentrations, media, timing, or branch logic.
- Do not merge or mix logic across papers/protocols.
- Default plate assumption: 24-well, 500 μL final volume per well.
- Selectable preparation units are event-based (day/stage/event), not forced day-by-day.
- Non-addition/non-preparation events must not be offered as executable recipe events.
- Calculation is local-first using C1V1 with explicit unit-family safety checks.
- Streamlit-only scope unless explicitly changed by user.
