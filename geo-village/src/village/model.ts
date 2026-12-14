// What the village currently SHOWS: nodes, trust lines and their debts. It trails the engine's truth on purpose —
// the director applies an event's patches when its scene reaches the matching moment (a coin arrives, a ring closes).

import type { EdgePatch, GraphLink, GraphNode, GraphSnapshot, NodePatch, TopologyChangedEvent } from "../core/types";

export const linkKey = (source: string, target: string) => `${source}>${target}`;

export class DisplayModel {
  readonly nodes = new Map<string, GraphNode>();
  readonly links = new Map<string, GraphLink>();
  readonly frozen = new Set<string>();

  static fromSnapshot(s: GraphSnapshot): DisplayModel {
    const m = new DisplayModel();
    for (const n of s.nodes) {
      m.nodes.set(n.id, { ...n });
      if (n.status === "suspended" || n.status === "frozen") m.frozen.add(n.id);
    }
    for (const l of s.links) if (l.status !== "closed") m.links.set(linkKey(l.source, l.target), { ...l });
    return m;
  }

  /** Nodes in engine order (`:p1`, `:p2`, ... then injected ones), which is also the order of plots. */
  orderedNodes(): GraphNode[] {
    const ord = (id: string) => Number(/:p(\d+)$/.exec(id)?.[1] ?? Number.MAX_SAFE_INTEGER);
    return [...this.nodes.values()].sort((a, b) => ord(a.id) - ord(b.id));
  }

  applyNodePatch(patches: readonly NodePatch[] | null | undefined) {
    for (const p of patches ?? []) {
      const n = this.nodes.get(p.id);
      if (n) {
        Object.assign(n, p);
        if (p.status === "suspended" || p.status === "frozen") this.frozen.add(p.id);
        else if (p.status === "active") this.frozen.delete(p.id);
      }
    }
  }

  /** Returns the keys of the links that changed. */
  applyEdgePatch(patches: readonly EdgePatch[] | null | undefined): string[] {
    const changed: string[] = [];
    for (const p of patches ?? []) {
      const k = linkKey(p.source, p.target);
      const l = this.links.get(k);
      if (l) {
        Object.assign(l, p);
        changed.push(k);
      }
    }
    return changed;
  }

  /** Applies a topology change; true when the map has to be rebuilt (houses or roads changed). */
  applyTopology(ev: TopologyChangedEvent): boolean {
    const p = ev.payload;
    for (const n of p.added_nodes) this.nodes.set(n.pid, { id: n.pid, name: n.name ?? n.pid, type: n.type ?? "person", status: "active", net_balance: "0.00" });
    for (const id of p.removed_nodes) {
      this.nodes.delete(id);
      this.frozen.delete(id);
      for (const [k, l] of [...this.links.entries()]) {
        if (l.source === id || l.target === id) this.links.delete(k);
      }
    }
    for (const id of p.frozen_nodes) {
      this.frozen.add(id);
      const n = this.nodes.get(id);
      if (n) n.status = "suspended";
    }
    for (const e of p.added_edges) {
      this.links.set(linkKey(e.from_pid, e.to_pid), { source: e.from_pid, target: e.to_pid, trust_limit: e.limit ?? null, used: "0.00", available: e.limit ?? null, status: "active" });
    }
    for (const e of p.removed_edges) this.links.delete(linkKey(e.from_pid, e.to_pid));
    for (const e of p.frozen_edges) {
      const l = this.links.get(linkKey(e.from_pid, e.to_pid));
      if (l) l.status = "frozen";
    }
    this.applyNodePatch(p.node_patch);
    this.applyEdgePatch(p.edge_patch);
    return p.added_nodes.length + p.removed_nodes.length + p.frozen_nodes.length + p.added_edges.length + p.removed_edges.length > 0;
  }
}

/** "40.00" -> "40", "12.50" -> "12.5". Display only. */
export function fmtMoney(v: string | null | undefined): string {
  if (v == null || v === "") return "0";
  const [i, f = ""] = v.replace(/^\+/, "").split(".");
  const frac = f.replace(/0+$/, "");
  return frac ? `${i}.${frac}` : i;
}
