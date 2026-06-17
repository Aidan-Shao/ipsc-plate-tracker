from __future__ import annotations

import json
from typing import Dict, List, Optional, Tuple

import pandas as pd
import requests
import streamlit as st

SUPPORTED_STOCK_UNITS = ["ng/mL", "μg/mL", "mg/mL", "nM", "μM", "mM", "M", "mmol/L"]

UNIT_ALIASES = {
    "ng/ml": "ng/mL",
    "ngml": "ng/mL",
    "μg/ml": "μg/mL",
    "ug/ml": "μg/mL",
    "µg/ml": "μg/mL",
    "mg/ml": "mg/mL",
    "nm": "nM",
    "μm": "μM",
    "um": "μM",
    "µm": "μM",
    "mm": "mM",
    "m": "M",
    "mmol/l": "mmol/L",
    "mmolperl": "mmol/L",
    "mmolperliter": "mmol/L",
}

UNIT_DIMENSION = {
    "ng/mL": "mass_per_volume",
    "μg/mL": "mass_per_volume",
    "mg/mL": "mass_per_volume",
    "nM": "molar",
    "μM": "molar",
    "mM": "molar",
    "M": "molar",
    "mmol/L": "molar",
}

UNIT_TO_BASE_FACTOR = {
    "ng/mL": 1.0,
    "μg/mL": 1_000.0,
    "mg/mL": 1_000_000.0,
    "nM": 1.0,
    "μM": 1_000.0,
    "mM": 1_000_000.0,
    "M": 1_000_000_000.0,
    "mmol/L": 1_000_000.0,
}

PLATE_FORMAT_DEFAULTS = {
    "24-well": {
        "wells_per_plate": 24,
        "per_well_ul": 500.0,
        "full_plate_ul": 12_000.0,
    },
    "6-well": {
        "wells_per_plate": 6,
        "per_well_ul": 2_000.0,
        "full_plate_ul": 12_000.0,
    },
}


def normalize_unit(unit: str) -> str:
    if not unit or not str(unit).strip():
        raise ValueError("Empty unit")

    text = str(unit).strip().replace(" ", "")
    text = text.replace("µ", "μ")
    lower = text.lower()

    if lower in UNIT_ALIASES:
        return UNIT_ALIASES[lower]
    if text in UNIT_DIMENSION:
        return text

    raise ValueError(f"Unsupported unit: {unit}")


def convert_to_base(value: float, unit: str) -> Tuple[float, str]:
    canonical = normalize_unit(unit)
    factor = UNIT_TO_BASE_FACTOR[canonical]
    dimension = UNIT_DIMENSION[canonical]
    return value * factor, dimension


def format_concentration(value: float, unit: str) -> str:
    return f"{value:g} {unit}"


def format_volume_ul(volume_ul: Optional[float]) -> str:
    if volume_ul is None:
        return "N/A"
    if volume_ul >= 10:
        return f"{volume_ul:.2f}"
    return f"{volume_ul:.3f}"


def get_plate_format_defaults(plate_format: str) -> dict:
    if plate_format not in PLATE_FORMAT_DEFAULTS:
        raise ValueError(f"Unsupported plate format: {plate_format}")
    return PLATE_FORMAT_DEFAULTS[plate_format]


