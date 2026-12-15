// A live run of the GEO simulator as a VillageSource, on the principle of simulator-ui/v2 Real Mode
// (`useSimulatorRealMode.ts`: startRun, runSseLoop, replay-gap recovery): snapshot first, then the SSE stream on top.
//
// 410 recovery (lossless): when the server no longer holds our `Last-Event-ID`, we open a fresh cursorless SSE stream,
// buffer up to `MAX_RESYNC_BUFFER` frames starting from the bootstrap `run_status`, fetch a fresh snapshot while keeping
// the stream open, emit the snapshot, and replay the buffered frames through `EventAdmission` so no event in the
// snapshot-to-stream window can be missed.

import { isApiError } from "../api/http";
import { SimulatorApi } from "../api/simulatorApi";
import { connectSse, type SseEnd, type SseFrame } from "../api/sse";
import type { Money, RunStatus, SourceEvents, VillageSource } from "../core/types";
import { EventAdmission } from "../state/eventAdmission";

export interface LiveSourceOptions {
  /** API base; default `/api/v1` (the Vite dev server proxies it to the backend). */
  apiBase?: string;
  scenarioId: string;
  /** Default "UAH". */
  equivalent?: string;
  /** Sent on start only when given; the story scenario must start without it (the scenario's own 0). */
  intensityPercent?: number;
}

export const BACKOFF_STEPS_MS = [1000, 2000, 5000, 10000, 20000] as const;
export const PROVEN_CONNECTION_MS = 20_000;
export const MAX_RESYNC_BUFFER = 512;

/** Delay before reconnect attempt `attempt` (0-based): the ladder step ±10% jitter. */
export function backoffDelay(attempt: number, random: () => number = Math.random): number {
  const base = BACKOFF_STEPS_MS[Math.min(Math.max(0, attempt), BACKOFF_STEPS_MS.length - 1)];
  return Math.round(base * (1 + 0.2 * (random() - 0.5)));
}

const TERMINAL_STATES: ReadonlySet<string> = new Set(["stopped", "error"]);

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done, { once: true });
  });
}

