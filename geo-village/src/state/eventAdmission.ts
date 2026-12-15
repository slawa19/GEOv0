// Admission of SSE events, the rules of simulator-ui/v2 `realEventPipeline.ts` (createRealEventReplayOwner) and
// `normalizeSimulatorEvent.ts`, reduced to what the village needs. Pure: no I/O, no timers.
//
// An event is admitted when, in this order:
//   1. it is JSON with the envelope `{type, event_id, ts}` and a known `type` (unknown types are dropped, not thrown);
//   2. the frame's `id:` (when the frame has one) equals `event_id`;
//   3. it passes a light shape check of its type;
//   4. it belongs to this run: `event_id` is `evt_<runId>_<seq>` (a `run_status` must also name the run in `run_id`;
//      the server's rare fallback status `evt_init_<hex>` is accepted on `run_id` alone);
//   5. a typed event's `equivalent` is this connection's equivalent (case-insensitive);
//   6. its `event_id` was not admitted before (bounded memory of ids).
// The cursor (what to send as `Last-Event-ID`) is the admitted id with the highest `<seq>`; it never moves back, and
// an id without a numeric `<seq>` never moves it.

import type { RunState, SimEvent } from "../core/types";

export type DropReason =
  | "not_json"
  | "malformed"
  | "unknown_type"
  | "frame_id_mismatch"
  | "foreign_run"
  | "equivalent_mismatch";

export type Admission =
  | { status: "accepted"; event: SimEvent }
  | { status: "duplicate"; eventId: string }
  | { status: "dropped"; reason: DropReason; type?: string };

export const DEFAULT_MAX_REMEMBERED_IDS = 5000;

const RUN_STATES: ReadonlySet<string> = new Set<RunState>(["idle", "running", "paused", "stopping", "stopped", "error"]);
const KNOWN_TYPES: ReadonlySet<string> = new Set<SimEvent["type"]>([
  "tx.updated",
  "tx.failed",
  "clearing.done",
  "topology.changed",
  "run_status",
]);

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

const isStr = (v: unknown): v is string => typeof v === "string" && v.length > 0;
const isOptArray = (v: unknown) => v === undefined || v === null || Array.isArray(v);

export function sameEquivalent(a: string, b: string): boolean {
  return a.trim().toUpperCase() === b.trim().toUpperCase();
}

/** `<seq>` of `evt_<runId>_<seq>`, or null when the id is not of that run or has no numeric sequence. */
export function eventSeq(eventId: string | null | undefined, runId: string): bigint | null {
  if (!eventId) return null;
  const prefix = `evt_${runId}_`;
  if (!eventId.startsWith(prefix)) return null;
  const raw = eventId.slice(prefix.length);
  return /^\d+$/.test(raw) ? BigInt(raw) : null;
}

/** Light per-type shape check (the fields the village reads). Never throws. */
export function checkShape(raw: Record<string, unknown>): boolean {
  switch (raw.type) {
    case "run_status":
      return isStr(raw.run_id) && isStr(raw.scenario_id) && typeof raw.state === "string" && RUN_STATES.has(raw.state);
    case "tx.updated":
      return isStr(raw.equivalent) && isOptArray(raw.edges) && isOptArray(raw.node_patch) && isOptArray(raw.edge_patch);
    case "tx.failed":
      return isStr(raw.equivalent) && isRecord(raw.error) && isStr(raw.error.code);
    case "clearing.done":
      return (
        isStr(raw.equivalent) &&
        isStr(raw.plan_id) &&
        isOptArray(raw.cycle_edges) &&
        isOptArray(raw.node_patch) &&
        isOptArray(raw.edge_patch)
      );
    case "topology.changed": {
      const p = raw.payload;
      return (
        isStr(raw.equivalent) &&
        isRecord(p) &&
        ["added_nodes", "removed_nodes", "frozen_nodes", "added_edges", "removed_edges", "frozen_edges"].every((k) =>
          Array.isArray(p[k]),
        ) &&
        isOptArray(p.node_patch) &&
        isOptArray(p.edge_patch)
      );
    }
    default:
      return false;
  }
}

export interface EventAdmissionOptions {
  runId: string;
  equivalent: string;
  /** A cursor to resume from (e.g. a previous connection's). */
  cursor?: string | null;
  maxIds?: number;
}

export class EventAdmission {
  readonly runId: string;
  readonly equivalent: string;
  private _cursor: string | null;
  private readonly seen = new Set<string>(); // insertion-ordered: the oldest id is forgotten first
  private readonly maxIds: number;

  constructor(opts: EventAdmissionOptions) {
    this.runId = opts.runId;
    this.equivalent = opts.equivalent;
    this._cursor = opts.cursor ?? null;
    this.maxIds = Math.max(1, opts.maxIds ?? DEFAULT_MAX_REMEMBERED_IDS);
  }

  /** The `Last-Event-ID` to reconnect with, or null. */
  get cursor(): string | null {
    return this._cursor;
  }

  /** 410 (the server lost the cursor): reconnect without one. Remembered ids stay, so a replay is still deduplicated. */
  clearCursor(): void {
    this._cursor = null;
  }

  /** Admit one SSE frame (its `data` is the event JSON). */
  admitFrame(frame: { id: string | null; data: string }): Admission {
    let raw: unknown;
    try {
      raw = JSON.parse(frame.data);
    } catch {
      return { status: "dropped", reason: "not_json" };
    }
    return this.admit(raw, frame.id);
  }

  /** Admit one parsed event; `frameId` is the frame's `id:` (null when the frame had none). */
  admit(raw: unknown, frameId: string | null = null): Admission {
    if (!isRecord(raw) || !isStr(raw.type) || !isStr(raw.event_id) || typeof raw.ts !== "string") {
      return { status: "dropped", reason: "malformed" };
    }
    const type = raw.type;
    const eventId = raw.event_id;
    if (!KNOWN_TYPES.has(type)) return { status: "dropped", reason: "unknown_type", type };
    if (frameId !== null && frameId !== eventId) return { status: "dropped", reason: "frame_id_mismatch", type };
    if (!checkShape(raw)) return { status: "dropped", reason: "malformed", type };

    const ofThisRun = eventId.startsWith(`evt_${this.runId}_`);
    if (type === "run_status") {
      if (raw.run_id !== this.runId || !(ofThisRun || eventId.startsWith("evt_init_"))) {
        return { status: "dropped", reason: "foreign_run", type };
      }
    } else {
      if (!ofThisRun) return { status: "dropped", reason: "foreign_run", type };
      if (!sameEquivalent(raw.equivalent as string, this.equivalent)) {
        return { status: "dropped", reason: "equivalent_mismatch", type };
      }
    }

    if (this.seen.has(eventId)) return { status: "duplicate", eventId };
    this.seen.add(eventId);
    if (this.seen.size > this.maxIds) {
      const oldest = this.seen.values().next().value;
      if (oldest !== undefined) this.seen.delete(oldest);
    }

    const seq = eventSeq(eventId, this.runId);
    const current = eventSeq(this._cursor, this.runId);
    if (seq !== null && (current === null || seq > current)) this._cursor = eventId;

    return { status: "accepted", event: raw as unknown as SimEvent };
  }
}
