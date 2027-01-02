// Turns accepted engine events into little scenes, one after another:
//   tx.updated       -> the payer walks the route with a coin; each hop's debt plaque changes as they pass
//   tx.failed        -> the payer steps out, finds no road of trust, shrugs and goes back
//   clearing.done    -> golden ring lights up the cycle of debts, everyone dances one hop around the loop,
//                       and each edge's actual cleared delta drops off its plaque
//   topology.changed -> a newcomer arrives and a house appears; a frozen villager goes inside
// Cancellation-safe: `reset()` aborts any in-flight scene immediately via `generation` + timer cleanup.

import type { SoundEffects } from "../audio/sfx";
import { displayNodeName } from "../chatter/names";
import type { ClearingDoneEvent, EdgeRef, SimEvent, TopologyChangedEvent, TxFailedEvent, TxUpdatedEvent } from "../core/types";
import { phrase, type Lang } from "../chatter/phrases";
import { Sparkle, Token, type Villager } from "../render/actors";
import type { Overlay } from "../render/overlay";
import { findModelLinkKey, type ActiveRouteEffect, type ClearingRingEffect, type SceneFocus } from "../render/roadEffects";
import { DisplayModel, fmtMoney, linkKey } from "../village/model";
import { findPath, type Cell, type World } from "../village/world";

/** What the director acts on. Fields are swapped in place when the map is rebuilt. */
export interface Stage {
  world: World;
  model: DisplayModel;
  villagers: Map<string, Villager>;
  tokens: Set<Token>;
  effects: Set<Sparkle>;
  overlay: Overlay;
  sfx?: SoundEffects;
  lang?: () => Lang;
  activeRoute?: ActiveRouteEffect | null;
  clearingRing?: ClearingRingEffect | null;
  sceneFocus?: SceneFocus | null;
  onFocus?: (cell: Cell | null) => void;
  /** Called whenever the scene queue finishes draining so `WorldStore` can reconcile `DisplayModel`. */
  onSettled?: () => void;
  now: () => number;
  /** Rebuild the map from `model` (after houses or roads changed). */
  rebuild: () => void;
}

const BUBBLE_MS = 2600;
const CANCELLED = Symbol("cancelled");

export class Director {
  private queue: SimEvent[] = [];
  private playing = false;
  private generation = 0;
  private busy = new Map<string, Promise<void>>();
  private timers = new Set<{ id: ReturnType<typeof setTimeout>; cancel: () => void }>();
  /** Viewer-chosen playback speed multiplier (0.5x .. 3x). */
  userSpeed = 1;

  constructor(private readonly stage: Stage) {}

  get idle() {
    return !this.playing && this.queue.length === 0;
  }

  /** Forget everything queued and cleanly cancel any in-flight scene (e.g. new snapshot or restart). */
  reset() {
    this.generation++;
    this.queue = [];
    this.busy.clear();
    this.playing = false;
    this.stage.activeRoute = null;
    this.stage.clearingRing = null;
    this.setSceneFocus(null);
    this.stage.onFocus?.(null);
    for (const t of [...this.timers]) {
      clearTimeout(t.id);
      t.cancel();
    }
    this.timers.clear();
  }

  push(ev: SimEvent, priority = false) {
    if (ev.type === "run_status") return;
    // Pure trustline additions/updates (no newcomer walk or villager freeze) apply immediately in 0ms
    // even while another villager is mid-walk, so the new road and inspector update without waiting!
    if (
      ev.type === "topology.changed" &&
      ev.payload.added_nodes.length === 0 &&
      ev.payload.frozen_nodes.length === 0 &&
      ev.payload.removed_nodes.length === 0
    ) {
      const { model, overlay } = this.stage;
      if (model.applyTopology(ev)) this.stage.rebuild();
      else for (const k of model.applyEdgePatch(ev.payload.edge_patch)) overlay.updatePlaque(k, model);
      return;
    }
    if (priority) this.queue.unshift(ev);
    else this.queue.push(ev);
    if (!this.playing) void this.loop();
  }

