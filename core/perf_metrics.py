from __future__ import annotations

import csv
from datetime import datetime, timezone

from config.settings import INTERACTION_METRICS_FILE, RENDER_METRICS_FILE
from core.ply_utils import get_ply_bounds, get_ply_vertex_count, read_ply_header


RENDER_METRIC_FIELDS = [
    "timestamp_utc",
    "event_type",
    "model_name",
    "model_format",
    "vertex_count",
    "file_size_bytes",
    "click_to_request_start_ms",
    "request_start_to_scene_ready_ms",
    "scene_ready_to_first_frame_ms",
    "click_to_first_frame_ms",
    "viewport_width",
    "viewport_height",
    "user_agent",
]

INTERACTION_METRIC_FIELDS = [
    "timestamp_utc",
    "event_type",
    "model_name",
    "model_format",
    "vertex_count",
    "file_size_bytes",
    "interaction_type",
    "input_to_camera_change_ms",
    "viewport_width",
    "viewport_height",
    "user_agent",
]

# 模型交互平均单帧渲染时间：一次视角变更操作内有效渲染帧的平均渲染耗时。
OPERATION_FRAME_MEASUREMENT = "interaction_gpu_frame_mean_v1"
OPERATION_FRAME_METRIC_FIELDS = [
    "measurement_method",
    "average_gpu_frame_ms",
    "total_gpu_frame_ms",
    "frame_count",
    "operation_span_ms",
]


def append_render_metric(record: dict[str, object]) -> None:
    RENDER_METRICS_FILE.parent.mkdir(parents=True, exist_ok=True)
    file_exists = RENDER_METRICS_FILE.exists()

    row = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "event_type": record.get("event_type", ""),
        "model_name": record.get("model_name", ""),
        "model_format": record.get("model_format", ""),
        "vertex_count": record.get("vertex_count", ""),
        "file_size_bytes": record.get("file_size_bytes", ""),
        "click_to_request_start_ms": record.get("click_to_request_start_ms", ""),
        "request_start_to_scene_ready_ms": record.get("request_start_to_scene_ready_ms", ""),
        "scene_ready_to_first_frame_ms": record.get("scene_ready_to_first_frame_ms", ""),
        "click_to_first_frame_ms": record.get("click_to_first_frame_ms", ""),
        "viewport_width": record.get("viewport_width", ""),
        "viewport_height": record.get("viewport_height", ""),
        "user_agent": record.get("user_agent", ""),
    }

    with RENDER_METRICS_FILE.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=RENDER_METRIC_FIELDS)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def append_interaction_metric(record: dict[str, object]) -> None:
    INTERACTION_METRICS_FILE.parent.mkdir(parents=True, exist_ok=True)
    gpu_measurement = record.get("measurement_method") == "event_to_gpu_fence_observed_v1"
    display_measurement = record.get("measurement_method") == "event_to_next_paint_after_gpu_v1"
    settled_measurement = record.get("measurement_method") == "input_end_to_settled_paint_v2"
    pointer_start_measurement = record.get("measurement_method") == "pointer_down_to_settled_paint_v1"
    event_measurement = record.get("measurement_method") == "input_event_to_settled_paint_v1"
    gesture_measurement = record.get("measurement_method") == "gesture_first_input_to_settled_paint_v1"
    frame_measurement = record.get("measurement_method") == "gpu_frame_mean_v1"
    operation_frame_measurement = record.get("measurement_method") == OPERATION_FRAME_MEASUREMENT
    duration_per_render = record.get("measurement_method") == "interaction_duration_per_render_v1"
    output_file = (
        INTERACTION_METRICS_FILE.with_name("interaction_duration_metrics.csv")
        if duration_per_render
        else
        INTERACTION_METRICS_FILE.with_name("interaction_frame_metrics.csv")
        if operation_frame_measurement
        else
        INTERACTION_METRICS_FILE.with_name("frame_render_metrics.csv")
        if frame_measurement
        else
        INTERACTION_METRICS_FILE.with_name("interaction_gesture_metrics.csv")
        if gesture_measurement
        else
        INTERACTION_METRICS_FILE.with_name("interaction_event_metrics.csv")
        if event_measurement
        else
        INTERACTION_METRICS_FILE.with_name("interaction_pointer_start_metrics.csv")
        if pointer_start_measurement
        else
        INTERACTION_METRICS_FILE.with_name("interaction_settled_metrics.csv")
        if settled_measurement
        else
        INTERACTION_METRICS_FILE.with_name("interaction_display_metrics.csv")
        if display_measurement
        else INTERACTION_METRICS_FILE.with_name("interaction_gpu_metrics.csv")
        if gpu_measurement
        else INTERACTION_METRICS_FILE
    )
    fields = list(INTERACTION_METRIC_FIELDS)
    file_exists = output_file.exists()

    row = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "event_type": record.get("event_type", ""),
        "model_name": record.get("model_name", ""),
        "model_format": record.get("model_format", ""),
        "vertex_count": record.get("vertex_count", ""),
        "file_size_bytes": record.get("file_size_bytes", ""),
        "interaction_type": record.get("interaction_type", ""),
        "input_to_camera_change_ms": record.get("input_to_camera_change_ms", ""),
        "viewport_width": record.get("viewport_width", ""),
        "viewport_height": record.get("viewport_height", ""),
        "user_agent": record.get("user_agent", ""),
    }

    if duration_per_render:
        duration_fields = ["measurement_method", "operation_span_ms", "render_count", "average_render_ms"]
        fields += duration_fields
        row.update({key: record.get(key, "") for key in duration_fields})
    elif operation_frame_measurement:
        fields += OPERATION_FRAME_METRIC_FIELDS
        row.update({key: record.get(key, "") for key in OPERATION_FRAME_METRIC_FIELDS})
    elif frame_measurement:
        frame_fields = ["measurement_method", "average_gpu_frame_ms", "frame_count"]
        fields += frame_fields
        row.update({key: record.get(key, "") for key in frame_fields})
    elif gpu_measurement:
        fields += ["measurement_method", "input_to_gpu_complete_observed_ms"]
        row.update({key: record.get(key, "") for key in fields[-2:]})
    elif settled_measurement or pointer_start_measurement or event_measurement or gesture_measurement:
        prefix = "input_event" if event_measurement or gesture_measurement else "input_start" if pointer_start_measurement else "input_end"
        timing_fields = [
            "measurement_method", f"{prefix}_to_settled_paint_ms",
            f"{prefix}_to_scene_ready_ms", "scene_ready_to_gpu_observed_ms",
            "gpu_observed_to_paint_ms",
        ]
        if event_measurement:
            timing_fields.append("superseded_samples_since_reset")
        fields += timing_fields
        row.update({key: record.get(key, "") for key in timing_fields})
    elif display_measurement:
        fields += ["measurement_method", "input_to_next_paint_after_gpu_ms"]
        row.update({key: record.get(key, "") for key in fields[-2:]})

    with output_file.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)
