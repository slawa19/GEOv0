// Local action simulator for offline replay / standalone Node.js hosted demo mode (when no GEOv0 backend is attached).
// Uses the current graph (`DisplayModel`) to route manual payments along available trust lines, open/update trust
// limits, or clear closed cycles of debt, emitting standard `SimEvent` objects so the village animates them identically
// to live SSE events.

import type {
  ClearingDoneEvent,
  EdgePatch,
  EdgeRef,
  Money,
  NodePatch,
  SimEvent,
  TopologyChangedEvent,
  TxFailedEvent,
  TxUpdatedEvent,
} from "../core/types";
import { DisplayModel, linkKey } from "../village/model";

const toCents = (m: string | null | undefined): number => Math.round(Number(m ?? 0) * 100);
const fromCents = (c: number): Money => (c / 100).toFixed(2);

interface Hop {
  from: string;
  to: string;
  /** Either borrowing against `to -> from` trust line ("issue"), or repaying existing debt on `from -> to` ("repay"). */
  mode: "issue" | "repay";
  linkSource: string;
  linkTarget: string;
}

/** Find shortest multi-hop payment route from `fromPid` to `toPid` with capacity >= `amountCents`. */
export function findPaymentRoute(model: DisplayModel, fromPid: string, toPid: string, amountCents: number): Hop[] | null {
  if (fromPid === toPid || amountCents <= 0) return null;
  if (model.frozen.has(fromPid) || model.frozen.has(toPid)) return null;
  if (!model.nodes.has(fromPid) || !model.nodes.has(toPid)) return null;

  const prev = new Map<string, Hop>();
  const visited = new Set<string>([fromPid]);
  const queue: string[] = [fromPid];

  while (queue.length > 0) {
    const u = queue.shift()!;
    if (u === toPid) {
      const hops: Hop[] = [];
      let cur = toPid;
      while (cur !== fromPid) {
        const h = prev.get(cur)!;
        hops.push(h);
        cur = h.from;
      }
      return hops.reverse();
    }

    for (const l of model.links.values()) {
      if (l.status === "frozen" || l.status === "closed") continue;
      // Option 1: `v` trusts `u` (`source = v, target = u`), so `u` can pay `v` up to `limit - used`
      if (l.target === u && !visited.has(l.source) && !model.frozen.has(l.source)) {
        const avail = toCents(l.available ?? fromCents(Math.max(0, toCents(l.trust_limit) - toCents(l.used))));
        if (avail >= amountCents) {
          visited.add(l.source);
          prev.set(l.source, { from: u, to: l.source, mode: "issue", linkSource: l.source, linkTarget: u });
          queue.push(l.source);
        }
      }
      // Option 2: `u` trusts `v` (`source = u, target = v`) and `v` currently owes `u` >= amount
      if (l.source === u && !visited.has(l.target) && !model.frozen.has(l.target)) {
        const used = toCents(l.used);
        if (used >= amountCents) {
          visited.add(l.target);
          prev.set(l.target, { from: u, to: l.target, mode: "repay", linkSource: u, linkTarget: l.target });
          queue.push(l.target);
        }
      }
    }
  }
  return null;
}

export function buildLocalPaymentEvent(
  model: DisplayModel,
  runId: string,
  seq: number,
  equivalent: string,
  fromPid: string,
  toPid: string,
  amount: Money,
): TxUpdatedEvent | TxFailedEvent {
  const ts = new Date().toISOString();
  const event_id = `evt_${runId}_${String(seq).padStart(6, "0")}`;
  const cents = toCents(amount);
  const hops = findPaymentRoute(model, fromPid, toPid, cents);
  if (!hops) {
    return {
      event_id,
      ts,
      type: "tx.failed",
      equivalent,
      from: fromPid,
      to: toPid,
      error: { code: "ROUTING_NO_ROUTE", message: "Недостаточно лимита доверия на маршруте", at: ts },
    };
  }

  const edge_patch: EdgePatch[] = hops.map((h) => {
    const cur = model.links.get(linkKey(h.linkSource, h.linkTarget))!;
    const limit = toCents(cur.trust_limit);
    const used = toCents(cur.used) + (h.mode === "issue" ? cents : -cents);
    return {
      source: h.linkSource,
      target: h.linkTarget,
      used: fromCents(used),
      available: fromCents(Math.max(0, limit - used)),
    };
  });

  const fromBal = toCents(model.nodes.get(fromPid)?.net_balance) - cents;
  const toBal = toCents(model.nodes.get(toPid)?.net_balance) + cents;
  const node_patch: NodePatch[] = [
    { id: fromPid, net_balance: fromCents(fromBal) },
    { id: toPid, net_balance: fromCents(toBal) },
  ];

  return {
    event_id,
    ts,
    type: "tx.updated",
    equivalent,
    from: fromPid,
    to: toPid,
    amount: fromCents(cents),
    edges: hops.map((h) => ({ from: h.from, to: h.to })),
    node_patch,
    edge_patch,
  };
}

