import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import ts from "typescript";

const source = fs.readFileSync(new URL("../src/hooks/useSplatMetrics.ts", import.meta.url), "utf8");
const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
let now = 1000, displayed = null, nextTimer = 0;
const gpu = [], paint = [], timers = new Map(), listeners = new Map(), effects = [];
const sandbox = {
  exports: {}, performance: { now: () => now },
  document: {
    hidden: false,
    addEventListener: (name, cb) => listeners.set(name, cb),
    removeEventListener: name => listeners.delete(name),
  },
  setTimeout: (cb, delay) => { const id = ++nextTimer; timers.set(id, { cb, at: now + delay }); return id; },
  clearTimeout: id => timers.delete(id),
  require: name => {
    if (name === "react") return {
      useCallback: fn => fn, useRef: current => ({ current }),
      useEffect: fn => effects.push(fn()),
      useState: value => [value, next => { displayed = next; }],
    };
    if (name === "../api") return { absoluteApiUrl: url => url };
    if (name === "../utils/gpuCompletion") return {
      observeGpuCompletion: (_, cb, fail) => {
        const entry = { cb, fail, cancelled: false };
        gpu.push(entry);
        return () => { entry.cancelled = true; };
      },
      observeNextPaint: cb => {
        const entry = { cb, cancelled: false };
        paint.push(entry);
        return () => { entry.cancelled = true; };
      },
    };
    throw new Error(name);
  },
};
vm.runInNewContext(code, sandbox);
const hook = sandbox.exports.useSplatMetrics();
function advance(ms) {
  now += ms;
  for (const [id, timer] of timers) {
    if (timer.at <= now) { timers.delete(id); timer.cb(); }
  }
}
function render(cpuMs = 2) {
  const sample = hook.beginRenderMeasurement();
  advance(cpuMs); // Renderer CPU submission is included.
  hook.endRenderMeasurement(sample, {});
  return sample;
}
function complete(entry, afterMs, browserMs = 16) {
  advance(afterMs);
  const count = paint.length;
  entry.cb(now);
  if (paint.length > count) {
    advance(browserMs);
    paint.at(-1).cb(now);
  }
}

assert.equal(hook.beginRenderMeasurement(), null);
hook.setRenderMeasurementEnabled(true);
const first = render(4);
advance(6); gpu.at(-1).cb(now);
assert.equal(displayed, null); // GPU completion alone must not publish.
advance(16); paint.at(-1).cb(now);
assert.equal(displayed.durationMs, 26); // CPU 4 + GPU observation 6 + browser opportunity 16.
assert.equal(displayed.sampleId, first.id);

// Latest completion, not a median; the final pending display publishes even after input stops.
const second = render(3);
complete(gpu.at(-1), 17);
assert.equal(displayed.durationMs, 26);
advance(100);
assert.equal(displayed.durationMs, 36); // Display throttling is not part of the duration.
assert.equal(displayed.sampleId, second.id);

// Each frame keeps its own start, even while several submissions are in flight.
hook.resetMetrics();
const a = render(), ga = gpu.at(-1);
const b = render(), gb = gpu.at(-1);
const c = render(), gc = gpu.at(-1);
assert.equal(hook.beginRenderMeasurement(), null); // Bounded GPU queue.
complete(gb, 12);
const newestDuration = now - b.startTs;
assert.equal(displayed.durationMs, newestDuration);
complete(ga, 30); // Older observation cannot overwrite a newer completed frame.
advance(100);
assert.equal(displayed.sampleId, b.id);
complete(gc, 500);
advance(100);
assert.ok(displayed.durationMs > 300); // No artificial ceiling.
assert.equal(displayed.sampleId, c.id);
assert.ok(a.startTs < b.startTs && b.startTs < c.startTs);

// Holding/dragging duration never enters a new frame's measurement.
advance(5000);
render(3);
complete(gpu.at(-1), 7);
assert.equal(displayed.durationMs, 26);

// Model reset/context reset cancels observers and pending display work.
render(); const stale = gpu.at(-1);
hook.resetMetrics();
assert.equal(stale.cancelled, true);
stale.cb(now + 1000);
advance(200);
assert.equal(displayed, null);
render(); const failed = gpu.at(-1);
failed.fail();
assert.equal(displayed, null); // Failures never become 0ms.

// Waiting for a browser opportunity still occupies a slot and is cancellable.
const awaitingPaint = [];
for (let i = 0; i < 3; i++) {
  render();
  gpu.at(-1).cb(now);
  awaitingPaint.push(paint.at(-1));
}
assert.equal(hook.beginRenderMeasurement(), null);
hook.resetMetrics();
for (const entry of awaitingPaint) {
  assert.equal(entry.cancelled, true);
  entry.cb(now + 500);
}
assert.equal(displayed, null);

// Hiding the page clears results and discards background measurements.
render(); const hidden = gpu.at(-1);
sandbox.document.hidden = true;
listeners.get("visibilitychange")();
assert.equal(hidden.cancelled, true);
assert.equal(hook.beginRenderMeasurement(), null);
hidden.cb(now);
assert.equal(displayed, null);
sandbox.document.hidden = false;
render(); complete(gpu.at(-1), 5);
render(); complete(gpu.at(-1), 5);
assert.ok(timers.size > 0);
hook.setRenderMeasurementEnabled(false);
advance(1000);
assert.equal(displayed, null);
assert.equal(timers.size, 0);
assert.equal(hook.beginRenderMeasurement(), null);
// View timing starts before camera math and survives asynchronous scene work.
hook.setRenderMeasurementEnabled(true);
hook.resetMetrics();
advance(2000); // User holds the mouse before moving: outside the sample.
hook.beginViewUpdate();
const viewStarted = now;
advance(4); // Camera update.
let gpuCount = gpu.length;
hook.recordViewFrame({}, true); // Old camera's ready flag cannot complete a new revision.
assert.equal(gpu.length, gpuCount);
advance(80); hook.recordViewFrame({}, false); // Sort in flight.
advance(40); hook.recordViewFrame({}, false); // LOD in flight.
assert.equal(gpu.length, gpuCount);
advance(3); hook.recordViewFrame({}, true); // Results have actually been drawn.
assert.equal(gpu.length, gpuCount + 1);
complete(gpu.at(-1), 5, 16);
assert.equal(displayed.durationMs, now - viewStarted);
assert.equal(displayed.durationMs, 148);

// Repeated inputs replace unrendered revisions instead of accumulating gesture time.
hook.resetMetrics();
for (let i = 0; i < 100; i++) {
  hook.beginViewUpdate();
  advance(20);
  hook.recordViewFrame({}, false);
}
hook.beginViewUpdate();
const latestStart = now;
hook.recordViewFrame({}, false);
advance(35);
hook.recordViewFrame({}, true);
complete(gpu.at(-1), 5, 16);
assert.equal(displayed.durationMs, now - latestStart);
assert.equal(displayed.durationMs, 56);

// An expired update is never emitted as a fast sample.
gpuCount = gpu.length;
hook.beginViewUpdate();
advance(10001);
hook.recordViewFrame({}, true);
hook.recordViewFrame({}, true);
assert.equal(gpu.length, gpuCount);
hook.resetMetrics();
hook.recordViewFrame({}, true);
assert.equal(displayed, null);
effects.forEach(cleanup => cleanup?.());
console.log("Render timing passed: independent frames, CPU/GPU/browser opportunity, latest result, bounded queue through paint, throttled display, reset/visibility/failure cleanup.");
