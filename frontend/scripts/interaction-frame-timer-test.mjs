import assert from "node:assert/strict";
import fs from "node:fs";
import ts from "typescript";
const source = fs.readFileSync(new URL("../src/utils/interactionFrameTimer.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 } }).outputText;
const { InteractionFrameTimer } = await import("data:text/javascript;base64," + Buffer.from(compiled).toString("base64"));
function setup() {
  const updates = [], completed = [];
  const timer = new InteractionFrameTimer({ onStats: s => updates.push(s), onComplete: s => completed.push(s) });
  return { timer, updates, completed };
}
{
  const { timer, updates, completed } = setup();
  timer.recordRender(); // Outside operation: excluded.
  timer.noteInput("rotate_or_pan", 1000);
  for (let i=0; i<100; i++) timer.recordRender();
  timer.poll(2000);
  assert.equal(updates.at(-1).renderCount, 100);
  assert.equal(updates.at(-1).averageMs, 10);
  timer.endOperation(3000);
  assert.equal(completed[0].totalMs, 2000);
  assert.equal(completed[0].renderCount, 100);
  assert.equal(completed[0].averageMs, 20);
  timer.recordRender(); timer.poll(5000);
  assert.equal(completed.length, 1);
  timer.noteInput("rotate_or_pan", 6000);
  assert.equal(updates.at(-1).renderCount, 0);
  timer.recordRender(); timer.endOperation(6020);
  assert.equal(completed[1].averageMs, 20);
}
{
  const { timer, completed } = setup();
  timer.noteInput("zoom", 1000);
  timer.recordRender(); timer.noteInput("zoom", 1100); timer.recordRender();
  timer.poll(1299); assert.equal(completed.length, 0);
  timer.poll(1400); // Delayed observation must not extend the window past 1300.
  assert.equal(completed[0].totalMs, 300);
  assert.equal(completed[0].renderCount, 2);
  assert.equal(completed[0].averageMs, 150);
}
{
  const { timer, completed } = setup();
  timer.noteInput("zoom", 1000); timer.recordRender();
  timer.noteInput("zoom", 2000); // No poll between distinct bursts.
  assert.equal(completed[0].totalMs, 200);
  timer.recordRender(); timer.noteInput("rotate_or_pan", 2050);
  assert.equal(completed[1].averageMs, 50);
  timer.endOperation(2100);
  assert.equal(completed[2].averageMs, null); // No division by zero.
}
{
  const { timer, completed } = setup();
  timer.noteInput("rotate_or_pan", 0); timer.recordRender();
  timer.dispose(); timer.poll(10000); timer.endOperation(10000);
  assert.equal(completed.length, 0);
}
console.log("Duration/render-count tests passed: 2000ms / 100 = 20ms, live updates, reset, zoom boundaries, zero count, disposal");
