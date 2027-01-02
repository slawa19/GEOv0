// Wire types of the GEO simulator API as the village uses them.
// Source of truth: GEOv0 app/schemas/simulator.py and api/openapi.yaml (checked against a live run 2026-12-02).
// Money is always a decimal string on the wire; never turn it into a float for anything but drawing.

export type Money = string;
export type RunState = "idle" | "running" | "paused" | "stopping" | "stopped" | "error";

export interface GraphNode {
  id: string; // "<run_id>:p<N>" in a run
  name?: string | null;
  type?: string | null; // "person" | "business" | ...
  status?: string | null; // "active" | "suspended" | ...
  links_count?: number | null;
  net_balance?: Money | null;
  net_balance_atoms?: string | null;
  net_sign?: -1 | 0 | 1 | null;
  [extra: string]: unknown;
}

/** A trust line: `source` trusts `target` up to `trust_limit`; `used` is what `target` owes `source`. */
export interface GraphLink {
  source: string;
  target: string;
  trust_limit?: Money | null;
  used?: Money | null;
  available?: Money | null;
  status?: string | null; // "active" | "closed" | ...
  [extra: string]: unknown;
}

export interface GraphSnapshot {
  equivalent: string;
  generated_at: string;
  nodes: GraphNode[];
  links: GraphLink[];
  [extra: string]: unknown;
}

/** Partial node / link updates carried by events: only the keys present overwrite. */
export type NodePatch = Partial<GraphNode> & { id: string };
export type EdgePatch = Partial<GraphLink> & { source: string; target: string };

export interface EdgeRef {
  from: string;
  to: string;
}

interface EventBase {
  event_id: string; // "evt_<run_id>_<seq>"
  ts: string;
}

export interface TxUpdatedEvent extends EventBase {
  type: "tx.updated";
  equivalent: string;
  from?: string | null;
  to?: string | null;
  amount?: Money | null;
  ttl_ms?: number | null;
  intensity_key?: string | null;
  /** The route hop by hop, payer first. */
  edges?: (EdgeRef & { style?: unknown })[] | null;
  node_patch?: NodePatch[] | null;
  edge_patch?: EdgePatch[] | null;
}

export interface TxFailedEvent extends EventBase {
  type: "tx.failed";
  equivalent: string;
  from?: string | null;
  to?: string | null;
  error: { code: string; message: string; at: string };
}

export interface ClearingDoneEvent extends EventBase {
  type: "clearing.done";
  equivalent: string;
  plan_id: string;
  cleared_cycles?: number | null;
  cleared_amount?: Money | null;
  /** Creditor -> debtor edges of every cleared cycle. */
  cycle_edges?: EdgeRef[] | null;
  node_patch?: NodePatch[] | null;
  edge_patch?: EdgePatch[] | null;
}

export interface TopologyEdgeRef {
  from_pid: string;
  to_pid: string;
  equivalent_code: string;
  limit?: Money | null;
}

export interface TopologyChangedEvent extends EventBase {
  type: "topology.changed";
  equivalent: string;
  payload: {
    added_nodes: { pid: string; name?: string | null; type?: string | null }[];
    removed_nodes: string[];
    frozen_nodes: string[];
    added_edges: TopologyEdgeRef[];
    removed_edges: TopologyEdgeRef[];
    frozen_edges: TopologyEdgeRef[];
    node_patch?: NodePatch[] | null;
    edge_patch?: EdgePatch[] | null;
  };
}

export interface RunStatusEvent extends EventBase {
  type: "run_status";
  run_id: string;
  scenario_id: string;
  state: RunState;
  sim_time_ms?: number | null;
  intensity_percent?: number | null;
  pause_reason?: string | null; // "scenario_exhausted" or null (a story pause)
  committed_total?: number | null;
  rejected_total?: number | null;
  [extra: string]: unknown;
}

export type SimEvent = TxUpdatedEvent | TxFailedEvent | ClearingDoneEvent | TopologyChangedEvent | RunStatusEvent;

/** REST `GET /simulator/runs/{id}` (subset). */
export interface RunStatus {
  run_id: string;
  scenario_id: string;
  state: RunState;
  sim_time_ms?: number | null;
  intensity_percent?: number | null;
  pause_reason?: string | null;
  [extra: string]: unknown;
}

export interface LocalizedText {
  ru: string;
  en: string;
}

/** A story step of a scenario (`GET /simulator/scenarios/{id}` -> `episodes[]`). Ids here are template ids (`cs_*`). */
export interface Episode {
  index: number;
  time_ms: number; // scenario time, the run's `sim_time_ms`
  caption: LocalizedText;
  pause_after: boolean;
  kind: "payment" | "clearing" | "stress" | "inject" | "note" | string;
  focus?: { pids?: string[]; edges?: unknown[] } | null;
  anchor?: { event: SimEvent["type"]; from?: string; to?: string; amount?: Money; equivalent?: string; time_ms?: number } | null;
}

export interface ScenarioDetail {
  scenario_id: string;
  name?: string | null;
  description?: LocalizedText | string | null;
  episodes?: Episode[] | null;
  playback?: { tick_seconds?: number; intensity_percent?: number; inject_enabled?: boolean } | null;
  [extra: string]: unknown;
}

/** What `tools/probe-api.mjs --record` writes and the offline replay reads. */
export interface Recording {
  recorded_at: string;
  scenario_id: string;
  equivalent: string;
  run_id: string;
  scenario: ScenarioDetail;
  snapshot: GraphSnapshot;
  frames: { t_ms: number; id: string | null; event: SimEvent }[];
}

/** Where the village gets its data from: a live run or a recording. Both look the same to the rest of the app. */
export type ConnectionState = "connecting" | "live" | "reconnecting" | "offline" | "error";

export interface SourceEvents {
  scenario: (detail: ScenarioDetail) => void;
  /** First snapshot, and again after a resync (410): the receiver must rebuild from it. */
  snapshot: (snapshot: GraphSnapshot, runId: string) => void;
  /** Admitted events only: deduplicated by event_id, in stream order, for this run and equivalent. */
  event: (event: SimEvent) => void;
  status: (status: RunStatus | RunStatusEvent) => void;
  connection: (state: ConnectionState, detail?: string) => void;
}

export interface ActionOutcome {
  ok: boolean;
  hops?: number;
  clearedAmount?: string;
  errorCode?: string;
}

export interface VillageSource {
  on<K extends keyof SourceEvents>(name: K, fn: SourceEvents[K]): () => void;
  start(): Promise<void>;
  pause(): Promise<void>;
  resume(): Promise<void>;
  /** Stop this run and start a new one of the same scenario. */
  restart(): Promise<void>;
  dispose(): void;
  readonly runId: string | null;
  /** Manual visitor actions (forwarded to `/actions/*` in live mode, or simulated locally in replay/demo mode). */
  sendPayment?(fromPid: string, toPid: string, amount: Money): Promise<ActionOutcome | void>;
  setTrustline?(fromPid: string, toPid: string, limit: Money, exists: boolean): Promise<ActionOutcome | void>;
  triggerClearing?(): Promise<ActionOutcome | void>;
}
