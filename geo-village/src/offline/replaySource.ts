// A recorded live run (`tools/probe-api.mjs --record`) played back as a VillageSource, without a server.
// It looks like LiveSource to the rest of the app: scenario, status, snapshot, connection "live", then admitted events
// in stream order, with the recorded gaps between frames (divided by `speed`, capped at `maxGapMs`).
//
// Story pauses: a `run_status` "paused" without `pause_reason` is a pause after an episode (`pause_after`). Live, the
// run waits there until the viewer resumes; so does the replay. On `resume()` it skips the rest of the recorded paused
// stretch (the following `run_status` frames still "paused", whose timing was the recorder's auto-resume) and the
// first frame after it comes at once. Only `setTimeout` drives playback, so it is deterministic under fake timers.

import type { ActionOutcome, Money, Recording, RunStatus, RunStatusEvent, SimEvent, SourceEvents, VillageSource } from "../core/types";
import { EventAdmission } from "../state/eventAdmission";
import type { DisplayModel } from "../village/model";
import { buildLocalClearingEvent, buildLocalPaymentEvent, buildLocalTrustlineEvent } from "./localSandbox";

export interface ReplaySourceOptions {
  recording: Recording;
  /** Playback speed; gaps are divided by it. Default 1. */
  speed?: number;
  /** Longest wait between two frames, in ms, after `speed`. Default 2500 (one tick of the live run). */
  maxGapMs?: number;
  /** Optional model reader so visitor manual actions (`/actions/*` stand-in) route over live graph truth. */
  getModel?: () => DisplayModel;
}

type Frame = Recording["frames"][number];
type Listener = (...args: unknown[]) => void;

function isStoryPause(frame: Frame): boolean {
  const e = frame.event;
  return e.type === "run_status" && e.state === "paused" && !e.pause_reason;
}

function isPausedStatus(frame: Frame): boolean {
  return frame.event.type === "run_status" && frame.event.state === "paused";
}

export class ReplaySource implements VillageSource {
  private readonly recording: Recording;
  private speed: number;
  private readonly maxGapMs: number;
  private readonly getModel?: () => DisplayModel;
  private readonly listeners = new Map<keyof SourceEvents, Set<Listener>>();
  private localSeq = 900_000;

  private admission: EventAdmission | null = null;
  private next = 0; // index of the next frame to emit
  private timer: ReturnType<typeof setTimeout> | null = null;
  private started = false;
  private userPaused = false;
  private storyPaused = false;
  /** The next frame is emitted at once (start of a resumed stretch). */
  private noGap = false;
  private finished = false;
  private disposed = false;
  private lastStatus: RunStatus | RunStatusEvent;

  constructor(opts: ReplaySourceOptions) {
    this.recording = opts.recording;
    this.speed = opts.speed !== undefined && opts.speed > 0 ? opts.speed : 1;
    this.maxGapMs = opts.maxGapMs !== undefined && opts.maxGapMs >= 0 ? opts.maxGapMs : 2500;
    this.getModel = opts.getModel;
    this.lastStatus = this.initialStatus();
  }

  setSpeed(speed: number): void {
    if (!(speed > 0) || this.disposed) return;
    this.speed = speed;
    if (this.timer !== null) this.schedule();
  }

