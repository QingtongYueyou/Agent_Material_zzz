# Raw Metrics

This directory stores runtime metric logs and local analysis samples.

Layout:

- Current UI: “渲染时间” is the latest completed camera revision's wall time from
  immediately before camera calculations through related sorting/LOD completion,
  drawing the applied results, asynchronous GPU fence completion,
  and a subsequent browser rendering opportunity (`requestAnimationFrame` followed
  by a zero-delay task). It includes CPU submission, GPU queue/execution, polling
  delay, camera calculations, asynchronous sort/LOD and active paging/upload waits,
  and waiting for the browser rendering step. This is a presentation-latency
  approximation, not a direct measurement of browser painting/compositing work;
  it excludes mouse holding and waiting for subsequent input, and does not confirm
  physical screen presentation. Each processed camera update has its own revision.
  A newer input supersedes an undrawn revision; it never inherits its start time.
  Once a revision is drawn, its GPU/paint observation may finish independently.
  Continuous input can supersede every unready revision: the display then retains
  the last valid result, rather than reporting a partial frame as a full update.
  Neither mouse release nor a wheel debounce timer is a completion requirement.
  Spark 2.0 readiness checks include worker ownership, last/current LOD identity,
  sort/update timers, applied mapping versions and pending paging/uploads; flags
  alone are insufficient. Readiness is checked before and after drawing, with
  at least one processing frame after each camera revision.
  At most three samples are pending; UI updates are limited to once per 100ms
  with a trailing update, and the display retains the final completed value.
  Hidden pages, context loss and model switches cancel pending samples.
  Invalid/timed-out samples are discarded, never recorded as zero or clamped.
  This live value is not persisted to the historical interaction CSVs below.
  Existing initial-load telemetry in `render_metrics.csv` remains independent.
- Historical: `interaction_display_metrics.csv`, method
  `event_to_next_paint_after_gpu_v1`. “交互延时” displayed P50 of the latest
  30 valid interactions (all available samples when fewer than 30).
  A drag starts timing at its first effective pointermove; wheel measurements
  start at a sampled wheel event and are throttled to 250ms. Completion waits
  for scene updates, GPU completion and a subsequent browser paint opportunity.
  Pointer release is not the endpoint. The other methods below are historical.
- Historical: `interaction_duration_metrics.csv`, method `interaction_duration_per_render_v1`.
  平均渲染时间 = operation_span_ms / render_count, in ms/render call.
  For example, a 2000ms operation with 100 completed renderer.render() calls
  averages 20ms/call. This is elapsed operation time, not accumulated GPU time.
  Rotation starts on the first effective movement and ends on release. Zoom
  ends 200ms after the last wheel event; that interval and its renders belong
  to the operation window. Counts and averages reset for each new operation.
  One row is one completed operation. Zero-render operations have no mean.
- Historical: `interaction_frame_metrics.csv`, method `interaction_gpu_frame_mean_v1`.
  Metric name: 模型交互平均单帧渲染时间 (model interaction average single-frame render time).
  Definition: the average time the system needs to render each valid frame while the
  user changes the view (rotate / zoom / pan).
  Statistics window: from the moment the system receives the view-change operation
  until that operation ends; every valid frame rendered in that window is counted.
  Formula: average single-frame render time = sum of the per-frame render durations
  divided by the number of valid frames, in ms/frame.
  One row is one completed operation, not a running snapshot; rows are independent
  operation samples. To aggregate a per-frame mean across operations, divide
  the sum of total_gpu_frame_ms by the sum of frame_count (do not take an
  unweighted average of operation means with different frame counts).
  Operation boundaries: a drag runs from its first effective view change to
  pointerup/pointercancel; a wheel burst runs from its first effective view change
  until 200 ms of wheel silence. Switching between rotate and zoom closes the
  previous operation and starts a new one.
  Frames rendered outside an operation are never sampled. Automatic rotation is not
  a user-initiated view change, so it is not measured.
  The per-frame duration is the GPU execution time of `renderer.render()` measured
  with `EXT_disjoint_timer_query_webgl2`; it excludes CPU sorting/LOD work and the
  refresh interval. Unsupported GPU timing displays unavailable, never a
  CPU/refresh-time proxy.
- `frame_render_metrics.csv`: method `gpu_frame_mean_v1`; the earlier per-gesture
  running snapshot of the same quantity. The mean is sum of valid GPU elapsed-query
  durations / measured frame count for the current rotation or zoom gesture. Only
  frames with a view-changing input (including automatic rotation) are sampled, not
  idle frames. Each row is a cumulative snapshot, not an independent frame; do not
  average rows. New drags reset the mean; wheel gaps >150ms start a new zoom gesture.
  Unsupported GPU timing displays unavailable, never a CPU/refresh-time proxy.
  Historical; not comparable to `interaction_frame_metrics.csv`.
- `render_metrics.csv`: render timing metrics
- `interaction_metrics.csv`: interaction latency metrics
- Previous drag timing used `interaction_event_metrics.csv` below: each new
  effective movement replaces any pending drag sample. Long gestures do not
  accumulate into one render duration. Wheel sampling retains its 250 ms
  throttle and `interaction_gesture_metrics.csv` method.
- `interaction_gesture_metrics.csv`: `gesture_first_input_to_settled_paint_v1`;
  historical first-movement drag samples and current sampled wheel events to scene
  updates, GPU completion and a subsequent paint opportunity. Later movement
  keeps the original start while invalidating old candidate frames. A drag is
  sampled once in the historical drag implementation; wheel starts are throttled
  to 250 ms. No release requirement.
  The UI displays the latest completed sample. This can include subsequent
  dragging time while waiting for a stable view; it is not per-event latency.
- `interaction_event_metrics.csv`: `input_event_to_settled_paint_v1`;
  each effective pointermove (and historical wheel samples) to its view's settled post-GPU paint
  opportunity. No pointer-release requirement or wheel quiet window. Inputs
  that replace a pending view cancel the old sample; they are counted in
  `superseded_samples_since_reset`, not treated as fast completed samples.
  Completed samples alone cannot establish a worst-case 300 ms guarantee for
  continuous input. Timestamps approximate browser paint, not physical display.
- `interaction_pointer_start_metrics.csv`: `pointer_down_to_settled_paint_v1`;
  pointer down to the final view's post-GPU paint opportunity after release.
  Includes holding/dragging time. The `input_start_to_scene_ready_ms` phase
  includes the user's action duration, not just renderer work. Wheel timing
  retains the last-event definition below. Do not pool these different origins.
- `interaction_settled_metrics.csv`: `input_end_to_settled_paint_v2` measurements;
  pointer release (or the last wheel event in a burst) to a paint opportunity
  after the final view's sorting/LOD/page loading and GPU work complete.
  Wheel bursts use a 150 ms quiet window to confirm the final event; this
  confirmation delay is not added to an already observed completion time.
  Values exclude holding/dragging time and are not physical screen-present
  timestamps. They must not be pooled with the older input-start measurements.
  Diagnostic columns split the total into scene readiness (including frame
  confirmation), GPU completion observation (including polling/scheduling),
  and the subsequent paint opportunity; these are not GPU-only execution times.
- `samples/`: local sample or intermediate model files used for analysis

The CSV files remain at this level so existing metric writers do not need path changes.

Both CSVs hold rows from every workspace that renders splats, so rows are not
workspace-scoped. Rows produced by the 3DGS reconstruction workspace are
identified by `model_format=ply` together with `model_name` set to the
reconstruction job name; rows from the analysis workspace use the asset's
`model_name`/`model_format` instead.