  /** Scenes speed up automatically when events pile up, multiplied by the viewer's speed setting. */
  private get tempo() {
    const pressure = this.queue.length > 8 ? 3.5 : this.queue.length > 4 ? 2.2 : this.queue.length > 1 ? 1.5 : 1;
    return pressure * this.userSpeed;
  }

  private async loop() {
    const gen = this.generation;
    this.playing = true;
    while (this.queue.length && gen === this.generation) {
      const ev = this.queue.shift()!;
      // Under heavy high-intensity load (>12 queued), fast-apply older events so the village stays responsive
      if (this.queue.length > 12 && ev.type === "tx.updated") {
        this.applyAll(ev);
        continue;
      }
      try {
        await this.play(ev, gen);
      } catch (err) {
        if (err === CANCELLED || gen !== this.generation) break;
        console.error("scene failed", ev.type, err);
        this.applyAll(ev);
      }
    }
    if (gen === this.generation) {
      this.playing = false;
      this.stage.activeRoute = null;
      this.setSceneFocus(null);
      this.stage.onFocus?.(null);
      this.stage.onSettled?.();
    }
  }

  private checkGen(gen: number) {
    if (gen !== this.generation) throw CANCELLED;
  }

  private setSceneFocus(focus: SceneFocus | null) {
    this.stage.sceneFocus = focus;
    this.stage.overlay.setSceneFocus?.(focus, this.stage.model, this.stage.villagers);
  }

  private play(ev: SimEvent, gen: number): Promise<void> {
    this.stage.overlay.clearIdleBubbles?.();
    switch (ev.type) {
      case "tx.updated":
        return this.payment(ev, gen);
      case "tx.failed":
        return this.refused(ev, gen);
      case "clearing.done":
        return this.clearing(ev, gen);
      case "topology.changed":
        return this.topology(ev, gen);
      default:
        return Promise.resolve();
    }
  }

  /** Apply an event's patches without a scene (fallback when something is missing on the map). */
  private applyAll(ev: SimEvent) {
    const { model, overlay } = this.stage;
    if (ev.type === "tx.updated" || ev.type === "clearing.done") {
      model.applyNodePatch(ev.node_patch);
      for (const k of model.applyEdgePatch(ev.edge_patch)) overlay.updatePlaque(k, model);
      for (const p of ev.node_patch ?? []) overlay.updatePlate(p.id, model);
    } else if (ev.type === "topology.changed") {
      if (model.applyTopology(ev)) this.stage.rebuild();
    }
  }

  private wait(ms: number, gen: number): Promise<void> {
    this.checkGen(gen);
    return new Promise<void>((resolve, reject) => {
      const entry = {
        id: setTimeout(() => {
          this.timers.delete(entry);
          if (gen !== this.generation) reject(CANCELLED);
          else resolve();
        }, ms / this.tempo),
        cancel: () => reject(CANCELLED),
      };
      this.timers.add(entry);
    });
  }

  private scheduleHop(v: Villager | undefined, delayMs: number, hopMs: number, gen: number) {
    if (!v) return;
    const entry = {
      id: setTimeout(() => {
        this.timers.delete(entry);
        if (gen === this.generation) v.hop(this.stage.now(), hopMs);
      }, delayMs / this.tempo),
      cancel: () => undefined,
    };
    this.timers.add(entry);
  }

  /** Take a villager for a scene: wait until they are back from the last one, call them home from a stroll. */
  private async claim(v: Villager, gen: number) {
    await this.busy.get(v.id);
    this.checkGen(gen);
    v.activity = "scene";
    if (!v.atHome) {
      const path = findPath(this.stage.world, v.cell, v.home) ?? [v.home];
      await v.walk(path.slice(1), 2.2 * this.tempo);
      this.checkGen(gen);
    }
  }

  /** Give a villager back to idle life once they are home. */
  private release(v: Villager, gen: number, homeward: Promise<void> = Promise.resolve()) {
    const back = homeward.then(() => {
      if (gen === this.generation && v.activity === "scene") v.activity = "home";
      this.busy.delete(v.id);
    });
    this.busy.set(v.id, back);
  }