def calculate_recipe(
    additives: List[dict],
    stock_inputs: Dict[str, Dict[str, str]],
    final_volume_ul: float,
    pipette_warning_ul: float,
) -> dict:
    rows: List[dict] = []
    blocking_errors: List[str] = []
    total_additive_ul = 0.0

    for additive in additives:
        reagent = additive["name"]
        target_value = float(additive["target_value"])
        target_unit = normalize_unit(additive["target_unit"])
        target_base, target_dimension = convert_to_base(target_value, target_unit)

        entered = stock_inputs.get(reagent, {})
        stock_value_raw = entered.get("value", "").strip()
        stock_unit_raw = entered.get("unit", "")

        notes: List[str] = []
        calculated_ul: Optional[float] = None

        if not stock_value_raw:
            notes.append("Missing stock concentration input.")
            blocking_errors.append(f"{reagent}: missing stock concentration.")
            stock_display = ""
            stock_unit_display = stock_unit_raw
        else:
            stock_display = stock_value_raw
            stock_unit_display = stock_unit_raw
            try:
                stock_value = float(stock_value_raw)
            except ValueError:
                notes.append("Stock concentration must be numeric.")
                blocking_errors.append(f"{reagent}: stock concentration is not numeric.")
            else:
                if stock_value <= 0:
                    notes.append("Stock concentration must be > 0.")
                    blocking_errors.append(f"{reagent}: stock concentration must be positive.")
                else:
                    try:
                        stock_unit = normalize_unit(stock_unit_raw)
                    except ValueError:
                        notes.append("Unsupported stock unit.")
                        blocking_errors.append(f"{reagent}: unsupported stock unit.")
                    else:
                        stock_base, stock_dimension = convert_to_base(stock_value, stock_unit)
                        if stock_dimension != target_dimension:
                            notes.append(
                                "Unit-family mismatch (mass/volume vs molarity). Molecular weight is required for cross-family conversion."
                            )
                            blocking_errors.append(
                                f"{reagent}: incompatible units between target ({target_unit}) and stock ({stock_unit})."
                            )
                        elif stock_base < target_base:
                            notes.append(
                                "Stock concentration is lower than target final concentration. Direct preparation is not feasible."
                            )
                            blocking_errors.append(
                                f"{reagent}: stock concentration is lower than target concentration."
                            )
                        elif stock_base == target_base:
                            notes.append(
                                "Stock concentration equals target concentration; it would consume the entire final volume."
                            )
                            blocking_errors.append(
                                f"{reagent}: stock concentration equals target concentration."
                            )
                        else:
                            calculated_ul = (target_base / stock_base) * final_volume_ul
                            total_additive_ul += calculated_ul
                            if calculated_ul < pipette_warning_ul:
                                notes.append(
                                    f"Pipetting volume is very small (< {pipette_warning_ul:g} μL)."
                                )
                            ul_per_ml = (target_base / stock_base) * 1000.0
                            notes.append(
                                f"Equivalent ratio: {ul_per_ml:.2f} μL stock per 1 mL final medium."
                            )

        rows.append(
            {
                "Reagent": reagent,
                "Target final concentration": format_concentration(target_value, target_unit),
                "Stock concentration entered": stock_display,
                "Stock unit": stock_unit_display,
                "Calculated stock volume to add (μL)": format_volume_ul(calculated_ul),
                "Notes/warnings": " ".join(notes).strip(),
                "_calc_ul": calculated_ul,
            }
        )

    base_medium_ul: Optional[float] = None
    if not blocking_errors:
        if total_additive_ul > final_volume_ul:
            blocking_errors.append("Total additive volume exceeds final target volume.")
        else:
            base_medium_ul = final_volume_ul - total_additive_ul
            if base_medium_ul < 0:
                blocking_errors.append("Base medium volume is negative.")

    return {
        "rows": rows,
        "blocking_errors": blocking_errors,
        "total_additive_ul": total_additive_ul,
        "base_medium_ul": base_medium_ul,
    }


def bench_instruction_text(
    protocol_name: str,
    selected_event: str,
    prep_volume_ul: float,
    row_results: List[dict],
    base_medium_ul: float,
    base_medium_name: str,
    fixed_dose_additives: List[dict],
) -> str:
    lines = [
        f"To prepare {prep_volume_ul / 1000:.3f} mL total medium for {selected_event} of {protocol_name}, add:"
    ]
    for row in row_results:
        calc_ul = row.get("_calc_ul")
        if calc_ul is not None:
            lines.append(f"- {calc_ul:.2f} μL of {row['Reagent']} stock")
    for item in fixed_dose_additives:
        lines.append(
            f"- {item['dose_value']:g} {item['dose_unit']} of {item['name']} ({item.get('context', 'fixed-dose step')})"
        )
    lines.append(f"- {base_medium_ul / 1000:.3f} mL of base medium ({base_medium_name})")
    return "\n".join(lines)


def run_gemini_check(
    api_key: str,
    model_name: str,
    temperature: float,
    protocol_name: str,
    event_label: str,
    prep_volume_ul: float,
    rows: List[dict],
    base_medium_ul: float,
) -> str:
    packed_rows = [
        {
            "reagent": row["Reagent"],
            "target": row["Target final concentration"],
            "stock": f"{row['Stock concentration entered']} {row['Stock unit']}",
            "volume_ul": row["Calculated stock volume to add (μL)"],
            "notes": row["Notes/warnings"],
        }
        for row in rows
    ]
    prompt = (
        "Check arithmetic and unit-conversion consistency only. "
        "Do not infer biology and do not rewrite protocol steps. "
        "Return a short verdict and list any math/unit concerns.\n\n"
        f"Protocol: {protocol_name}\n"
        f"Event: {event_label}\n"
        f"Prep volume (uL): {prep_volume_ul:.3f}\n"
        f"Base medium (uL): {base_medium_ul:.3f}\n"
        f"Rows: {json.dumps(packed_rows, ensure_ascii=False)}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature},
    }
    response = requests.post(url, json=payload, timeout=45)
    response.raise_for_status()
    body = response.json()
    candidates = body.get("candidates", [])
    if not candidates:
        return "Gemini returned no candidates."
    parts = candidates[0].get("content", {}).get("parts", [])
    texts = [part.get("text", "") for part in parts if part.get("text")]
    if texts:
        return "\n".join(texts).strip()
    return "Gemini response did not include text output."


