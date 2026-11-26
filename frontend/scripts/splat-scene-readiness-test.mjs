import assert from "node:assert/strict";
import fs from "node:fs";
import ts from "typescript";
const source = fs.readFileSync(new URL("../src/utils/splatSceneReadiness.ts", import.meta.url), "utf8");
const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { captureSceneReadiness, renderedSceneIsReady } = await import("data:text/javascript;base64," + Buffer.from(code).toString("base64"));
const state = () => ({
  sorting: false, sortDirty: false, lodDirty: false, dirty: false,
  sortTimeoutId: -1, updateTimeoutId: -1, lodInitQueue: [], lodUpdates: [],
  current: { version: 1, mappingVersion: 1 }, display: { version: 1, mappingVersion: 1 },
  lastLod: undefined, currentLod: undefined, lastSortTime: 1, lodWorker: { queue: null },
});
const spark = state();
assert.equal(renderedSceneIsReady(spark, captureSceneReadiness(spark)), true);
spark.lastLod = {}; // lodDirty already false while traversal is awaited.
assert.equal(captureSceneReadiness(spark).ready, false);
spark.currentLod = spark.lastLod;
spark.lodWorker.queue = []; // Empty queue still means an exclusive worker task is active.
assert.equal(captureSceneReadiness(spark).ready, false);
spark.lodWorker.queue = null;
const before = captureSceneReadiness(spark);
spark.lodWorker.queue = []; // No-op cleanup started by this render should not block forever.
assert.equal(renderedSceneIsReady(spark, before), true);
spark.current.version++;
assert.equal(renderedSceneIsReady(spark, before), false);
for (const change of [
  { sorting: true }, { sortDirty: true }, { dirty: true }, { lodDirty: true },
  { sortTimeoutId: 42 }, { updateTimeoutId: 42 }, { lodInitQueue: [{}] },
  { lodUpdates: [{}] }, { display: { version: 1, mappingVersion: 2 } },
]) assert.equal(captureSceneReadiness({ ...state(), ...change }).ready, false);
for (const key of ["fetchers", "fetched", "newUploads", "readyUploads", "lodTreeUpdates"]) {
  const pager = { fetchers: [], fetched: [], newUploads: [], readyUploads: [], lodTreeUpdates: [] };
  pager[key] = [{}];
  assert.equal(captureSceneReadiness({ ...state(), pager }).ready, false);
}
console.log("Scene readiness passed: asynchronous LOD, worker ownership, sorting, applied versions and pending page uploads.");
