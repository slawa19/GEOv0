import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { Recording } from "../core/types";
import { EventAdmission, eventSeq } from "./eventAdmission";

const RUN = "run_20261202_180249_130b0111";
const id = (seq: number, run = RUN) => `evt_${run}_${String(seq).padStart(6, "0")}`;
const ts = "2026-12-02T18:02:49.089607Z";

function tx(seq: number, extra: Record<string, unknown> = {}) {
  return { event_id: id(seq), ts, type: "tx.updated", equivalent: "UAH", from: `${RUN}:p1`, to: `${RUN}:p7`, amount: "40.00", ...extra };
}
function status(seq: number, extra: Record<string, unknown> = {}) {
  return { event_id: id(seq), ts, type: "run_status", run_id: RUN, scenario_id: "community-story-10", state: "running", ...extra };
}
const frame = (event: Record<string, unknown>, frameId: string | null = event.event_id as string) => ({
  id: frameId,
  data: JSON.stringify(event),
});

describe("EventAdmission", () => {
  it("admits an event of this run and equivalent and moves the cursor to it", () => {
    const a = new EventAdmission({ runId: RUN, equivalent: "UAH" });
    const r = a.admitFrame(frame(tx(5)));
    expect(r.status).toBe("accepted");
    expect(a.cursor).toBe(id(5));
  });

  it("drops a duplicate by event_id", () => {
    const a = new EventAdmission({ runId: RUN, equivalent: "UAH" });
    expect(a.admitFrame(frame(tx(5))).status).toBe("accepted");
    expect(a.admitFrame(frame(tx(5)))).toEqual({ status: "duplicate", eventId: id(5) });
  });

  it("forgets the oldest ids beyond its bound", () => {
    const a = new EventAdmission({ runId: RUN, equivalent: "UAH", maxIds: 2 });
    for (const s of [1, 2, 3]) a.admit(tx(s));
    expect(a.admit(tx(1)).status).toBe("accepted"); // forgotten
    expect(a.admit(tx(3)).status).toBe("duplicate");
  });

  it("drops events of another run", () => {
    const a = new EventAdmission({ runId: RUN, equivalent: "UAH" });
    const other = "run_other";
    expect(a.admit(tx(1, { event_id: id(1, other) }))).toMatchObject({ status: "dropped", reason: "foreign_run" });
    expect(a.admit(status(2, { run_id: other }))).toMatchObject({ status: "dropped", reason: "foreign_run" });
    expect(a.admit(status(3, { event_id: id(3, other) }))).toMatchObject({ status: "dropped", reason: "foreign_run" });
    expect(a.cursor).toBeNull();
  });

  it("drops a typed event of another equivalent, comparing without case", () => {
    const a = new EventAdmission({ runId: RUN, equivalent: "UAH" });
    expect(a.admit(tx(1, { equivalent: "EUR" }))).toMatchObject({ status: "dropped", reason: "equivalent_mismatch" });
    expect(a.admit(tx(2, { equivalent: "uah" })).status).toBe("accepted");
    // run_status carries no equivalent and is not checked for one
    expect(a.admit(status(3)).status).toBe("accepted");
  });

  it("drops a frame whose id differs from event_id, and accepts a frame without id", () => {
    const a = new EventAdmission({ runId: RUN, equivalent: "UAH" });
    expect(a.admitFrame(frame(tx(1), id(2)))).toMatchObject({ status: "dropped", reason: "frame_id_mismatch" });
    expect(a.admitFrame(frame(tx(1), null)).status).toBe("accepted");
  });

  it("moves the cursor only forward by the numeric sequence", () => {
    const a = new EventAdmission({ runId: RUN, equivalent: "UAH" });
    a.admit(tx(10));
    a.admit(tx(9)); // late but new: admitted, cursor stays
    expect(a.cursor).toBe(id(10));
    a.admit(tx(100)); // "000100" > "000010" numerically
    expect(a.cursor).toBe(id(100));
    // the server's fallback status has no sequence: admitted on run_id, cursor untouched
    expect(a.admit(status(0, { event_id: "evt_init_ab12cd34ef56" })).status).toBe("accepted");
    expect(a.cursor).toBe(id(100));
    a.clearCursor();
    expect(a.cursor).toBeNull();
    expect(a.admit(tx(100)).status).toBe("duplicate"); // ids are remembered across a 410 resync
  });

  it("ignores unknown types and drops malformed events without throwing", () => {
    const a = new EventAdmission({ runId: RUN, equivalent: "UAH" });
    expect(a.admit({ event_id: id(1), ts, type: "clearing.plan", equivalent: "UAH" })).toMatchObject({
      status: "dropped",
      reason: "unknown_type",
    });
    expect(a.admitFrame({ id: null, data: "{not json" })).toMatchObject({ status: "dropped", reason: "not_json" });
    expect(a.admit(null)).toMatchObject({ reason: "malformed" });
    expect(a.admit(status(2, { state: "dancing" }))).toMatchObject({ reason: "malformed" });
    expect(a.admit(tx(3, { edges: "p1->p7" }))).toMatchObject({ reason: "malformed" });
    expect(a.admit({ event_id: id(4), ts, type: "tx.failed", equivalent: "UAH" })).toMatchObject({ reason: "malformed" });
    expect(a.admit({ event_id: id(5), ts, type: "topology.changed", equivalent: "UAH", payload: {} })).toMatchObject({
      reason: "malformed",
    });
    expect(a.cursor).toBeNull();
  });

  it("eventSeq reads <seq> of this run only", () => {
    expect(eventSeq(id(42), RUN)).toBe(42n);
    expect(eventSeq(id(42, "run_x"), RUN)).toBeNull();
    expect(eventSeq("evt_init_abc", RUN)).toBeNull();
    expect(eventSeq(null, RUN)).toBeNull();
  });

  // Counter-check that the shape rules are not stricter than the real wire: every frame of the recorded live run passes.
  const recordingPath = "public/data/recordings/community-story-10.json";
  it.skipIf(!existsSync(recordingPath))("admits every frame of the recorded live run", () => {
    const rec = JSON.parse(readFileSync(recordingPath, "utf8")) as Recording;
    const a = new EventAdmission({ runId: rec.run_id, equivalent: rec.equivalent });
    const verdicts = rec.frames.map((f) => a.admit(f.event, f.id).status);
    expect(rec.frames.length).toBeGreaterThan(0);
    expect(verdicts.every((v) => v === "accepted")).toBe(true);
    expect(a.cursor).toBe(rec.frames[rec.frames.length - 1].event.event_id);
  });
});