export function buildLocalTrustlineEvent(
  model: DisplayModel,
  runId: string,
  seq: number,
  equivalent: string,
  fromPid: string,
  toPid: string,
  limit: Money,
): TopologyChangedEvent {
  const ts = new Date().toISOString();
  const event_id = `evt_${runId}_${String(seq).padStart(6, "0")}`;
  const limitCents = Math.max(0, toCents(limit));
  const limitFmt = fromCents(limitCents);
  const existing = model.links.get(linkKey(fromPid, toPid));

  if (existing) {
    const usedCents = toCents(existing.used);
    return {
      event_id,
      ts,
      type: "topology.changed",
      equivalent,
      payload: {
        added_nodes: [],
        removed_nodes: [],
        frozen_nodes: [],
        added_edges: [],
        removed_edges: [],
        frozen_edges: [],
        edge_patch: [
          {
            source: fromPid,
            target: toPid,
            trust_limit: limitFmt,
            available: fromCents(Math.max(0, limitCents - usedCents)),
          },
        ],
      },
    };
  }

  return {
    event_id,
    ts,
    type: "topology.changed",
    equivalent,
    payload: {
      added_nodes: [],
      removed_nodes: [],
      frozen_nodes: [],
      added_edges: [{ from_pid: fromPid, to_pid: toPid, equivalent_code: equivalent, limit: limitFmt }],
      removed_edges: [],
      frozen_edges: [],
    },
  };
}

/** Find a directed cycle of positive debts (`creditor -> debtor`, `used > 0`) and build a `clearing.done` event. */
export function buildLocalClearingEvent(
  model: DisplayModel,
  runId: string,
  seq: number,
  equivalent: string,
): ClearingDoneEvent | null {
  // Build adjacency of debt edges: `source` (creditor) -> `target` (debtor) where `used > 0`
  const debtOut = new Map<string, { target: string; usedCents: number }[]>();
  for (const l of model.links.values()) {
    if (l.status === "frozen" || l.status === "closed") continue;
    const u = toCents(l.used);
    if (u > 0 && !model.frozen.has(l.source) && !model.frozen.has(l.target)) {
      const list = debtOut.get(l.source) ?? [];
      list.push({ target: l.target, usedCents: u });
      debtOut.set(l.source, list);
    }
  }

  // Find shortest cycle via BFS from each node
  let bestCycle: EdgeRef[] | null = null;
  for (const start of debtOut.keys()) {
    const prev = new Map<string, string>();
    const q: string[] = [start];
    let closedBy: string | null = null;
    while (q.length > 0 && !closedBy) {
      const u = q.shift()!;
      for (const { target } of debtOut.get(u) ?? []) {
        if (target === start) {
          closedBy = u;
          break;
        }
        if (!prev.has(target)) {
          prev.set(target, u);
          q.push(target);
        }
      }
    }
    if (closedBy) {
      const edges: EdgeRef[] = [{ from: closedBy, to: start }];
      let cur = closedBy;
      while (cur !== start) {
        const p = prev.get(cur)!;
        edges.push({ from: p, to: cur });
        cur = p;
      }
      edges.reverse();
      if (!bestCycle || edges.length < bestCycle.length) bestCycle = edges;
    }
  }

  if (!bestCycle || bestCycle.length < 2) return null;

  let minCents = Infinity;
  for (const e of bestCycle) {
    const l = model.links.get(linkKey(e.from, e.to))!;
    minCents = Math.min(minCents, toCents(l.used));
  }
  if (!(minCents > 0 && Number.isFinite(minCents))) return null;

  const edge_patch: EdgePatch[] = bestCycle.map((e) => {
    const l = model.links.get(linkKey(e.from, e.to))!;
    const newUsed = Math.max(0, toCents(l.used) - minCents);
    const limit = toCents(l.trust_limit);
    return {
      source: e.from,
      target: e.to,
      used: fromCents(newUsed),
      available: fromCents(Math.max(0, limit - newUsed)),
    };
  });

  const ts = new Date().toISOString();
  return {
    event_id: `evt_${runId}_${String(seq).padStart(6, "0")}`,
    ts,
    type: "clearing.done",
    equivalent,
    plan_id: `local_plan_${seq}`,
    cleared_cycles: 1,
    cleared_amount: fromCents(minCents),
    cycle_edges: bestCycle,
    edge_patch,
    node_patch: [],
  };
}

export type LocalEventSink = (ev: SimEvent) => void;
