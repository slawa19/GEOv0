import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { Recording, TopologyChangedEvent } from "../core/types";
import { orderCycle } from "../director/director";
import { placeResidents, templateKey } from "./layout";
import { DisplayModel, fmtMoney } from "./model";
import { TILE } from "./tiles";
import { buildWorld } from "./world";

const recording = JSON.parse(readFileSync("public/data/recordings/community-story-10.json", "utf8")) as Recording;
const scenario = JSON.parse(readFileSync("public/data/community-story-10.json", "utf8")) as { participants: { id: string }[] };
const participantIds = scenario.participants.map((p) => p.id);

function worldOf(model: DisplayModel) {
  const residents = placeResidents(model.orderedNodes(), participantIds, model.frozen);
  const links = [...model.links.values()].map((l) => ({ source: l.source, target: l.target }));
  return { world: buildWorld(residents, links, 1536, 864, 2, TILE), residents, links };
}

describe("village map from a live run", () => {
  it("maps run node ids to the scenario's template ids by position", () => {
    const run = recording.run_id;
    expect(templateKey(`${run}:p1`, participantIds)).toBe("cs_olena");
    expect(templateKey(`${run}:p10`, participantIds)).toBe("cs_shop");
    expect(templateKey(`${run}:p11`, participantIds)).toBeNull(); // the newcomer is not in the template
  });

  it("gives every resident a house and every trust line a road", () => {
    const model = DisplayModel.fromSnapshot(recording.snapshot);
    const { world, residents, links } = worldOf(model);
    expect(residents).toHaveLength(10);
    expect(world.homes.size).toBe(10);
    for (const l of links) expect(world.roadBetween(l.source, l.target), `${l.source} -> ${l.target}`).not.toBeNull();
  });

  it("still routes every road after the story's topology changes (newcomer, frozen villager)", () => {
    const model = DisplayModel.fromSnapshot(recording.snapshot);
    for (const f of recording.frames) if (f.event.type === "topology.changed") model.applyTopology(f.event as TopologyChangedEvent);
    const { world, residents, links } = worldOf(model);
    expect(residents.map((r) => r.name)).toContain("Дмитро");
    expect(residents.find((r) => r.name === "Тарас")?.frozen).toBe(true);
    for (const l of links) expect(world.roadBetween(l.source, l.target), `${l.source} -> ${l.target}`).not.toBeNull();
  });

  it("has a road for every hop of every recorded payment and every edge of the cleared cycle", () => {
    const model = DisplayModel.fromSnapshot(recording.snapshot);
    let { world } = worldOf(model);
    for (const { event: ev } of recording.frames) {
      if (ev.type === "topology.changed") {
        model.applyTopology(ev);
        ({ world } = worldOf(model));
      } else if (ev.type === "tx.updated") {
        for (const hop of ev.edges ?? []) expect(world.roadBetween(hop.from, hop.to), `${hop.from} -> ${hop.to}`).not.toBeNull();
      } else if (ev.type === "clearing.done") {
        for (const e of ev.cycle_edges ?? []) expect(world.roadBetween(e.from, e.to)).not.toBeNull();
      }
    }
  });
});

describe("display model", () => {
  it("applies patches only to known nodes and links, key by key", () => {
    const model = DisplayModel.fromSnapshot(recording.snapshot);
    const first = recording.frames.find((f) => f.event.type === "tx.updated")!.event;
    if (first.type !== "tx.updated") throw new Error("unreachable");
    const changed = model.applyEdgePatch(first.edge_patch);
    expect(changed).toHaveLength(1);
    expect(model.links.get(changed[0])?.used).toBe("40.00");
    model.applyNodePatch([{ id: "nobody", net_balance: "1.00" }]);
    expect(model.nodes.has("nobody")).toBe(false);
  });

  it("formats money for display without touching its value", () => {
    expect(fmtMoney("40.00")).toBe("40");
    expect(fmtMoney("12.50")).toBe("12.5");
    expect(fmtMoney(null)).toBe("0");
  });
});

describe("clearing cycle", () => {
  it("orders the recorded cycle edges into a closed chain", () => {
    const ev = recording.frames.find((f) => f.event.type === "clearing.done")!.event;
    if (ev.type !== "clearing.done") throw new Error("unreachable");
    const ring = orderCycle(ev.cycle_edges ?? []);
    expect(ring).toHaveLength(4);
    ring.forEach((e, i) => expect(e.to).toBe(ring[(i + 1) % ring.length].from));
  });
});

describe("procedural layout for larger scenarios & mutual links", () => {
  it("places 30 participants of an arbitrary scenario with distinct houses and routes mutual A<->B roads", () => {
    const nodes = Array.from({ length: 30 }, (_, i) => ({
      id: `run_big:p${i + 1}`,
      name: `Участник ${i + 1}`,
      type: i < 4 ? "business" : "person",
      status: "active",
      net_balance: "0.00",
    }));
    const links = [
      { source: "run_big:p1", target: "run_big:p2" },
      { source: "run_big:p2", target: "run_big:p1" }, // mutual trust line
      { source: "run_big:p2", target: "run_big:p15" },
      { source: "run_big:p15", target: "run_big:p30" },
    ];
    const residents = placeResidents(nodes, [], new Set());
    expect(residents).toHaveLength(30);
    const world = buildWorld(residents, links, 1600, 900, 2.5, TILE);
    expect(world.homes.size).toBe(30);
    const forward = world.roadBetween("run_big:p1", "run_big:p2");
    const backward = world.roadBetween("run_big:p2", "run_big:p1");
    expect(forward).not.toBeNull();
    expect(backward).not.toBeNull();
    expect(forward![0]).toEqual(backward![backward!.length - 1]);
    expect(world.roadBetween("run_big:p15", "run_big:p30")).not.toBeNull();
  });
});