  private say(v: Villager, text: string, durationMs = BUBBLE_MS) {
    const { overlay, now } = this.stage;
    // Lift strictly above spinning coin (`3.15` tiles when carrying, `2.1` otherwise) so bubbles never overlap coins
    return overlay.bubble(v.id, () => v, text, durationMs / Math.min(this.tempo, 2.2), now(), v.carrying ? 3.15 : 2.1, false);
  }

  private sparkle(x: number, y: number, count = 12) {
    this.stage.effects.add(new Sparkle(x, y, this.stage.now(), 750, count));
  }

  private home(id: string) {
    return this.stage.world.homes.get(id) ?? null;
  }

  // ---- tx.updated ----
  private async payment(ev: TxUpdatedEvent, gen: number) {
    const { model, overlay, villagers, world } = this.stage;
    const payerId = ev.from ?? ev.edges?.[0]?.from;
    const payer = payerId ? villagers.get(payerId) : undefined;
    const hops: EdgeRef[] = ev.edges?.length ? ev.edges : ev.from && ev.to ? [{ from: ev.from, to: ev.to }] : [];
    const start = payerId ? this.home(payerId) : null;
    const legs = hops.map((h) => world.roadBetween(h.from, h.to));
    if (!payer || !start || !hops.length || legs.some((l) => !l)) {
      this.applyAll(ev);
      return;
    }
    await this.claim(payer, gen);
    const lang = this.stage.lang?.() ?? "ru";
    const amount = fmtMoney(ev.amount);
    const fromName = payerId ? displayNodeName(model.nodes.get(payerId)?.name, payerId, lang) : undefined;
    const toId = ev.to ?? hops[hops.length - 1]?.to;
    const toName = toId ? displayNodeName(model.nodes.get(toId)?.name, toId, lang) : undefined;
    const ctx = { from: fromName, to: toName, amount };
    const trail: Cell[] = [];

    const relayIds = new Set<string>(hops.slice(0, -1).map((h) => h.to));
    const linkKeys = new Set<string>();
    for (const h of hops) {
      const lk = findModelLinkKey(model, h.from, h.to);
      if (lk) linkKeys.add(lk);
    }
    this.setSceneFocus({
      kind: "payment",
      actorIds: new Set(payerId ? [payerId] : []),
      fromId: payerId,
      toId,
      relayIds,
      linkKeys,
      born: this.stage.now(),
    });

    this.stage.activeRoute = { legs: legs as Cell[][], born: this.stage.now() };
    this.stage.onFocus?.(start.door);

    // Step to doorstep & utter a brief departure line that clears right as the road walk gets underway
    void this.say(payer, phrase("pay", ev.event_id, ctx), 1350);
    await payer.walk([start.door], this.tempo);
    this.checkGen(gen);
    payer.carrying = true;
    this.stage.sfx?.coin();
    // Anchor balance float cleanly above the sender's roof nameplate so it never touches the plate or villager
    overlay.float(start.x + start.w / 2, start.y - 1.55, `−${amount}`, "minus");

    for (const [i, hop] of hops.entries()) {
      const cells = legs[i]!;
      trail.push(...cells);
      const hopTarget = this.home(hop.to);
      if (hopTarget) this.stage.onFocus?.(hopTarget.door);
      await payer.walk(cells, this.tempo);
      this.checkGen(gen);

      const patches = (ev.edge_patch ?? []).filter(
        (p) => (p.source === hop.to && p.target === hop.from) || (p.source === hop.from && p.target === hop.to),
      );
      for (const k of model.applyEdgePatch(patches)) overlay.updatePlaque(k, model);
      const middle = i < hops.length - 1 ? villagers.get(hop.to) : undefined;
      if (middle && !middle.hidden && middle.activity === "home") {
        middle.hop(this.stage.now(), 500);
        this.stage.sfx?.relay();
        void this.say(middle, phrase("relay", ev.event_id, ctx), 1700);
        await this.wait(480, gen);
      }
    }

    payer.carrying = false;
    this.stage.activeRoute = null;
    // Hide the under-foot walker tag once settled at destination so it never touches nearby house plates,
    // while keeping both sender & receiver house plates illuminated during the arrival beat!
    this.setSceneFocus({
      kind: "payment",
      actorIds: new Set(),
      fromId: payerId,
      toId,
      relayIds,
      linkKeys,
      born: this.stage.now(),
    });
    this.stage.sfx?.paid();
    const end = this.home(hops[hops.length - 1].to);
    if (end) {
      this.sparkle(end.door.x + 0.5, end.door.y - 0.2);
      // Anchor `+amount` float cleanly above the receiver's roof nameplate
      overlay.float(end.x + end.w / 2, end.y - 1.55, `+${amount}`, "plus");
    }
    model.applyNodePatch(ev.node_patch);
    for (const p of ev.node_patch ?? []) overlay.updatePlate(p.id, model);
    for (const k of model.applyEdgePatch(ev.edge_patch)) overlay.updatePlaque(k, model, false);
    const payee = toId ? villagers.get(toId) : undefined;
    if (payee && !payee.hidden && payee.activity === "home" && payee.atHome) {
      void this.say(payee, phrase("thanks", ev.event_id, ctx), 2200);
    }
    await this.wait(820, gen);

    this.setSceneFocus(null);
    const back = [...trail].reverse();
    this.release(payer, gen, payer.goHome(1.6 * this.tempo, [...back, start.door]));
  }

