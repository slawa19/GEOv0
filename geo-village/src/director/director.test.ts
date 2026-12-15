import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ClearingDoneEvent, Recording, TopologyChangedEvent, TxFailedEvent } from "../core/types";
import { Villager } from "../render/actors";
import type { Overlay } from "../render/overlay";
import { placeResidents } from "../village/layout";
import { DisplayModel } from "../village/model";
import { TILE } from "../village/tiles";
import { buildWorld } from "../village/world";
import { Director, type Stage } from "./director";

const recording = JSON.parse(readFileSync("public/data/recordings/community-story-10.json", "utf8")) as Recording;
const scenario = JSON.parse(readFileSync("public/data/community-story-10.json", "utf8")) as { participants: { id: string }[] };
const participantIds = scenario.participants.map((p) => p.id);

function setupStage() {
  const model = DisplayModel.fromSnapshot(recording.snapshot);
  const floats: { text: string; kind: string }[] = [];
  const bubbleResolvers: { until: number; resolve: () => void }[] = [];

  const overlay = {
    updatePlaque: () => {},
    updatePlate: () => {},
    plaqueCell: () => ({ x: 10, y: 10 }),
    float: (_x: number, _y: number, text: string, kind: string) => floats.push({ text, kind }),
    bubble: (_s: string, _at: unknown, _t: string, ms: number, now: number) =>
      new Promise<void>((resolve) => bubbleResolvers.push({ until: now + ms, resolve })),
  } as unknown as Overlay;

  const stage: Stage = {
    world: null as never,
    model,
    villagers: new Map(),
    tokens: new Set(),
    effects: new Set(),
    overlay,
    activeRoute: null,
    clearingRing: null,
    now: () => Date.now(),
    rebuild: () => {
      const residents = placeResidents(model.orderedNodes(), participantIds, model.frozen);
      const links = [...model.links.values()].map((l) => ({ source: l.source, target: l.target }));
      stage.world = buildWorld(residents, links, 1536, 864, 2.8, TILE);
      for (const h of stage.world.homes.values()) {
        if (!stage.villagers.has(h.resident.id)) {
          stage.villagers.set(h.resident.id, new Villager(h.resident.id, h.resident.place.sprite, h.stand));
        }
      }
    },
  };
  stage.rebuild();

  const tickBubbles = (now: number) => {
    for (let i = bubbleResolvers.length - 1; i >= 0; i--) {
      if (now >= bubbleResolvers[i].until) {
        bubbleResolvers[i].resolve();
        bubbleResolvers.splice(i, 1);
      }
    }
  };

  return { stage, director: new Director(stage), floats, tickBubbles };
}

describe("Director", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("lights up clearingRing during clearing.done and shows exact per-edge debt delta", async () => {
    const { stage, director, floats, tickBubbles } = setupStage();
    for (const f of recording.frames) {
      if (f.event.type === "topology.changed") {
        stage.model.applyTopology(f.event as TopologyChangedEvent);
        stage.rebuild();
      } else if (f.event.type === "tx.updated") {
        stage.model.applyEdgePatch(f.event.edge_patch);
      } else if (f.event.type === "clearing.done") {
        director.push(f.event as ClearingDoneEvent);
        break;
      }
    }

    // Advance enough for dancers to step out and enter the golden-ring anticipation beat
    for (let t = 0; t < 500; t += 50) {
      await vi.advanceTimersByTimeAsync(50);
      for (const v of stage.villagers.values()) v.update(0.05);
      for (const tok of stage.tokens) tok.update(0.05);
      tickBubbles(Date.now());
    }
    expect(stage.clearingRing).not.toBeNull();
    expect(stage.clearingRing?.legs.length).toBe(4);

    // Finish the scene
    for (let t = 0; t < 15_000; t += 100) {
      await vi.advanceTimersByTimeAsync(100);
      for (const v of stage.villagers.values()) v.update(0.1);
      for (const tok of stage.tokens) tok.update(0.1);
      tickBubbles(Date.now());
    }
    expect(director.idle).toBe(true);
    expect(stage.clearingRing).toBeNull();
    expect(floats.some((f) => f.text.includes("Зачёт −40"))).toBe(true);
    expect(floats.some((f) => f.text === "−40")).toBe(true);
  });

  it("cancels an in-flight scene cleanly on reset() without leaving timers behind", async () => {
    const { stage, director } = setupStage();
    const firstTx = recording.frames.find((f) => f.event.type === "tx.updated")!.event;
    director.push(firstTx);
    await vi.advanceTimersByTimeAsync(100);
    for (const v of stage.villagers.values()) v.update(0.1);
    expect(director.idle).toBe(false);

    director.reset();
    expect(director.idle).toBe(true);
    expect(stage.activeRoute).toBeNull();
    expect(stage.sceneFocus).toBeNull();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("spotlights both sender and intended target during tx.failed (Petro -> Nina) and clears afterwards", async () => {
    const { stage, director, tickBubbles } = setupStage();
    const failedEv = recording.frames.find((f) => f.event.type === "tx.failed")!.event as TxFailedEvent;
    director.push(failedEv);

    await vi.advanceTimersByTimeAsync(150);
    for (const v of stage.villagers.values()) v.update(0.15);
    expect(stage.sceneFocus?.kind).toBe("refused");
    expect(stage.sceneFocus?.fromId).toBe(failedEv.from);
    expect(stage.sceneFocus?.toId).toBe(failedEv.to);

    for (let t = 0; t < 8000; t += 100) {
      await vi.advanceTimersByTimeAsync(100);
      for (const v of stage.villagers.values()) v.update(0.1);
      tickBubbles(Date.now());
    }
    expect(director.idle).toBe(true);
    expect(stage.sceneFocus).toBeNull();
  });
});
