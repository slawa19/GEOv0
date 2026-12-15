import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Recording } from "../core/types";
import type { Stage } from "../director/director";
import { Villager } from "../render/actors";
import type { Overlay } from "../render/overlay";
import { placeResidents } from "../village/layout";
import { DisplayModel } from "../village/model";
import { TILE } from "../village/tiles";
import { buildWorld, rng } from "../village/world";
import { Ambient } from "./ambient";
import { PhraseBank, type IdleLine } from "./phrases";

const recording = JSON.parse(readFileSync("public/data/recordings/community-story-10.json", "utf8")) as Recording;
const scenario = JSON.parse(readFileSync("public/data/community-story-10.json", "utf8")) as { participants: { id: string }[] };
const phrases = JSON.parse(readFileSync("public/data/phrases.ru.json", "utf8")) as { phrases: IdleLine[] };

function village() {
  const model = DisplayModel.fromSnapshot(recording.snapshot);
  const residents = placeResidents(model.orderedNodes(), scenario.participants.map((p) => p.id), model.frozen);
  const world = buildWorld(residents, [...model.links.values()].map((l) => ({ source: l.source, target: l.target })), 1536, 864, 2, TILE);
  const villagers = new Map([...world.homes.values()].map((h) => [h.resident.id, new Villager(h.resident.id, h.resident.place.sprite, h.stand)]));
  // A stand-in for the DOM overlay with the same speaking rules: one bubble per speaker, quiet time remembered.
  const open = new Map<string, number>(); // speaker -> when the bubble goes away
  const lastWords = new Map<string, number>();
  const log: { speaker: string; at: number; until: number; text: string }[] = [];
  let maxOpen = 0;
  const overlay = {
    bubble: (speaker: string, _at: unknown, text: string, ms: number, now: number) => {
      if (open.has(speaker)) throw new Error(`${speaker} got a second bubble`);
      open.set(speaker, now + ms);
      maxOpen = Math.max(maxOpen, open.size);
      log.push({ speaker, at: now, until: now + ms, text });
      return new Promise<void>((r) =>
        setTimeout(() => {
          open.delete(speaker);
          lastWords.set(speaker, Date.now());
          r();
        }, ms),
      );
    },
    canSpeak: (speaker: string, now: number, quietMs: number) => !open.has(speaker) && now - (lastWords.get(speaker) ?? -Infinity) >= quietMs,
  } as unknown as Overlay;
  const stage = { world, model, villagers, tokens: new Set(), effects: new Set(), overlay, now: () => Date.now(), rebuild: () => {} } as unknown as Stage;
  return { stage, villagers, said: log, log, maxOpen: () => maxOpen };
}

describe("ambient village life", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("chats and fidgets at the doorstep while quiet, never wandering onto roads and keeping at most one idle bubble", async () => {
    const { stage, villagers, said, maxOpen } = village();
    const ambient = new Ambient(stage, new PhraseBank(phrases.phrases, rng(5)), () => true, rng(9));
    let porchFidgeted = false;
    let maxDistFromHome = 0;
    for (let t = 0; t < 120_000; t += 100) {
      await vi.advanceTimersByTimeAsync(100);
      for (const v of villagers.values()) {
        v.update(0.1);
        const dist = Math.hypot(v.x - v.home.x, v.y - v.home.y);
        if (dist > 0.05) porchFidgeted = true;
        if (dist > maxDistFromHome) maxDistFromHome = dist;
      }
      ambient.tick(Date.now());
    }
    expect(said.length).toBeGreaterThan(5);
    expect(maxOpen()).toBeLessThanOrEqual(1);
    expect(porchFidgeted).toBe(true);
    expect(maxDistFromHome).toBeLessThanOrEqual(0.35);
  });

  it("never gives one villager two lines at once, and lets them rest between lines", async () => {
    const { stage, villagers, log } = village();
    const ambient = new Ambient(stage, new PhraseBank(phrases.phrases, rng(5)), () => true, rng(13));
    for (let t = 0; t < 300_000; t += 100) {
      await vi.advanceTimersByTimeAsync(100);
      for (const v of villagers.values()) v.update(0.1);
      ambient.tick(Date.now());
    }
    const bySpeaker = new Map<string, typeof log>();
    for (const l of log) bySpeaker.set(l.speaker, [...(bySpeaker.get(l.speaker) ?? []), l]);
    expect(bySpeaker.size).toBeGreaterThan(3);
    for (const lines of bySpeaker.values()) {
      for (let i = 1; i < lines.length; i++) expect(lines[i].at - lines[i - 1].until).toBeGreaterThanOrEqual(9000);
    }
  });

  it("leaves alone a villager a scene has taken, and starts nothing while a scene plays", async () => {
    const { stage, villagers, said } = village();
    let quiet = true;
    const ambient = new Ambient(stage, new PhraseBank(phrases.phrases, rng(5)), () => quiet, rng(9));
    const busy = [...villagers.values()][0];
    busy.activity = "scene";
    const start = { x: busy.x, y: busy.y };
    for (let t = 0; t < 60_000; t += 100) {
      await vi.advanceTimersByTimeAsync(100);
      for (const v of villagers.values()) v.update(0.1);
      ambient.tick(Date.now());
    }
    expect(busy.activity).toBe("scene");
    expect({ x: busy.x, y: busy.y }).toEqual(start);

    quiet = false;
    const before = said.length;
    for (const v of villagers.values()) if (v !== busy) v.activity = "home";
    for (let t = 0; t < 60_000; t += 100) {
      await vi.advanceTimersByTimeAsync(100);
      ambient.tick(Date.now());
    }
    expect(said.length).toBe(before);
  });
});
