// Canonical engine state (`WorldStore`): applies snapshots and every admitted event's patches immediately upon arrival,
// independent of scene animation timing. `DisplayModel` trails while scenes play and can reconcile against `WorldStore`
// whenever the director catches up or a safety deadline expires.

import type { GraphLink, GraphNode, GraphSnapshot, SimEvent } from "../core/types";
import { DisplayModel, linkKey } from "../village/model";

export class WorldStore {
  readonly model = new DisplayModel();
  private _version = 0;

  get version(): number {
    return this._version;
  }

  resetFromSnapshot(snapshot: GraphSnapshot): void {
    this.model.nodes.clear();
    this.model.links.clear();
    this.model.frozen.clear();
    const fresh = DisplayModel.fromSnapshot(snapshot);
    for (const [k, v] of fresh.nodes) this.model.nodes.set(k, v);
    for (const [k, v] of fresh.links) this.model.links.set(k, v);
    for (const id of fresh.frozen) this.model.frozen.add(id);
    this._version++;
  }

  /** Apply an admitted event immediately to the canonical truth. Returns true if topology changed. */
  applyEvent(ev: SimEvent): boolean {
    if (ev.type === "tx.updated" || ev.type === "clearing.done") {
      this.model.applyNodePatch(ev.node_patch);
      this.model.applyEdgePatch(ev.edge_patch);
      this._version++;
      return false;
    }
    if (ev.type === "topology.changed") {
      const rebuilt = this.model.applyTopology(ev);
      this._version++;
      return rebuilt;
    }
    return false;
  }

  /**
   * Reconcile a `DisplayModel` with the canonical truth so no patch can ever remain unapplied
   * after the director finishes or drops/fast-forwards scenes.
   * Returns `{ nodeIds, linkKeys, topologyChanged }` that differed and were healed.
   */
  reconcile(display: DisplayModel): { nodeIds: string[]; linkKeys: string[]; topologyChanged: boolean } {
    const nodeIds: string[] = [];
    const linkKeys: string[] = [];
    let topologyChanged = false;

    // Missing or extra nodes
    for (const [id, truthNode] of this.model.nodes) {
      const cur = display.nodes.get(id);
      if (!cur) {
        display.nodes.set(id, { ...truthNode });
        topologyChanged = true;
        nodeIds.push(id);
      } else if (!shallowEqualNode(cur, truthNode)) {
        Object.assign(cur, truthNode);
        nodeIds.push(id);
      }
    }
    for (const id of [...display.nodes.keys()]) {
      if (!this.model.nodes.has(id)) {
        display.nodes.delete(id);
        topologyChanged = true;
      }
    }

    // Frozen set sync
    for (const id of this.model.frozen) {
      if (!display.frozen.has(id)) {
        display.frozen.add(id);
        topologyChanged = true;
        nodeIds.push(id);
      }
    }
    for (const id of [...display.frozen]) {
      if (!this.model.frozen.has(id)) {
        display.frozen.delete(id);
        topologyChanged = true;
        nodeIds.push(id);
      }
    }

    // Links sync
    for (const [k, truthLink] of this.model.links) {
      const cur = display.links.get(k);
      if (!cur) {
        display.links.set(k, { ...truthLink });
        topologyChanged = true;
        linkKeys.push(k);
      } else if (!shallowEqualLink(cur, truthLink)) {
        Object.assign(cur, truthLink);
        linkKeys.push(k);
      }
    }
    for (const k of [...display.links.keys()]) {
      if (!this.model.links.has(k)) {
        display.links.delete(k);
        topologyChanged = true;
      }
    }

    return { nodeIds: [...new Set(nodeIds)], linkKeys, topologyChanged };
  }
}

function shallowEqualNode(a: GraphNode, b: GraphNode): boolean {
  return a.name === b.name && a.type === b.type && a.status === b.status && a.net_balance === b.net_balance;
}

function shallowEqualLink(a: GraphLink, b: GraphLink): boolean {
  return (
    linkKey(a.source, a.target) === linkKey(b.source, b.target) &&
    a.trust_limit === b.trust_limit &&
    a.used === b.used &&
    a.available === b.available &&
    a.status === b.status
  );
}