  get runId(): string | null {
    return this.started ? this.recording.run_id : null;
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

  async start(): Promise<void> {
    if (this.started || this.disposed) return;
    this.started = true;
    this.begin();
  }

  /** Stops emitting until `resume()`. */
  async pause(): Promise<void> {
    if (!this.started || this.disposed || this.finished || this.userPaused) return;
    this.userPaused = true;
    this.clearTimer();
    this.emitStatus("paused");
  }

  /** Continues after `pause()` or after a story pause (skipping the recorded paused stretch). */
  async resume(): Promise<void> {
    if (!this.started || this.disposed || this.finished) return;
    if (!this.userPaused && !this.storyPaused) return;
    if (this.storyPaused) {
      while (this.next < this.recording.frames.length && isPausedStatus(this.recording.frames[this.next])) this.next++;
      this.noGap = true;
    }
    const wasUserPaused = this.userPaused && !this.storyPaused;
    this.userPaused = false;
    this.storyPaused = false;
    // After a story pause the recording itself says "running" next; after a user pause nothing would.
    if (wasUserPaused) this.emitStatus("running");
    this.schedule();
  }

  /** Starts over from the first frame: scenario, status and snapshot again, then the frames. */
  async restart(): Promise<void> {
    if (this.disposed) return;
    this.clearTimer();
    this.started = true;
    this.begin();
  }

  /** Simulate a manual payment locally on the current graph so standalone demos are interactive without a backend. */
  async sendPayment(fromPid: string, toPid: string, amount: Money): Promise<ActionOutcome> {
    if (!this.getModel || this.disposed) return { ok: false };
    const ev = buildLocalPaymentEvent(
      this.getModel(),
      this.recording.run_id,
      ++this.localSeq,
      this.recording.equivalent,
      fromPid,
      toPid,
      amount,
    );
    this.injectLocalEvent(ev);
    if (ev.type === "tx.failed") return { ok: false, errorCode: ev.error.code };
    return { ok: true, hops: ev.edges?.length ?? 1 };
  }

  async setTrustline(fromPid: string, toPid: string, limit: Money): Promise<ActionOutcome> {
    if (!this.getModel || this.disposed) return { ok: false };
    const ev = buildLocalTrustlineEvent(
      this.getModel(),
      this.recording.run_id,
      ++this.localSeq,
      this.recording.equivalent,
      fromPid,
      toPid,
      limit,
    );
    this.injectLocalEvent(ev);
    return { ok: true };
  }

  async triggerClearing(): Promise<ActionOutcome> {
    if (!this.getModel || this.disposed) return { ok: false };
    const ev = buildLocalClearingEvent(this.getModel(), this.recording.run_id, ++this.localSeq, this.recording.equivalent);
    if (!ev) return { ok: false, errorCode: "NO_CYCLE" };
    this.injectLocalEvent(ev);
    return { ok: true, clearedAmount: ev.cleared_amount ?? undefined };
  }

  private injectLocalEvent(ev: SimEvent): void {
    const verdict = this.admission?.admit(ev, ev.event_id);
    if (verdict?.status === "accepted") this.emit("event", verdict.event);
  }

  dispose(): void {
    this.disposed = true;
    this.clearTimer();
    this.listeners.clear();
  }

  private initialStatus(): RunStatus | RunStatusEvent {
    const first = this.recording.frames.find((f) => f.event.type === "run_status");
    if (first && first.event.type === "run_status") return first.event;
    return { run_id: this.recording.run_id, scenario_id: this.recording.scenario_id, state: "running" };
  }

  private begin(): void {
    this.next = 0;
    this.userPaused = false;
    this.storyPaused = false;
    this.noGap = false;
    this.finished = false;
    this.admission = new EventAdmission({ runId: this.recording.run_id, equivalent: this.recording.equivalent });
    this.lastStatus = this.initialStatus();
    this.emit("scenario", this.recording.scenario);
    this.emit("status", this.lastStatus);
    this.emit("snapshot", this.recording.snapshot, this.recording.run_id);
    this.emit("connection", "live");
    this.schedule();
  }

  private schedule(): void {
    this.clearTimer();
    if (this.disposed || this.userPaused || this.storyPaused || this.finished) return;
    const frames = this.recording.frames;
    if (this.next >= frames.length) {
      this.finished = true;
      this.emit("connection", "offline", "end of recording");
      return;
    }
    const prevT = this.next === 0 ? 0 : frames[this.next - 1].t_ms;
    const gap = this.noGap ? 0 : Math.min(Math.max(0, frames[this.next].t_ms - prevT) / this.speed, this.maxGapMs);
    this.noGap = false;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.emitNext();
    }, gap);
  }

  private emitNext(): void {
    const frame = this.recording.frames[this.next++];
    const verdict = this.admission?.admit(frame.event, frame.id);
    if (verdict?.status === "accepted") {
      const event = verdict.event;
      this.emit("event", event);
      if (event.type === "run_status") {
        this.lastStatus = event;
        this.emit("status", event);
      }
    }
    if (isStoryPause(frame)) {
      this.storyPaused = true;
      return;
    }
    this.schedule();
  }

  /** The status a live run would report after the viewer's own pause/resume (no `pause_reason`, as on the wire). */
  private emitStatus(state: "paused" | "running"): void {
    const last = this.lastStatus;
    this.lastStatus = {
      run_id: last.run_id,
      scenario_id: last.scenario_id,
      state,
      sim_time_ms: last.sim_time_ms ?? null,
      intensity_percent: last.intensity_percent ?? null,
      pause_reason: null,
    };
    this.emit("status", this.lastStatus);
  }

  private clearTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  private emit<K extends keyof SourceEvents>(name: K, ...args: Parameters<SourceEvents[K]>): void {
    if (this.disposed) return;
    const set = this.listeners.get(name);
    if (!set) return;
    for (const fn of [...set]) {
      try {
        fn(...args);
      } catch (err) {
        console.error(`[replaySource] "${name}" listener failed`, err);
      }
    }
  }
}
