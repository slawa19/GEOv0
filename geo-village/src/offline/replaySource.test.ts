import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Recording, SimEvent } from "../core/types";
import { ReplaySource } from "./replaySource";

const RUN = "run_test";
const ts = "2026-12-02T18:00:00.000000Z";
const id = (seq: number) => `evt_${RUN}_${String(seq).padStart(6, "0")}`;

function status(seq: number, state: "running" | "paused", pause_reason: string | null = null): SimEvent {
  return { event_id: id(seq), ts, type: "run_status", run_id: RUN, scenario_id: "story", state, pause_reason };
}
function tx(seq: number): SimEvent {
  return { event_id: id(seq), ts, type: "tx.updated", equivalent: "UAH", from: "a", to: "b", amount: "1.00" };
}

const frames: Recording["frames"] = [
  { t_ms: 0, id: id(1), event: status(1, "running") },
  { t_ms: 1000, id: id(2), event: tx(2) },
  { t_ms: 2000, id: id(3), event: status(3, "paused") }, // story pause: waits for resume()
  { t_ms: 3500, id: id(4), event: status(4, "paused") }, // recorded paused stretch: skipped
  { t_ms: 4000, id: id(5), event: status(5, "running") },
  { t_ms: 5000, id: id(6), event: tx(6) },
];

const recording: Recording = {
  recorded_at: ts,
  scenario_id: "story",
  equivalent: "UAH",
  run_id: RUN,
  scenario: { scenario_id: "story", episodes: [] },
  snapshot: { equivalent: "UAH", generated_at: ts, nodes: [{ id: `${RUN}:p1` }], links: [] },
  frames,
};

function record(src: ReplaySource) {
  const log: string[] = [];
  src.on("scenario", (s) => log.push(`scenario:${s.scenario_id}`));
  src.on("status", (s) => log.push(`status:${s.state}`));
  src.on("snapshot", (_s, runId) => log.push(`snapshot:${runId}`));
  src.on("connection", (c) => log.push(`connection:${c}`));
  src.on("event", (e) => log.push(`event:${e.event_id.slice(-1)}`));
  return log;
}
const events = (log: string[]) => log.filter((l) => l.startsWith("event:"));

describe("ReplaySource", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("emits scenario, status and snapshot before any event, then frames at their recorded gaps", async () => {
    const src = new ReplaySource({ recording });
    const log = record(src);
    expect(src.runId).toBeNull();
    await src.start();
    expect(src.runId).toBe(RUN);
    expect(log).toEqual(["scenario:story", "status:running", "snapshot:run_test", "connection:live"]);

    vi.advanceTimersByTime(0);
    expect(events(log)).toEqual(["event:1"]);
    vi.advanceTimersByTime(999);
    expect(events(log)).toEqual(["event:1"]);
    vi.advanceTimersByTime(1);
    expect(events(log)).toEqual(["event:1", "event:2"]);
  });

  it("stops at a story pause until resume(), then skips the recorded paused stretch", async () => {
    const src = new ReplaySource({ recording });
    const log = record(src);
    await src.start();
    vi.advanceTimersByTime(2000);
    expect(events(log)).toEqual(["event:1", "event:2", "event:3"]);
    expect(log.at(-1)).toBe("status:paused");

    vi.advanceTimersByTime(60_000);
    expect(events(log)).toEqual(["event:1", "event:2", "event:3"]);

    await src.resume();
    vi.advanceTimersByTime(0); // the first frame after the stretch comes at once
    expect(events(log)).toEqual(["event:1", "event:2", "event:3", "event:5"]);
    vi.advanceTimersByTime(1000);
    expect(events(log)).toEqual(["event:1", "event:2", "event:3", "event:5", "event:6"]);
    vi.advanceTimersByTime(0);
    expect(log.at(-1)).toBe("connection:offline");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("pause() holds playback until resume()", async () => {
    const src = new ReplaySource({ recording });
    const log = record(src);
    await src.start();
    vi.advanceTimersByTime(0);
    await src.pause();
    expect(log.at(-1)).toBe("status:paused");
    vi.advanceTimersByTime(10_000);
    expect(events(log)).toEqual(["event:1"]);
    await src.resume();
    expect(log.at(-1)).toBe("status:running");
    vi.advanceTimersByTime(1000);
    expect(events(log)).toEqual(["event:1", "event:2"]);
  });

  it("restart() starts over: snapshot again, events again from the first frame", async () => {
    const src = new ReplaySource({ recording });
    const log = record(src);
    await src.start();
    vi.advanceTimersByTime(1000);
    log.length = 0;

    await src.restart();
    expect(log).toEqual(["scenario:story", "status:running", "snapshot:run_test", "connection:live"]);
    vi.advanceTimersByTime(1000);
    expect(events(log)).toEqual(["event:1", "event:2"]); // not dropped as duplicates of the first pass
  });

  it("divides gaps by speed and caps them at maxGapMs", async () => {
    const src = new ReplaySource({
      recording: { ...recording, frames: [frames[0], { ...frames[1], t_ms: 9000 }] },
      speed: 2,
      maxGapMs: 3000,
    });
    const log = record(src);
    await src.start();
    vi.advanceTimersByTime(0);
    vi.advanceTimersByTime(2999); // 9000 / 2 = 4500, capped to 3000
    expect(events(log)).toEqual(["event:1"]);
    vi.advanceTimersByTime(1);
    expect(events(log)).toEqual(["event:1", "event:2"]);
  });

  it("dispose() leaves no timer and emits nothing more", async () => {
    const src = new ReplaySource({ recording });
    const log = record(src);
    await src.start();
    src.dispose();
    vi.advanceTimersByTime(10_000);
    expect(events(log)).toEqual([]);
    expect(vi.getTimerCount()).toBe(0);
  });
});
