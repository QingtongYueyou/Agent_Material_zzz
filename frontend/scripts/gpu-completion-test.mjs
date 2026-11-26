import assert from "node:assert/strict";
import fs from "node:fs";
import ts from "typescript";
const source = fs.readFileSync(new URL("../src/utils/gpuCompletion.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { observeGpuCompletion, observeNextPaint } = await import("data:text/javascript;base64," + Buffer.from(compiled).toString("base64"));
const delay = () => new Promise(resolve => setTimeout(resolve, 20));
async function waitFor(predicate) {
  const deadline = performance.now() + 2000;
  while (!predicate() && performance.now() < deadline) await delay();
  assert.ok(predicate(), "asynchronous GPU/paint observation did not complete");
}
function context(statuses) {
  let deleted = 0;
  let flushed = false;
  return {
    SYNC_GPU_COMMANDS_COMPLETE: 1, ALREADY_SIGNALED: 2, CONDITION_SATISFIED: 3, WAIT_FAILED: 4,
    isContextLost: () => false,
    fenceSync: () => ({}),
    flush: () => { flushed = true; },
    clientWaitSync: () => { assert.ok(flushed); return statuses.shift() ?? 0; },
    deleteSync: () => { deleted++; },
    deleted: () => deleted,
  };
}
let completed = 0, failed = 0;
const gl = context([0, 0, 3]);
observeGpuCompletion(gl, () => completed++, () => failed++);
assert.equal(completed, 0);
await waitFor(() => completed === 1);
assert.equal(completed, 1);
assert.equal(failed, 0);
assert.equal(gl.deleted(), 1);
const cancelled = context([3]);
observeGpuCompletion(cancelled, () => completed++, () => failed++)();
await delay();
assert.equal(completed, 1);
assert.equal(cancelled.deleted(), 1);
const broken = context([4]);
observeGpuCompletion(broken, () => completed++, () => failed++);
await waitFor(() => failed === 1);
assert.equal(completed, 1);
assert.equal(failed, 1);
assert.equal(broken.deleted(), 1);

globalThis.window = {
  requestAnimationFrame: (callback) => setTimeout(() => callback(performance.now()), 0),
  cancelAnimationFrame: (id) => clearTimeout(id),
  setTimeout,
  clearTimeout,
};
let painted = 0;
observeNextPaint(() => painted++);
assert.equal(painted, 0);
await waitFor(() => painted === 1);
assert.equal(painted, 1);
const cancelPaint = observeNextPaint(() => painted++);
cancelPaint();
await delay();
assert.equal(painted, 1);

console.log("Interaction timing tests passed: GPU signal, cancellation, failure, next paint");
