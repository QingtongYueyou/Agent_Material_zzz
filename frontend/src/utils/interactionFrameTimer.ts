/** 操作总时长 ÷ renderer.render() 实际完成次数，单位 ms/次。 */
export type FrameActivity = "rotate_or_pan" | "zoom";
export type InteractionPhase = "measuring" | "final";

export interface InteractionFrameStats {
  activity: FrameActivity;
  phase: InteractionPhase;
  renderCount: number;
  totalMs: number;
  averageMs: number | null;
}

interface OperationSession {
  activity: FrameActivity;
  renderCount: number;
  startedAt: number;
  lastInputAt: number;
}

export interface InteractionFrameTimerCallbacks {
  onStats: (stats: InteractionFrameStats) => void;
  onComplete: (stats: InteractionFrameStats) => void;
}

/** 没有原生 wheel-end 事件，以 200ms 无滚轮输入确认本次操作结束。 */
export const ZOOM_QUIET_WINDOW_MS = 200;

export class InteractionFrameTimer {
  private active: OperationSession | null = null;
  private lastStatsAt = 0;

  constructor(private callbacks: InteractionFrameTimerCallbacks) {}

  noteInput(activity: FrameActivity, now: number) {
    this.closeExpiredZoom(now);
    if (this.active?.activity !== activity) {
      this.endOperation(now);
      this.active = { activity, renderCount: 0, startedAt: now, lastInputAt: now };
      this.lastStatsAt = now;
      this.callbacks.onStats(this.buildStats(now, "measuring"));
    } else {
      this.active.lastInputAt = now;
    }
  }

  /** 每次 renderer.render() 成功返回后调用一次；操作之外不计数。 */
  recordRender() {
    if (this.active) this.active.renderCount += 1;
  }

  get measuring() { return this.active !== null; }

  poll(now: number) {
    this.closeExpiredZoom(now);
    if (this.active && now - this.lastStatsAt >= 250) {
      this.lastStatsAt = now;
      this.callbacks.onStats(this.buildStats(now, "measuring"));
    }
  }

  endOperation(now: number) {
    if (!this.active) return;
    const stats = this.buildStats(now, "final");
    this.active = null;
    this.callbacks.onComplete(stats);
    this.callbacks.onStats(stats);
  }

  dispose() { this.active = null; }

  private closeExpiredZoom(now: number) {
    if (this.active?.activity === "zoom"
      && now - this.active.lastInputAt >= ZOOM_QUIET_WINDOW_MS) {
      this.endOperation(this.active.lastInputAt + ZOOM_QUIET_WINDOW_MS);
    }
  }

  private buildStats(now: number, phase: InteractionPhase): InteractionFrameStats {
    const session = this.active!;
    const totalMs = Math.max(0, now - session.startedAt);
    return {
      activity: session.activity,
      phase,
      renderCount: session.renderCount,
      totalMs,
      averageMs: session.renderCount ? totalMs / session.renderCount : null,
    };
  }
}