def render_recipe_calculator(
    protocol: dict,
    event: dict,
    key_prefix: str,
    default_plate_format: str = "24-well",
    default_plate_count: int = 1,
    default_prep_volume_ml: float = 12.0,
    lock_plate_defaults: bool = False,
    stock_defaults: Optional[Dict[str, Dict[str, str]]] = None,
    default_volume_mode: str = "Use plate defaults",
) -> None:
    additives = event.get("additives", [])
    fixed_dose_additives = event.get("fixed_dose_additives", [])
    stock_defaults = stock_defaults or {}

    st.write(f"**Protocol:** {protocol['protocol_name']}")
    st.write(f"**Selected event:** {event['timepoint']} | {event['event_label']}")
    st.write(f"**Base medium:** {event.get('base_medium', 'Not specified')}")

    if additives:
        additive_text = "; ".join(
            f"{item['name']} ({format_concentration(item['target_value'], normalize_unit(item['target_unit']))})"
            for item in additives
        )
    else:
        additive_text = "None"
    st.write(f"**Additives required:** {additive_text}")

    if event.get("note"):
        st.info(event["note"])

    if fixed_dose_additives:
        fixed_text = " | ".join(
            f"{item['name']}: {item['dose_value']:g} {item['dose_unit']} ({item.get('context', 'fixed-dose')})"
            for item in fixed_dose_additives
        )
        st.warning(f"Fixed-dose items from source: {fixed_text}")

    volume_mode_options = ["Use plate defaults", "Use prep batch volume"]
    if lock_plate_defaults:
        volume_mode = "Use plate defaults"
    else:
        volume_mode = st.radio(
            "Recipe target",
            volume_mode_options,
            horizontal=True,
            index=volume_mode_options.index(default_volume_mode) if default_volume_mode in volume_mode_options else 0,
            key=f"{key_prefix}_volume_mode",
        )

    if volume_mode == "Use plate defaults":
        if lock_plate_defaults:
            plate_format = default_plate_format
            plate_count = int(default_plate_count)
        else:
            c1, c2 = st.columns(2)
            with c1:
                plate_format = st.selectbox(
                    "Plate format",
                    options=list(PLATE_FORMAT_DEFAULTS.keys()),
                    index=list(PLATE_FORMAT_DEFAULTS.keys()).index(default_plate_format),
                    key=f"{key_prefix}_plate_format",
                )
            with c2:
                plate_count = st.number_input(
                    "Plate count",
                    min_value=1,
                    value=int(default_plate_count),
                    step=1,
                    key=f"{key_prefix}_plate_count",
                )
        format_defaults = get_plate_format_defaults(plate_format)
        target_volume_ul = int(plate_count) * float(format_defaults["full_plate_ul"])
        st.info(
            f"Default assumption: {plate_format} = {format_defaults['wells_per_plate']} wells x "
            f"{format_defaults['per_well_ul'] / 1000:g} mL per well = {format_defaults['full_plate_ul'] / 1000:g} mL per plate."
        )
    else:
        prep_volume_ml = st.number_input(
            "Prep batch volume (mL)",
            min_value=0.1,
            value=float(default_prep_volume_ml),
            step=0.5,
            key=f"{key_prefix}_prep_volume_ml",
        )
        target_volume_ul = float(prep_volume_ml) * 1000.0

    with st.expander("Advanced recipe settings"):
        pipette_warning_ul = st.number_input(
            "Small-volume warning threshold (μL)",
            min_value=0.1,
            value=2.0,
            step=0.1,
            key=f"{key_prefix}_pipette_warning",
        )
        overage_pct = st.number_input(
            "Optional overage (%)",
            min_value=0.0,
            value=0.0,
            step=1.0,
            key=f"{key_prefix}_overage_pct",
        )

    prep_volume_ul = target_volume_ul * (1.0 + overage_pct / 100.0)

    st.write(f"Target final culture volume: **{target_volume_ul:.2f} μL ({target_volume_ul / 1000:.3f} mL)**")
    st.write(f"Preparation volume used for calculation: **{prep_volume_ul:.2f} μL ({prep_volume_ul / 1000:.3f} mL)**")

    stock_inputs: Dict[str, Dict[str, str]] = {}
    st.markdown("### Stock Inputs")
    for idx, additive in enumerate(additives):
        reagent = additive["name"]
        target_unit = normalize_unit(additive["target_unit"])
        default_stock = stock_defaults.get(reagent, {})
        default_stock_value = str(default_stock.get("value", "") or "")
        default_stock_unit = default_stock.get("unit", "")
        st.markdown(f"**{reagent}** (target: {format_concentration(additive['target_value'], target_unit)})")
        if default_stock_value and default_stock_unit:
            st.caption(f"Saved default stock: {default_stock_value} {default_stock_unit}")
        col_value, col_unit = st.columns([2, 1])

        with col_value:
            stock_value = st.text_input(
                f"Stock concentration value for {reagent}",
                key=f"{key_prefix}_stock_value_{idx}",
                placeholder="Enter numeric value",
                value=default_stock_value,
                label_visibility="collapsed",
            )

        if default_stock_unit in SUPPORTED_STOCK_UNITS:
            default_unit = default_stock_unit
        else:
            default_unit = target_unit if target_unit in SUPPORTED_STOCK_UNITS else "μg/mL"
        with col_unit:
            stock_unit = st.selectbox(
                f"Stock unit for {reagent}",
                SUPPORTED_STOCK_UNITS,
                index=SUPPORTED_STOCK_UNITS.index(default_unit),
                key=f"{key_prefix}_stock_unit_{idx}",
                label_visibility="collapsed",
            )
        stock_inputs[reagent] = {"value": stock_value, "unit": stock_unit}

    calc = calculate_recipe(
        additives=additives,
        stock_inputs=stock_inputs,
        final_volume_ul=prep_volume_ul,
        pipette_warning_ul=float(pipette_warning_ul),
    )

    table_df = pd.DataFrame(
        [
            {
                "Reagent": row["Reagent"],
                "Target final concentration": row["Target final concentration"],
                "Stock concentration entered": row["Stock concentration entered"],
                "Stock unit": row["Stock unit"],
                "Calculated stock volume to add (μL)": row["Calculated stock volume to add (μL)"],
                "Notes/warnings": row["Notes/warnings"],
            }
            for row in calc["rows"]
        ]
    )
    st.markdown("### Reagent Calculation Table")
    st.dataframe(table_df, width="stretch", hide_index=True)

    blocking_errors = calc["blocking_errors"]
    base_medium_ul = calc["base_medium_ul"]
    if blocking_errors:
        st.error("Calculation blocked until all issues are resolved:")
        for err in sorted(set(blocking_errors)):
            st.write(f"- {err}")
        return

    if base_medium_ul is None:
        st.error("Base medium volume could not be computed.")
        return

    st.success(
        f"Base medium remaining volume: {base_medium_ul:.2f} μL ({base_medium_ul / 1000:.3f} mL) | "
        f"Final total volume: {prep_volume_ul:.2f} μL ({prep_volume_ul / 1000:.3f} mL)"
    )

    bench_text = bench_instruction_text(
        protocol_name=protocol["protocol_name"],
        selected_event=f"{event['timepoint']} | {event['event_label']}",
        prep_volume_ul=prep_volume_ul,
        row_results=calc["rows"],
        base_medium_ul=base_medium_ul,
        base_medium_name=event.get("base_medium", "base medium"),
        fixed_dose_additives=fixed_dose_additives,
    )
    st.markdown("### Bench Instruction")
    st.code(bench_text)

    with st.expander("Optional Gemini verification"):
        gemini_enabled = st.checkbox("Enable Gemini check", value=False, key=f"{key_prefix}_gemini_enabled")
        if gemini_enabled:
            api_key = st.text_input("Gemini API key", type="password", key=f"{key_prefix}_gemini_api_key")
            model_name = st.text_input(
                "Gemini model", value="gemini-2.0-flash", key=f"{key_prefix}_gemini_model_name"
            )
            temperature = st.number_input(
                "Gemini temperature",
                min_value=0.0,
                max_value=1.0,
                value=0.0,
                step=0.1,
                key=f"{key_prefix}_gemini_temperature",
            )
            if st.button("Run Gemini sanity check", key=f"{key_prefix}_gemini_run"):
                if not api_key:
                    st.warning("Enter a Gemini API key to run optional verification.")
                else:
                    try:
                        gemini_text = run_gemini_check(
                            api_key=api_key,
                            model_name=model_name,
                            temperature=float(temperature),
                            protocol_name=protocol["protocol_name"],
                            event_label=f"{event['timepoint']} | {event['event_label']}",
                            prep_volume_ul=prep_volume_ul,
                            rows=calc["rows"],
                            base_medium_ul=base_medium_ul,
                        )
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"Gemini check failed: {exc}")
                    else:
                        st.write(gemini_text)