function describe(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function describeEnd(end: SseEnd): string {
  switch (end.kind) {
    case "http-error":
      return `stream refused: HTTP ${end.status}`;
    case "network-error":
      return `stream failed: ${end.message}`;
    case "idle-timeout":
      return "stream silent too long";
    default:
      return "stream ended";
  }
}

type Emit = <K extends keyof SourceEvents>(name: K, ...args: Parameters<SourceEvents[K]>) => void;
type Listener = (...args: unknown[]) => void;

export class LiveSource implements VillageSource {
  private readonly api: SimulatorApi;
  private readonly scenarioId: string;
  private readonly equivalent: string;
  private readonly intensityPercent: number | undefined;
  private readonly listeners = new Map<keyof SourceEvents, Set<Listener>>();
  private ctrl: AbortController | null = null;
  private booting: Promise<void> | null = null;
  private _runId: string | null = null;
  private disposed = false;

  constructor(opts: LiveSourceOptions) {
    this.api = new SimulatorApi(opts.apiBase);
    this.scenarioId = opts.scenarioId;
    this.equivalent = opts.equivalent ?? "UAH";
    this.intensityPercent = opts.intensityPercent;
  }

  get runId(): string | null {
    return this._runId;
  }

  on<K extends keyof SourceEvents>(name: K, fn: SourceEvents[K]): () => void {
    let set = this.listeners.get(name);
    if (!set) {
      set = new Set();
      this.listeners.set(name, set);
    }
    const listener = fn as unknown as Listener;
    set.add(listener);
    return () => {
      set.delete(listener);
    };
  }

  start(): Promise<void> {
    if (this.disposed) return Promise.resolve();
    if (!this.booting) this.booting = this.launch(false);
    return this.booting;
  }

  async pause(): Promise<void> {
    await this.control((runId, signal) => this.api.pause(runId, signal));
  }

  async resume(): Promise<void> {
    await this.control((runId, signal) => this.api.resume(runId, signal));
  }

  async sendPayment(fromPid: string, toPid: string, amount: Money): Promise<void> {
    const runId = this._runId;
    const ctrl = this.ctrl;
    if (!runId || !ctrl || this.disposed) throw new Error("Нет активного прогона");
    await this.api.actionPayment(runId, { from_pid: fromPid, to_pid: toPid, equivalent: this.equivalent, amount }, ctrl.signal);
  }

  async setTrustline(fromPid: string, toPid: string, limit: Money, exists: boolean): Promise<void> {
    const runId = this._runId;
    const ctrl = this.ctrl;
    if (!runId || !ctrl || this.disposed) throw new Error("Нет активного прогона");
    if (exists) {
      await this.api.actionTrustlineUpdate(
        runId,
        { from_pid: fromPid, to_pid: toPid, equivalent: this.equivalent, new_limit: limit },
        ctrl.signal,
      );
    } else {
      await this.api.actionTrustlineCreate(
        runId,
        { from_pid: fromPid, to_pid: toPid, equivalent: this.equivalent, limit },
        ctrl.signal,
      );
    }
  }

  async triggerClearing(): Promise<void> {
    const runId = this._runId;
    const ctrl = this.ctrl;
    if (!runId || !ctrl || this.disposed) throw new Error("Нет активного прогона");
    await this.api.actionClearing(runId, this.equivalent, ctrl.signal);
  }

  async restart(): Promise<void> {
    if (this.disposed) return;
    this.ctrl?.abort();
    const previous = this._runId;
    this._runId = null;
    if (previous) {
      try {
        await this.api.stop(previous);
      } catch {
        // Already stopped, gone, or unreachable.
      }
    }
    if (this.disposed) return;
    this.booting = this.launch(true);
    return this.booting;
  }

  dispose(): void {
    this.disposed = true;
    this.ctrl?.abort();
    this.ctrl = null;
    this.listeners.clear();
  }

  private emitterFor(signal: AbortSignal): Emit {
    return (name, ...args) => {
      if (signal.aborted || this.disposed) return;
      const set = this.listeners.get(name);
      if (!set) return;
      for (const fn of [...set]) {
        try {
          fn(...args);
        } catch (err) {
          console.error(`[liveSource] "${name}" listener failed`, err);
        }
      }
    };
  }

  private async control(call: (runId: string, signal: AbortSignal) => Promise<RunStatus>): Promise<void> {
    const runId = this._runId;
    const ctrl = this.ctrl;
    if (!runId || !ctrl || this.disposed) return;
    try {
      const status = await call(runId, ctrl.signal);
      this.emitterFor(ctrl.signal)("status", status);
    } catch (e) {
      if (ctrl.signal.aborted) return;
      throw e;
    }
  }

  private async launch(fresh: boolean): Promise<void> {
    const ctrl = new AbortController();
    this.ctrl = ctrl;
    const emit = this.emitterFor(ctrl.signal);
    try {
      const { runId, admission } = await this.boot(ctrl.signal, emit, fresh);
      void this.streamLoop(ctrl.signal, emit, runId, admission);
    } catch (e) {
      if (ctrl.signal.aborted) return;
      emit("connection", "error", describe(e));
      throw e;
    }
  }

  private async boot(
    signal: AbortSignal,
    emit: Emit,
    fresh: boolean,
  ): Promise<{ runId: string; admission: EventAdmission }> {
    emit("connection", "connecting");
    await this.api.ensureSession(signal);
    const scenario = await this.api.getScenario(this.scenarioId, signal);
    emit("scenario", scenario);

    let runId: string | null = null;
    let status: RunStatus | null = null;
    if (!fresh) {
      const active = await this.api.getActiveRun(signal);
      if (active) {
        try {
          const st = await this.api.getRun(active, signal);
          if (st.scenario_id === this.scenarioId && !TERMINAL_STATES.has(st.state)) {
            runId = active;
            status = st;
          }
        } catch (e) {
          if (!isApiError(e, 404)) throw e;
        }
      }
    }
    if (!runId) {
      try {
        runId = await this.api.startRun(this.scenarioId, this.intensityPercent, signal);
      } catch (e) {
        if (!isApiError(e, 409)) throw e;
        runId = await this.api.getActiveRun(signal);
        if (!runId) throw e;
      }
    }
    this._runId = runId;

    if (!status || status.run_id !== runId) status = await this.api.getRun(runId, signal);
    if (status.scenario_id && status.scenario_id !== this.scenarioId) {
      emit("scenario", await this.api.getScenario(status.scenario_id, signal));
    }
    emit("status", status);

    const admission = new EventAdmission({ runId, equivalent: this.equivalent });
    const snapshot = await this.api.getSnapshot(runId, this.equivalent, signal);
    emit("snapshot", snapshot, runId);
    return { runId, admission };
  }

  private deliverFrame(frame: SseFrame, admission: EventAdmission, emit: Emit): void {
    const verdict = admission.admitFrame(frame);
    if (verdict.status !== "accepted") return;
    emit("event", verdict.event);
    if (verdict.event.type === "run_status") emit("status", verdict.event);
  }

  private async streamLoop(signal: AbortSignal, emit: Emit, runId: string, admission: EventAdmission): Promise<void> {
    let attempt = 0;
    let resync = false;
    while (!signal.aborted) {
      const openedAt = Date.now();
      let delivered = false;
      const attemptCtrl = new AbortController();
      const onOuterAbort = () => attemptCtrl.abort();
      signal.addEventListener("abort", onOuterAbort, { once: true });

      let resyncBuffer: SseFrame[] | null = resync ? [] : null;
      let resyncSnapPromise: Promise<void> | null = null;
      let resyncError: unknown = null;

      const startSnapshotResync = () => {
        if (resyncSnapPromise) return;
        resyncSnapPromise = this.api
          .getSnapshot(runId, this.equivalent, attemptCtrl.signal)
          .then((snapshot) => {
            if (attemptCtrl.signal.aborted || signal.aborted) return;
            delivered = true;
            emit("connection", "live");
            emit("snapshot", snapshot, runId);
            const buffered = resyncBuffer ?? [];
            resyncBuffer = null;
            resync = false;
            for (const f of buffered) this.deliverFrame(f, admission, emit);
          })
          .catch((err: unknown) => {
            resyncError = err;
            attemptCtrl.abort();
          });
      };

      let end: SseEnd;
      try {
        end = await connectSse(this.api.eventsUrl(runId, this.equivalent), {
          lastEventId: admission.cursor,
          signal: attemptCtrl.signal,
          onFrame: (frame) => {
            if (resyncBuffer !== null) {
              if (resyncBuffer.length < MAX_RESYNC_BUFFER) resyncBuffer.push(frame);
              startSnapshotResync();
              return;
            }
            if (!delivered) {
              delivered = true;
              emit("connection", "live");
            }
            this.deliverFrame(frame, admission, emit);
          },
        });
        // If EOF arrived while `getSnapshot` was still resolving, wait for it to finish flushing the buffer!
        if (resyncSnapPromise) await resyncSnapPromise;
      } finally {
        signal.removeEventListener("abort", onOuterAbort);
      }

      if (signal.aborted) return;

      if (resyncError) {
        if (isApiError(resyncError, 404)) return emit("connection", "error", "run not found");
        emit("connection", "reconnecting", `resync failed: ${describe(resyncError)}`);
        await sleep(backoffDelay(attempt++), signal);
        continue;
      }

      if (end.kind === "aborted") return;
      if (delivered && Date.now() - openedAt >= PROVEN_CONNECTION_MS) attempt = 0;

      if (end.kind === "http-error" && end.status === 404) return emit("connection", "error", "run not found");
      if (end.kind === "http-error" && end.status === 410 && admission.cursor !== null) {
        admission.clearCursor();
        resync = true;
        emit("connection", "reconnecting", "cursor expired (410): buffered resync from fresh snapshot");
        continue;
      }

      try {
        const status = await this.api.getRun(runId, signal);
        emit("status", status);
        if (TERMINAL_STATES.has(status.state)) return emit("connection", "offline", `run ${status.state}`);
      } catch (e) {
        if (signal.aborted) return;
        if (isApiError(e, 404)) return emit("connection", "error", "run not found");
      }
      emit("connection", "reconnecting", describeEnd(end));
      await sleep(backoffDelay(attempt++), signal);
    }
  }
}
