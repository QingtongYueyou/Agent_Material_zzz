/**
 * Call immediately after renderer.render(). Observe completion asynchronously,
 * without blocking rendering with gl.finish(). Detection includes timer delay.
 */
export function observeGpuCompletion(
  gl: WebGL2RenderingContext,
  onComplete: (observedAt: number) => void,
  onFailure: () => void,
): () => void {
  const sync = gl.isContextLost() ? null : gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
  if (!sync) {
    onFailure();
    return () => undefined;
  }
  let timer: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;
  const deadline = performance.now() + 10_000;
  const cancel = () => {
    if (disposed) return;
    disposed = true;
    clearTimeout(timer);
    gl.deleteSync(sync);
  };
  const poll = () => {
    if (disposed) return;
    if (gl.isContextLost()) {
      cancel();
      onFailure();
      return;
    }
    const status = gl.clientWaitSync(sync, 0, 0);
    const observedAt = performance.now();
    if (status === gl.ALREADY_SIGNALED || status === gl.CONDITION_SATISFIED) {
      cancel();
      onComplete(observedAt);
    } else if (status === gl.WAIT_FAILED || observedAt >= deadline) {
      cancel();
      onFailure();
    } else {
      timer = setTimeout(poll, 0);
    }
  };
  gl.flush();
  // Yield to the browser before testing the fence; no busy waiting.
  timer = setTimeout(poll, 0);
  return cancel;
}

/**
 * Approximate a browser rendering opportunity after the caller's work.
 * rAF runs before paint; the following task lets that rendering step proceed.
 * Browsers may skip painting; this does not confirm compositor/display completion.
 */
export function observeNextPaint(onObserved: (observedAt: number) => void): () => void {
  let disposed = false;
  let timerId: number | null = null;
  const rafId = window.requestAnimationFrame(() => {
    if (disposed) return;
    timerId = window.setTimeout(() => {
      if (disposed) return;
      disposed = true;
      onObserved(performance.now());
    }, 0);
  });

  return () => {
    if (disposed) return;
    disposed = true;
    window.cancelAnimationFrame(rafId);
    if (timerId !== null) window.clearTimeout(timerId);
  };
}