  // ---- tx.failed ----
  private async refused(ev: TxFailedEvent, gen: number) {
    const { villagers, world } = this.stage;
    const payer = ev.from ? villagers.get(ev.from) : undefined;
    const start = ev.from ? this.home(ev.from) : null;
    if (!payer || !start) return;
    await this.claim(payer, gen);
    const target = ev.to ? this.home(ev.to) : null;
    this.setSceneFocus({
      kind: "refused",
      actorIds: new Set(ev.from ? [ev.from] : []),
      fromId: ev.from ?? undefined,
      toId: ev.to ?? undefined,
      born: this.stage.now(),
    });
    this.stage.onFocus?.(start.door);
    const steps: Cell[] = [start.door];
    if (target) {
      const toward = findPath(world, start.door, target.door);
      if (toward) steps.push(...toward.slice(1, 4));
    }
    await payer.walk(steps, this.tempo);
    this.checkGen(gen);
    if (target) payer.faceToward(target.door);
    payer.hop(this.stage.now(), 700);
    this.stage.sfx?.refused();
    const lang = this.stage.lang?.() ?? "ru";
    const rawTo = ev.to ? this.stage.model.nodes.get(ev.to)?.name : undefined;
    const name = ev.to ? displayNodeName(rawTo, ev.to, lang) : "";
    const text =
      ev.error.code === "ROUTING_NO_ROUTE"
        ? `${phrase("refused", ev.event_id, { to: name || undefined })}${name ? ` (${name})` : ""}`
        : lang === "en"
          ? `Failed: ${ev.error.code}`
          : `Не прошло: ${ev.error.code}`;
    await this.say(payer, text);
    this.checkGen(gen);
    this.setSceneFocus(null);
    this.release(payer, gen, payer.goHome(1.4 * this.tempo, [...steps].reverse()));
  }

