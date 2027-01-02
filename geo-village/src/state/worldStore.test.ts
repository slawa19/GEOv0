import { describe, expect, it } from "vitest";
import { DisplayModel, linkKey } from "../village/model";
import { WorldStore } from "./worldStore";

describe("WorldStore", () => {
  const snap = {
    equivalent: "UAH",
    generated_at: "2026-12-03T00:00:00Z",
    nodes: [
      { id: "r:p1", name: "Олена", type: "person", status: "active", net_balance: "0.00" },
      { id: "r:p2", name: "Пекарня", type: "business", status: "active", net_balance: "0.00" },
    ],
    links: [{ source: "r:p2", target: "r:p1", trust_limit: "100.00", used: "0.00", available: "100.00", status: "active" }],
  };

  it("tracks canonical truth immediately while DisplayModel trails, and reconciles cleanly", () => {
    const store = new WorldStore();
    store.resetFromSnapshot(snap);
    const display = DisplayModel.fromSnapshot(snap);

    store.applyEvent({
      event_id: "evt_r_000001",
      ts: "2026-12-03T00:00:01Z",
      type: "tx.updated",
      equivalent: "UAH",
      from: "r:p1",
      to: "r:p2",
      amount: "40.00",
      node_patch: [
        { id: "r:p1", net_balance: "-40.00" },
        { id: "r:p2", net_balance: "40.00" },
      ],
      edge_patch: [{ source: "r:p2", target: "r:p1", used: "40.00", available: "60.00" }],
    });

    // Display still shows 0 while scene hasn't played
    expect(display.nodes.get("r:p1")?.net_balance).toBe("0.00");
    expect(store.model.nodes.get("r:p1")?.net_balance).toBe("-40.00");

    // Reconcile heals any unapplied patches
    const diff = store.reconcile(display);
    expect(diff.topologyChanged).toBe(false);
    expect(diff.nodeIds).toEqual(["r:p1", "r:p2"]);
    expect(diff.linkKeys).toEqual([linkKey("r:p2", "r:p1")]);
    expect(display.nodes.get("r:p1")?.net_balance).toBe("-40.00");
    expect(display.links.get(linkKey("r:p2", "r:p1"))?.used).toBe("40.00");
  });
});
