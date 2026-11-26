from __future__ import annotations

import csv
import math
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import INTERACTION_METRICS_FILE


def _to_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _percentile(sorted_values: list[float], p: float) -> float:
    if not sorted_values:
        return math.nan
    if len(sorted_values) == 1:
        return sorted_values[0]

    rank = (len(sorted_values) - 1) * p
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return sorted_values[lower]
    weight = rank - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def load_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []

    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _timing_column(items: list[dict[str, str]]) -> str:
    """帧渲染指标用 average_gpu_frame_ms，输入延迟指标用 input_to_camera_change_ms。"""
    if any(item.get("average_gpu_frame_ms") for item in items):
        return "average_gpu_frame_ms"
    return "input_to_camera_change_ms"


def summarize(rows: list[dict[str, str]]) -> list[dict[str, object]]:
    grouped: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        key = (row.get("model_name", "UNKNOWN"), row.get("interaction_type", "UNKNOWN"))
        grouped[key].append(row)

    summary = []
    for (model_name, interaction_type), items in sorted(grouped.items()):
        column = _timing_column(items)
        timings = [
            value
            for value in (_to_float(item.get(column, "")) for item in items)
            if value is not None
        ]
        timings.sort()

        summary.append(
            {
                "model_name": model_name,
                "interaction_type": interaction_type,
                "metric": column,
                "samples": len(timings),
                "vertex_count": items[-1].get("vertex_count", ""),
                "avg_ms": round(mean(timings), 3) if timings else math.nan,
                "median_ms": round(median(timings), 3) if timings else math.nan,
                "p90_ms": round(_percentile(timings, 0.9), 3) if timings else math.nan,
                "min_ms": round(min(timings), 3) if timings else math.nan,
                "max_ms": round(max(timings), 3) if timings else math.nan,
            }
        )

    return summary


def main() -> int:
    metrics_file = Path(sys.argv[1]) if len(sys.argv) > 1 else INTERACTION_METRICS_FILE
    rows = load_rows(metrics_file)
    if not rows:
        print(f"No metrics found: {metrics_file}")
        return 0

    print(f"Metrics file: {metrics_file}")
    print(f"Total samples: {len(rows)}")
    print()

    for row in summarize(rows):
        print(f"Model: {row['model_name']}")
        print(f"  interaction: {row['interaction_type']}")
        print(f"  metric: {row['metric']}")
        print(f"  vertices: {row['vertex_count']}")
        print(f"  samples: {row['samples']}")
        print(f"  avg_ms: {row['avg_ms']}")
        print(f"  median_ms: {row['median_ms']}")
        print(f"  p90_ms: {row['p90_ms']}")
        print(f"  min_ms: {row['min_ms']}")
        print(f"  max_ms: {row['max_ms']}")
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