  // ---- clearing.done: luminous golden loop + round dance ----
  private async clearing(ev: ClearingDoneEvent, gen: number) {
    const { model, overlay, villagers, world, tokens } = this.stage;
    const ring = orderCycle(ev.cycle_edges ?? []);
    const legs = ring.map((e) => world.roadBetween(e.from, e.to));
    if (!ring.length || legs.some((l) => !l)) {
      this.applyAll(ev);
      return;
    }

    const cycleLinks = new Set<string>();
    const cycleActors = new Set<string>();
    const cycleNodes = new Set<string>();
    for (const e of ring) {
      cycleActors.add(e.from);
      cycleNodes.add(e.from);
      cycleNodes.add(e.to);
      const lk = findModelLinkKey(model, e.from, e.to);
      if (lk) cycleLinks.add(lk);
    }
    this.setSceneFocus({
      kind: "clearing",
      actorIds: cycleActors,
      relayIds: cycleNodes,
      linkKeys: cycleLinks,
      born: this.stage.now(),
    });

    // Center focus on the clearing ring and light up the golden loop BEFORE movement so the eye sees the closed cycle!
    const allCells = (legs as Cell[][]).flat();
    const centroid = allCells.reduce((acc, c) => ({ x: acc.x + c.x / allCells.length, y: acc.y + c.y / allCells.length }), { x: 0, y: 0 });
    this.stage.onFocus?.({ x: Math.round(centroid.x), y: Math.round(centroid.y) });
    this.stage.clearingRing = {
      legs: legs as Cell[][],
      edges: ring,
      born: this.stage.now(),
      until: this.stage.now() + 9000 / this.userSpeed,
    };

    const dancers = ring.map((e) => villagers.get(e.from));
    await Promise.all(dancers.map((v) => (v && !v.hidden ? this.claim(v, gen) : Promise.resolve())));
    this.checkGen(gen);

    // Anticipation beat: let the golden ring shine for 650 ms while everyone steps onto the road with their coin
    await Promise.all(
      ring.map((e, i) => {
        const v = dancers[i];
        const h = this.home(e.from);
        if (!v || v.hidden || !h) return Promise.resolve();
        v.carrying = true;
        v.hop(this.stage.now(), 500);
        return v.walk([h.door], this.tempo);
      }),
    );
    await this.wait(650, gen);

    // Everyone walks their leg of the circle simultaneously
    const solo: Token[] = [];
    try {
      await Promise.all(
        ring.map((_, i) => {
          const v = dancers[i];
          const leg = legs[i]!;
          if (v && !v.hidden) return v.walk(leg, 1.25 * this.tempo);
          const t = new Token(leg[0]);
          tokens.add(t);
          solo.push(t);
          return t.walk(leg, 1.25 * this.tempo);
        }),
      );
      this.checkGen(gen);
    } finally {
      for (const t of solo) tokens.delete(t);
    }

    // Measure actual per-edge debt reduction before applying edge_patch
    const prevUsed = new Map<string, number>();
    for (const p of ev.edge_patch ?? []) {
      const k = linkKey(p.source, p.target);
      prevUsed.set(k, Number(model.links.get(k)?.used ?? 0));
    }

    const fallbackAmount = fmtMoney(ev.cleared_amount);
    this.stage.sfx?.clearing();
    for (const [i, e] of ring.entries()) {
      const v = dancers[i];
      if (v) v.carrying = false;
      const h = this.home(e.to);
      if (h) this.sparkle(h.door.x + 0.5, h.door.y + 0.2, 14);
    }
    const clearingTitle = (this.stage.lang?.() ?? "ru") === "en" ? `⟲ Cleared −${fallbackAmount}` : `⟲ Зачёт −${fallbackAmount}`;
    overlay.float(centroid.x + 0.5, centroid.y - 0.9, clearingTitle, "info");

    for (const k of model.applyEdgePatch(ev.edge_patch)) {
      overlay.updatePlaque(k, model);
      const c = overlay.plaqueCell(k);
      const before = prevUsed.get(k) ?? 0;
      const after = Number(model.links.get(k)?.used ?? 0);
      const delta = before > after ? fmtMoney((before - after).toFixed(2)) : fallbackAmount;
      if (c) overlay.float(c.x + 0.5, c.y - 0.35, `−${delta}`, "info");
    }
    model.applyNodePatch(ev.node_patch);
    for (const p of ev.node_patch ?? []) overlay.updatePlate(p.id, model);
    dancers.forEach((v, i) => this.scheduleHop(v, i * 130, 650, gen));

    // Fade the golden ring shortly after the celebration line
    if (this.stage.clearingRing) this.stage.clearingRing.until = this.stage.now() + 1400 / this.userSpeed;

    const speaker = dancers.find((v) => v && !v.hidden);
    if (speaker) await this.say(speaker, phrase("clearing", ev.plan_id));
    else await this.wait(BUBBLE_MS, gen);
    this.checkGen(gen);

    this.stage.clearingRing = null;
    this.setSceneFocus(null);
    for (const [i, v] of dancers.entries()) {
      if (!v || v.hidden) continue;
      const h = this.home(ring[i].from);
      this.release(v, gen, v.goHome(1.4 * this.tempo, [...legs[i]!].reverse().concat(h ? [h.door] : [])));
    }
  }

