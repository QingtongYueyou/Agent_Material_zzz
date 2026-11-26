import { useCallback, useEffect, useRef, useState } from "react";
import { absoluteApiUrl } from "../api";
import type { SplatAsset } from "../types";
import { observeGpuCompletion, observeNextPaint } from "../utils/gpuCompletion";

export type SplatRenderEventType = "auto_initial" | "manual_retest";

interface RenderSample {
  id: number;
  startTs: number;
  cancel: (() => void) | null;
}

interface RenderTime {
  sampleId: number;
  durationMs: number;
}

const MAX_PENDING_FRAMES = 3;
const DISPLAY_INTERVAL_MS = 100;

interface RenderMetricInput {
  asset: SplatAsset;
  eventType: SplatRenderEventType;
  runId: number;
  clickTs: number;
  requestStartTs: number;
  sceneReadyTs: number;
  firstFrameTs: number;
}

export function useSplatMetrics() {
  const [renderTime, setRenderTime] = useState<RenderTime | null>(null);
  const enabledRef = useRef(false);
  const pendingRef = useRef(new Map<number, RenderSample>());
  const nextIdRef = useRef(0);
  const latestRef = useRef<RenderTime | null>(null);
  const displayTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastDisplayTsRef = useRef(Number.NEGATIVE_INFINITY);
  const viewUpdateRef = useRef<{ sample: RenderSample; submittedFrame: boolean } | null>(null);

  const cancelRenderMeasurements = useCallback(() => {
    for (const sample of pendingRef.current.values()) sample.cancel?.();
    pendingRef.current.clear();
    viewUpdateRef.current = null;
    if (displayTimerRef.current !== null) clearTimeout(displayTimerRef.current);
    displayTimerRef.current = null;
    latestRef.current = null;
  }, []);

  const resetMetrics = useCallback(() => {
    cancelRenderMeasurements();
    lastDisplayTsRef.current = Number.NEGATIVE_INFINITY;
    setRenderTime(null);
  }, [cancelRenderMeasurements]);

  useEffect(() => {
    const onVisibilityChange = () => {
      if (document.hidden) resetMetrics();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange);
      cancelRenderMeasurements();
    };
  }, [cancelRenderMeasurements, resetMetrics]);

  const setRenderMeasurementEnabled = useCallback((enabled: boolean) => {
    enabledRef.current = enabled;
    if (!enabled) resetMetrics();
  }, [resetMetrics]);

  // Low-level sample allocation; view measurements call this before camera math.
  const beginRenderMeasurement = useCallback((): RenderSample | null => {
    if (!enabledRef.current || document.hidden || pendingRef.current.size >= MAX_PENDING_FRAMES) return null;
    const sample: RenderSample = { id: ++nextIdRef.current, startTs: 0, cancel: null };
    pendingRef.current.set(sample.id, sample);
    sample.startTs = performance.now();
    return sample;
  }, []);

  // Called after drawing the ready revision, before any UI/telemetry work.
  const endRenderMeasurement = useCallback((sample: RenderSample | null, gl: WebGL2RenderingContext) => {
    if (!sample || pendingRef.current.get(sample.id) !== sample) return;
    sample.cancel = observeGpuCompletion(gl, () => {
      if (pendingRef.current.get(sample.id) !== sample) return;
      // Keep this frame pending through the browser's next rendering opportunity.
      sample.cancel = observeNextPaint((observedAt) => {
        if (pendingRef.current.get(sample.id) !== sample) return;
        pendingRef.current.delete(sample.id);
        const durationMs = observedAt - sample.startTs;
        if (document.hidden || !Number.isFinite(durationMs) || durationMs < 0
          || (latestRef.current && sample.id <= latestRef.current.sampleId)) return;
        // Includes GPU polling and waiting for a browser rendering opportunity.
        // This approximates presentation latency, not exclusive GPU/paint work
        // or a confirmed physical screen presentation timestamp.
        latestRef.current = { sampleId: sample.id, durationMs };
        const publish = () => {
          displayTimerRef.current = null;
          if (document.hidden || !latestRef.current) return;
          lastDisplayTsRef.current = performance.now();
          setRenderTime(latestRef.current);
        };
        if (displayTimerRef.current === null) {
          const remaining = DISPLAY_INTERVAL_MS - (performance.now() - lastDisplayTsRef.current);
          if (remaining <= 0) publish();
          else displayTimerRef.current = setTimeout(publish, remaining);
        }
      });
    }, () => {
      if (pendingRef.current.get(sample.id) === sample) pendingRef.current.delete(sample.id);
      // A failed/expired sample is not a zero-duration render.
    });
  }, []);

  // A new camera revision supersedes only an update that has not reached drawing.
  // Already drawn revisions may finish their GPU/paint observation independently.
  const beginViewUpdate = useCallback(() => {
    const previous = viewUpdateRef.current;
    if (previous) pendingRef.current.delete(previous.sample.id);
    const sample = beginRenderMeasurement();
    viewUpdateRef.current = sample ? { sample, submittedFrame: false } : null;
  }, [beginRenderMeasurement]);

  const recordViewFrame = useCallback((gl: WebGL2RenderingContext, sceneReady: boolean) => {
    const update = viewUpdateRef.current;
    if (!update) return;
    if (performance.now() - update.sample.startTs > 10_000) {
      pendingRef.current.delete(update.sample.id);
      viewUpdateRef.current = null;
      return;
    }
    // The first frame processes the new camera; readiness from the previous
    // camera cannot complete this revision.
    if (!update.submittedFrame) {
      update.submittedFrame = true;
      return;
    }
    if (!sceneReady) return;
    viewUpdateRef.current = null;
    endRenderMeasurement(update.sample, gl);
  }, [endRenderMeasurement]);

  const recordRenderFirstFrame = useCallback((input: RenderMetricInput) => {
    // Independent model-loading telemetry, not the displayed metric.
    const metric = {
      event_type: input.eventType,
      model_name: input.asset.model_name,
      model_format: input.asset.model_format,
      vertex_count: input.asset.vertex_count,
      file_size_bytes: input.asset.file_size_bytes,
      click_to_request_start_ms: Number((input.requestStartTs - input.clickTs).toFixed(3)),
      request_start_to_scene_ready_ms: Number((input.sceneReadyTs - input.requestStartTs).toFixed(3)),
      scene_ready_to_first_frame_ms: Number((input.firstFrameTs - input.sceneReadyTs).toFixed(3)),
      click_to_first_frame_ms: Number((input.firstFrameTs - input.clickTs).toFixed(3)),
      viewport_width: window.innerWidth,
      viewport_height: window.innerHeight,
      user_agent: navigator.userAgent,
    };
    fetch(absoluteApiUrl("/api/metrics/render"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ payload: metric }),
      keepalive: true,
    }).catch(() => undefined);
  }, []);

  return {
    renderTime, resetMetrics, cancelRenderMeasurements, setRenderMeasurementEnabled,
    beginRenderMeasurement, endRenderMeasurement, recordRenderFirstFrame,
    beginViewUpdate, recordViewFrame,
  };
}
