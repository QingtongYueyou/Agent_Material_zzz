import csv

from core import perf_metrics


def test_release_timing_is_not_mixed_with_legacy_samples(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_metrics, "INTERACTION_METRICS_FILE", tmp_path / "interaction_metrics.csv")
    perf_metrics.append_interaction_metric({
        "measurement_method": "input_end_to_settled_paint_v2",
        "event_type": "pointerup",
        "input_end_to_settled_paint_ms": 25.5,
        "input_to_camera_change_ms": 25.5,
        "input_end_to_scene_ready_ms": 15,
        "scene_ready_to_gpu_observed_ms": 4,
        "gpu_observed_to_paint_ms": 6.5,
    })
    perf_metrics.append_interaction_metric({
        "measurement_method": "event_to_next_paint_after_gpu_v1",
        "event_type": "pointermove",
        "input_to_next_paint_after_gpu_ms": 250,
    })
    with (tmp_path / "interaction_settled_metrics.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 1
    assert rows[0]["event_type"] == "pointerup"
    assert rows[0]["input_end_to_settled_paint_ms"] == "25.5"
    assert sum(float(rows[0][key]) for key in (
        "input_end_to_scene_ready_ms", "scene_ready_to_gpu_observed_ms", "gpu_observed_to_paint_ms",
    )) == 25.5
    assert (tmp_path / "interaction_display_metrics.csv").exists()
    assert not (tmp_path / "interaction_metrics.csv").exists()


def test_pointer_start_has_separate_log_and_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_metrics, "INTERACTION_METRICS_FILE", tmp_path / "interaction_metrics.csv")
    perf_metrics.append_interaction_metric({
        "measurement_method": "pointer_down_to_settled_paint_v1",
        "event_type": "pointerdown",
        "input_start_to_settled_paint_ms": 1525,
        "input_start_to_scene_ready_ms": 1510,
        "scene_ready_to_gpu_observed_ms": 5,
        "gpu_observed_to_paint_ms": 10,
    })
    with (tmp_path / "interaction_pointer_start_metrics.csv").open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert row["input_start_to_settled_paint_ms"] == "1525"
    assert row["input_start_to_scene_ready_ms"] == "1510"
    assert row["event_type"] == "pointerdown"
    assert "input_end_to_settled_paint_ms" not in row
    assert not (tmp_path / "interaction_settled_metrics.csv").exists()


def test_input_event_log_preserves_slow_and_superseded_samples(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_metrics, "INTERACTION_METRICS_FILE", tmp_path / "interaction_metrics.csv")
    perf_metrics.append_interaction_metric({
        "measurement_method": "input_event_to_settled_paint_v1",
        "event_type": "pointermove",
        "input_event_to_settled_paint_ms": 425,
        "input_event_to_scene_ready_ms": 400,
        "scene_ready_to_gpu_observed_ms": 10,
        "gpu_observed_to_paint_ms": 15,
        "superseded_samples_since_reset": 8,
    })
    with (tmp_path / "interaction_event_metrics.csv").open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert row["input_event_to_settled_paint_ms"] == "425"
    assert row["superseded_samples_since_reset"] == "8"
    assert row["event_type"] == "pointermove"
    assert not (tmp_path / "interaction_pointer_start_metrics.csv").exists()


def test_first_input_timing_has_separate_log(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_metrics, "INTERACTION_METRICS_FILE", tmp_path / "interaction_metrics.csv")
    perf_metrics.append_interaction_metric({
        "measurement_method": "gesture_first_input_to_settled_paint_v1",
        "event_type": "pointermove",
        "input_event_to_settled_paint_ms": 240,
    })
    with (tmp_path / "interaction_gesture_metrics.csv").open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert row["input_event_to_settled_paint_ms"] == "240"
    assert "superseded_samples_since_reset" not in row
    assert not (tmp_path / "interaction_event_metrics.csv").exists()


def test_gpu_frame_mean_is_separate_from_input_latency(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_metrics, "INTERACTION_METRICS_FILE", tmp_path / "interaction_metrics.csv")
    perf_metrics.append_interaction_metric({
        "measurement_method": "gpu_frame_mean_v1",
        "event_type": "render_frame",
        "interaction_type": "zoom",
        "average_gpu_frame_ms": 4,
        "frame_count": 3,
    })
    with (tmp_path / "frame_render_metrics.csv").open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert row["average_gpu_frame_ms"] == "4"
    assert row["frame_count"] == "3"
    assert row["input_to_camera_change_ms"] == ""
    assert not (tmp_path / "interaction_metrics.csv").exists()


def test_interaction_frame_mean_has_own_log(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_metrics, "INTERACTION_METRICS_FILE", tmp_path / "interaction_metrics.csv")
    perf_metrics.append_interaction_metric({
        "measurement_method": "interaction_gpu_frame_mean_v1",
        "event_type": "interaction_frame",
        "interaction_type": "rotate_or_pan",
        "average_gpu_frame_ms": 11.25,
        "total_gpu_frame_ms": 1237.5,
        "frame_count": 110,
        "operation_span_ms": 1840,
    })
    with (tmp_path / "interaction_frame_metrics.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 1
    row = rows[0]
    assert row["measurement_method"] == "interaction_gpu_frame_mean_v1"
    assert row["average_gpu_frame_ms"] == "11.25"
    assert row["total_gpu_frame_ms"] == "1237.5"
    assert row["frame_count"] == "110"
    assert row["operation_span_ms"] == "1840"
    assert row["interaction_type"] == "rotate_or_pan"
    assert row["event_type"] == "interaction_frame"
    assert row["input_to_camera_change_ms"] == ""
    assert not (tmp_path / "interaction_metrics.csv").exists()
    assert not (tmp_path / "frame_render_metrics.csv").exists()


def test_operation_duration_divided_by_render_count(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_metrics, "INTERACTION_METRICS_FILE", tmp_path / "interaction_metrics.csv")
    perf_metrics.append_interaction_metric({
        "measurement_method": "interaction_duration_per_render_v1",
        "operation_span_ms": 2000,
        "render_count": 100,
        "average_render_ms": 20,
    })
    with (tmp_path / "interaction_duration_metrics.csv").open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert float(row["average_render_ms"]) == float(row["operation_span_ms"]) / int(row["render_count"])
    assert not (tmp_path / "interaction_frame_metrics.csv").exists()