  // ---- topology.changed ----
  private async topology(ev: TopologyChangedEvent, gen: number) {
    const { model } = this.stage;
    const before = new Set(model.nodes.keys());
    const frozenBefore = new Set(model.frozen);
    for (const id of ev.payload.frozen_nodes) {
      const v = this.stage.villagers.get(id);
      const h = this.home(id);
      if (v && h && !frozenBefore.has(id)) {
        await this.claim(v, gen);
        this.setSceneFocus({
          kind: "topology",
          actorIds: new Set([id]),
          fromId: id,
          born: this.stage.now(),
        });
        this.stage.onFocus?.(h.door);
        await v.walk([h.door], this.tempo);
        this.checkGen(gen);
        await this.say(v, phrase("frozen", ev.event_id));
        this.checkGen(gen);
        v.hidden = true;
        this.setSceneFocus(null);
        this.release(v, gen);
      }
    }
    if (model.applyTopology(ev)) this.stage.rebuild();

    for (const n of ev.payload.added_nodes) {
      if (before.has(n.pid)) continue;
      const v = this.stage.villagers.get(n.pid);
      const h = this.home(n.pid);
      if (!v || !h) continue;
      // Building dust puff when the new house rises on its plot!
      this.stage.effects.add(new Sparkle(h.x + h.w / 2, h.y + h.h / 2, this.stage.now(), 1100, 22, true));
      v.activity = "scene";
      this.setSceneFocus({
        kind: "topology",
        actorIds: new Set([n.pid]),
        toId: n.pid,
        born: this.stage.now(),
      });
      const { world } = this.stage;
      const gate = { x: world.ox + 1, y: h.door.y };
      const path = findPath(world, gate, h.stand) ?? [h.stand];
      v.place(gate);
      this.stage.onFocus?.(h.door);
      await v.walk(path, this.tempo);
      this.checkGen(gen);
      this.sparkle(h.x + h.w / 2, h.y + h.h / 2, 16);
      this.stage.sfx?.arrive();
      v.hop(this.stage.now(), 700);
      const lang = this.stage.lang?.() ?? "ru";
      const nm = n.name ? displayNodeName(n.name, n.pid, lang) : "";
      const intro = nm ? (lang === "en" ? ` I'm ${nm}.` : ` Я ${nm}.`) : "";
      await this.say(v, `${phrase("arrive", n.pid)}${intro}`);
      this.checkGen(gen);
      this.setSceneFocus(null);
      this.release(v, gen);
    }
  }
}

/** Orders cycle edges into a chain where each edge starts where the previous ended (input order otherwise). */
export function orderCycle(edges: readonly EdgeRef[]): EdgeRef[] {
  if (!edges.length) return [];
  const byFrom = new Map<string, EdgeRef[]>();
  for (const e of edges) byFrom.set(e.from, [...(byFrom.get(e.from) ?? []), e]);
  const out: EdgeRef[] = [];
  const used = new Set<EdgeRef>();
  let cur: EdgeRef | undefined = edges[0];
  while (cur && !used.has(cur)) {
    out.push(cur);
    used.add(cur);
    cur = (byFrom.get(cur.to) ?? []).find((e) => !used.has(e));
  }
  for (const e of edges) if (!used.has(e)) out.push(e);
  return out;
}
