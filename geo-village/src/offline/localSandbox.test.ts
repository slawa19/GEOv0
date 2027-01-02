import { describe, expect, it } from "vitest";
import { DisplayModel, linkKey } from "../village/model";
import { buildLocalClearingEvent, buildLocalPaymentEvent, buildLocalTrustlineEvent } from "./localSandbox";

describe("localSandbox (offline / hosted demo actions)", () => {
  function sampleModel() {
    return DisplayModel.fromSnapshot({
      equivalent: "UAH",
      generated_at: "2026-12-03T00:00:00Z",
      nodes: [
        { id: "r:p1", name: "Олена", type: "person", status: "active", net_balance: "0.00" },
        { id: "r:p2", name: "Пекарня", type: "business", status: "active", net_balance: "0.00" },
        { id: "r:p3", name: "Млин", type: "business", status: "active", net_balance: "0.00" },
      ],
      links: [
        { source: "r:p2", target: "r:p1", trust_limit: "100.00", used: "0.00", available: "100.00", status: "active" },
        { source: "r:p3", target: "r:p2", trust_limit: "150.00", used: "0.00", available: "150.00", status: "active" },
      ],
    });
  }

  it("routes a multi-hop payment along available trust lines and fails when capacity is exceeded", () => {
    const model = sampleModel();
    // p1 -> p2 -> p3 (since p2 trusts p1 up to 100 and p3 trusts p2 up to 150)
    const ok = buildLocalPaymentEvent(model, "r", 10, "UAH", "r:p1", "r:p3", "60");
    expect(ok.type).toBe("tx.updated");
    if (ok.type !== "tx.updated") throw new Error("expected tx.updated");
    expect(ok.edges).toEqual([
      { from: "r:p1", to: "r:p2" },
      { from: "r:p2", to: "r:p3" },
    ]);
    expect(ok.node_patch).toEqual([
      { id: "r:p1", net_balance: "-60.00" },
      { id: "r:p3", net_balance: "60.00" },
    ]);

    const fail = buildLocalPaymentEvent(model, "r", 11, "UAH", "r:p1", "r:p3", "120");
    expect(fail.type).toBe("tx.failed");
  });

  it("creates a new trustline and clears a closed cycle of debts", () => {
    const model = sampleModel();
    const p1ToP3 = buildLocalPaymentEvent(model, "r", 10, "UAH", "r:p1", "r:p3", "40");
    if (p1ToP3.type === "tx.updated") {
      model.applyNodePatch(p1ToP3.node_patch);
      model.applyEdgePatch(p1ToP3.edge_patch);
    }
    // Open trust p1 -> p3 so p3 can pay p1 and close the triangle!
    const tl = buildLocalTrustlineEvent(model, "r", 11, "UAH", "r:p1", "r:p3", "80");
    model.applyTopology(tl);
    expect(model.links.has(linkKey("r:p1", "r:p3"))).toBe(true);

    const p3ToP1 = buildLocalPaymentEvent(model, "r", 12, "UAH", "r:p3", "r:p1", "40");
    expect(p3ToP1.type).toBe("tx.updated");
    if (p3ToP1.type === "tx.updated") {
      model.applyNodePatch(p3ToP1.node_patch);
      model.applyEdgePatch(p3ToP1.edge_patch);
    }

    const clr = buildLocalClearingEvent(model, "r", 13, "UAH");
    expect(clr).not.toBeNull();
    expect(clr?.cleared_amount).toBe("40.00");
    expect(clr?.cycle_edges).toHaveLength(3);
  });
});
