from __future__ import annotations

import math
from typing import Any


def _json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return str(value)


def _dataframe_records(df: Any, field_map: dict[str, str]) -> list[dict[str, Any]]:
    if df is None or not hasattr(df, "to_dict"):
        return []

    records = df.to_dict(orient="records")
    result: list[dict[str, Any]] = []
    for row in records:
        normalized: dict[str, Any] = {}
        for source_key, target_key in field_map.items():
            normalized[target_key] = _json_safe(row.get(source_key))
        result.append(normalized)
    return result


def serialize_viz(viz: Any) -> dict[str, Any] | None:
    if not isinstance(viz, dict) or not viz.get("filename"):
        return None

    return {
        "filename": _json_safe(viz.get("filename")),
        "cif_path": _json_safe(viz.get("cif_path")),
        "lattice": _dataframe_records(
            viz.get("lattice_df"),
            {
                "Parameter": "parameter",
                "Value": "value",
                "Unit": "unit",
            },
        ),
        "composition": _dataframe_records(
            viz.get("comp_df"),
            {
                "Element": "element",
                "Count": "count",
                "Fraction": "fraction",
            },
        ),
        "xrd": _dataframe_records(
            viz.get("xrd_df"),
            {
                "2Theta": "two_theta",
                "Intensity": "intensity",
                "HKL": "hkl",
            },
        ),
    }


def serialize_structure_summaries(summaries: Any) -> list[dict[str, Any]]:
    if not isinstance(summaries, list):
        return []

    result: list[dict[str, Any]] = []
    for summary in summaries:
        if not isinstance(summary, dict):
            continue
        result.append(
            {
                "file_id": _json_safe(summary.get("file_id")),
                "filename": _json_safe(summary.get("filename")),
                "mp_id": _json_safe(summary.get("mp_id")),
                "formula": _json_safe(summary.get("formula")),
                "crystal_system": _json_safe(summary.get("crystal_system")),
                "spacegroup_symbol": _json_safe(summary.get("spacegroup_symbol")),
                "spacegroup_number": _json_safe(summary.get("spacegroup_number")),
                "lattice": _dataframe_records(
                    summary.get("lattice_df"),
                    {"Parameter": "parameter", "Value": "value", "Unit": "unit"},
                ),
                "composition": _dataframe_records(
                    summary.get("composition_df"),
                    {"Element": "element", "Count": "count", "Fraction": "fraction"},
                ),
            }
        )
    return result


def serialize_workflow_event(event: dict[str, Any]) -> dict[str, Any]:
    payload = dict(event)
    if payload.get("type") == "final":
        payload["viz"] = serialize_viz(payload.get("viz"))
        payload["artifacts"] = _json_safe(payload.get("artifacts") or [])
        payload["structure_summaries"] = serialize_structure_summaries(payload.get("structure_summaries"))
    return _json_safe(payload)
