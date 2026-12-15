// Crisp DOM layer over the canvas: calm semi-transparent RPG nameplates that brighten on focus/scene participation,
// progressive-disclosure directional debt plaques, moving walker name badges beneath active villagers, non-overlapping
// speech bubbles, roof-anchored balance floats, before->after balance transitions, bottom-centered RPG story scroll,
// and a warm wood-and-parchment RPG Ledger inspector card.

import { displayNodeName } from "../chatter/names";
import type { Lang } from "../chatter/phrases";
import type { ActionOutcome } from "../core/types";
import { SPRITE_COLS, SPRITE_H, SPRITE_W } from "../village/tiles";
import { DisplayModel, fmtMoney, linkKey } from "../village/model";
import { key, type World } from "../village/world";
import type { Villager } from "./actors";
import type { WindowDragManager } from "./draggable";
import type { SceneFocus } from "./roadEffects";
import { drawTile, type Sheets } from "./tileLayer";

export type ToScreen = (tx: number, ty: number) => [number, number];

interface Rect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

function rectOverlap(a: Rect, list: readonly Rect[]): number {
  let sum = 0;
  for (const b of list) {
    const w = Math.min(a.right, b.right) - Math.max(a.left, b.left);
    const h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    if (w > 0 && h > 0) sum += w * h;
  }
  return sum;
}

interface Point {
  x: number;
  y: number;
}

interface Bubble {
  speaker: string;
  el: HTMLElement;
  at: () => Point;
  lift: number;
  until: number;
  idle: boolean;
  halfW: number;
  height: number;
  done: () => void;
  lastX: number;
  lastY: number;
}

interface PlateEntry {
  el: HTMLElement;
  tx: number;
  ty: number;
  lastBal?: string;
  prevBalShown?: string;
  changeTimer?: ReturnType<typeof setTimeout>;
}

interface PlaqueEntry {
  el: HTMLElement;
  arrowEl: SVGSVGElement;
  textEl: HTMLElement;
  cell: Point;
  angleDeg: number;
  source: string;
  target: string;
}

interface WalkerTag {
  id: string;
  el: HTMLElement;
  at: () => Point;
  lastX: number;
  lastY: number;
}

export interface CaptionMeta {
  index: number; // 1-based current episode number
  total: number;
  paused?: boolean;
}

export interface OverlayCallbacks {
  onSelectNode?: (id: string | null, jump?: boolean) => void;
  onSelectLink?: (linkKey: string | null) => void;
  onNextEpisode?: () => void;
  isSceneBusy?: () => boolean;
  onSendPayment?: (fromPid: string, toPid: string, amount: string) => Promise<ActionOutcome | void>;
  onSetTrustline?: (fromPid: string, toPid: string, limit: string, exists: boolean) => Promise<ActionOutcome | void>;
  onTriggerClearing?: () => Promise<ActionOutcome | void>;
}

const UI_TEXT = {
  ru: {
    paused: "пауза",
    frozenRole: "Заморожен",
    bizRole: "Лавка · дело",
    personRole: "Житель",
    balance: "Баланс",
    trustedBy: "Ему доверяют",
    trusts: "Он доверяет",
    emptyIn: "Никто пока не открыл лимит",
    emptyOut: "Пока никому не открыл лимит",
    debt: "долг",
    whoTrusts: "Кто доверяет",
    whomTrusted: "Кому доверяют",
    usedLimit: "Занято / Лимит",
    actionsTitle: "Ручное действие",
    payBtn: "Заплатить",
    trustBtn: "Лимит",
    clearBtn: "⟲ Зачёт",
    episode: (i: number, n: number) => `Эпизод ${i} из ${n}`,
    next: "Дальше ▸",
    dragHint: "Потяните за шапку, чтобы переместить окно (двойной клик — вернуть на место)",
    fbPayOk: (amt: string, peer: string, hops: number, queued: boolean) =>
      `✓ Платёж ${amt} → ${peer}${hops > 1 ? ` (${hops} звена)` : ""}${queued ? " в очереди" : " — в пути!"}`,
    fbPayNoRoute: (amt: string, peer: string) => `⚠ Нет маршрута доверия на ${amt} до ${peer}`,
    fbTrustOk: (peer: string, lim: string, existed: boolean) =>
      existed ? `✓ Лимит для ${peer} обновлён: ${lim}` : `✓ Открыта линия доверия для ${peer}: ${lim}`,
    fbClearOk: (amt?: string) => (amt ? `✓ Взаимозачёт запущен (−${fmtMoney(amt)} по кругу)` : "✓ Взаимозачёт запущен"),
    fbNoCycle: "⚠ Замкнутых кругов долга сейчас нет",
  },
  en: {
    paused: "paused",
    frozenRole: "Frozen",
    bizRole: "Shop · business",
    personRole: "Villager",
    balance: "Balance",
    trustedBy: "Trusted by",
    trusts: "Trusts",
    emptyIn: "No incoming credit lines yet",
    emptyOut: "Has not extended trust yet",
    debt: "used",
    whoTrusts: "Creditor",
    whomTrusted: "Debtor",
    usedLimit: "Used / Limit",
    actionsTitle: "Manual action",
    payBtn: "Pay",
    trustBtn: "Set limit",
    clearBtn: "⟲ Clear",
    episode: (i: number, n: number) => `Episode ${i} of ${n}`,
    next: "Next ▸",
    dragHint: "Drag header to move window (double-click to reset position)",
    fbPayOk: (amt: string, peer: string, hops: number, queued: boolean) =>
      `✓ Payment ${amt} → ${peer}${hops > 1 ? ` (${hops} hops)` : ""}${queued ? " queued" : " — walking!"}`,
    fbPayNoRoute: (amt: string, peer: string) => `⚠ No trust route for ${amt} to ${peer}`,
    fbTrustOk: (peer: string, lim: string, existed: boolean) =>
      existed ? `✓ Updated limit for ${peer}: ${lim}` : `✓ Opened trust line to ${peer}: ${lim}`,
    fbClearOk: (amt?: string) => (amt ? `✓ Clearing ring started (−${fmtMoney(amt)})` : "✓ Clearing started"),
    fbNoCycle: "⚠ No closed debt cycles right now",
  },
} as const;

type LiveNodeDom = {
  kind: "node";
  nodeId: string;
  nameEl: HTMLElement;
  roleEl: HTMLElement;
  balLabelEl: HTMLElement;
  balValEl: HTMLElement;
  inWrap: HTMLElement;
  outWrap: HTMLElement;
  peerSelect: HTMLSelectElement | null;
  prevBalStr: string;
  prevLinkSnap: Map<string, string>;
};

type LiveLinkDom = {
  kind: "link";
  linkKey: string;
  titleEl: HTMLElement;
  bodyEl: HTMLElement;
  prevVal: string;
};

export class Overlay {
  private toScreen: ToScreen = (x, y) => [x, y];
  private plates = new Map<string, PlateEntry>();
  private plaques = new Map<string, PlaqueEntry>();
  private walkerTags = new Map<string, WalkerTag>();
  private floats = new Set<{ el: HTMLElement; tx: number; ty: number }>();
  private bubbles = new Map<string, Bubble>();
  private lastWords = new Map<string, number>();
  private inspectorEl: HTMLElement | null = null;
  private liveDom: LiveNodeDom | LiveLinkDom | null = null;
  private lastWorld: World | null = null;
  private lastModel: DisplayModel | null = null;
  private lastVillagers: ReadonlyMap<string, Villager> | null = null;
  private sheets: Sheets | null = null;
  private dragManager: WindowDragManager | null = null;
  private callbacks: OverlayCallbacks = {};
  private selectedNodeId: string | null = null;
  private selectedLinkKey: string | null = null;
  private hoveredNodeId: string | null = null;
  private sceneFocus: SceneFocus | null = null;
  private showAllPlaques = false;
  private currentCaptionText: string | null = null;
  private currentMeta: CaptionMeta | null = null;
  private lang: Lang = "ru";
  private lastPeerByNode = new Map<string, string>();
  private lastAmount = "25";
  private statusTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly layer: HTMLElement,
    private readonly captionEl: HTMLElement,
    inspectorEl?: HTMLElement | null,
  ) {
    this.inspectorEl = inspectorEl ?? null;
  }

  setSheets(sheets: Sheets) {
    this.sheets = sheets;
  }

  setDragManager(dm: WindowDragManager) {
    this.dragManager = dm;
  }

  setCallbacks(cb: OverlayCallbacks) {
    this.callbacks = cb;
  }

  get showingAllPlaques(): boolean {
    return this.showAllPlaques;
  }

  setShowAllPlaques(show: boolean, model?: DisplayModel) {
    this.showAllPlaques = show;
    const m = model ?? this.lastModel;
    if (m) this.applyLabelHierarchy(m);
  }

  setSceneFocus(focus: SceneFocus | null, model?: DisplayModel, villagers?: ReadonlyMap<string, Villager>) {
    this.sceneFocus = focus;
    if (model) this.lastModel = model;
    if (villagers) this.lastVillagers = villagers;
    this.syncWalkerTags();
    if (this.lastModel) this.applyLabelHierarchy(this.lastModel);
  }

  private syncWalkerTags() {
    const focus = this.sceneFocus;
    const model = this.lastModel;
    const villagers = this.lastVillagers;
    if (!focus || !model || !villagers || !focus.actorIds.size) {
      for (const w of this.walkerTags.values()) w.el.remove();
      this.walkerTags.clear();
      return;
    }
    for (const [id, w] of [...this.walkerTags.entries()]) {
      if (!focus.actorIds.has(id)) {
        w.el.remove();
        this.walkerTags.delete(id);
      }
    }
    for (const id of focus.actorIds) {
      const v = villagers.get(id);
      if (!v || v.hidden) continue;
      let tag = this.walkerTags.get(id);
      if (!tag) {
        const el = document.createElement("div");
        el.className = "walker-tag";
        this.layer.append(el);
        tag = { id, el, at: () => v, lastX: NaN, lastY: NaN };
        this.walkerTags.set(id, tag);
      }
      tag.el.textContent = this.nodeName(model, id);
      tag.lastX = NaN;
      this.placeWalkerTag(tag);
    }
  }

  private nodeName(model: DisplayModel, id: string): string {
    return displayNodeName(model.nodes.get(id)?.name, id, this.lang);
  }

  setLang(lang: Lang, model?: DisplayModel, world?: World | null) {
    const changed = this.lang !== lang;
    this.lang = lang;
    if (world !== undefined) this.lastWorld = world;
    if (model) this.lastModel = model;
    this.renderCaption();
    if (model) {
      for (const id of this.plates.keys()) this.updatePlate(id, model, false, false);
      for (const k of this.plaques.keys()) this.updatePlaque(k, model, false, false);
      this.syncWalkerTags();
      this.applyLabelHierarchy(model);
      if (changed) this.liveDom = null; // rebuild static button/section headings in the new language
      this.renderInspector(model, this.lastWorld);
    }
  }

  setView(toScreen: ToScreen) {
    this.toScreen = toScreen;
  }

  syncPositions() {
    for (const p of this.plates.values()) {
      const [sx, sy] = this.toScreen(p.tx, p.ty);
      p.el.style.transform = `translate3d(${Math.round(sx)}px, ${Math.round(sy)}px, 0) translate(-50%, -100%)`;
    }
    for (const p of this.plaques.values()) {
      const [sx, sy] = this.toScreen(p.cell.x + 0.5, p.cell.y + 0.5);
      p.el.style.transform = `translate3d(${Math.round(sx)}px, ${Math.round(sy)}px, 0) translate(-50%, -50%)`;
    }
    for (const w of this.walkerTags.values()) {
      w.lastX = NaN;
      this.placeWalkerTag(w);
    }
    for (const f of this.floats) {
      const [sx, sy] = this.toScreen(f.tx, f.ty);
      f.el.style.left = `${Math.round(sx)}px`;
      f.el.style.top = `${Math.round(sy)}px`;
    }
    for (const b of this.bubbles.values()) {
      b.lastX = NaN;
      this.place(b);
    }
  }

  build(world: World, model: DisplayModel) {
    this.lastWorld = world;
    this.lastModel = model;
    this.hoveredNodeId = null;
    for (const p of this.plates.values()) {
      if (p.changeTimer) clearTimeout(p.changeTimer);
      p.el.remove();
    }
    for (const p of this.plaques.values()) p.el.remove();
    this.plates.clear();
    this.plaques.clear();

    const occupied: Rect[] = [];

    for (const home of world.homes.values()) {
      const id = home.resident.id;
      const el = document.createElement("button");
      el.type = "button";
      el.className = `plate${home.resident.type === "business" ? " business" : ""}${home.resident.frozen ? " frozen" : ""}`;
      const tx = home.x + home.w / 2;
      const ty = home.y - 0.16;
      this.layer.append(el);
      this.plates.set(id, { el, tx, ty });
      this.updatePlate(id, model, false, false);
      const [sx, sy] = this.toScreen(tx, ty);
      el.style.transform = `translate3d(${Math.round(sx)}px, ${Math.round(sy)}px, 0) translate(-50%, -100%)`;
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this.callbacks.onSelectNode?.(this.selectedNodeId === id ? null : id);
      });
      el.addEventListener("pointerenter", () => {
        this.hoveredNodeId = id;
        if (this.lastModel) this.applyLabelHierarchy(this.lastModel);
      });
      el.addEventListener("pointerleave", () => {
        if (this.hoveredNodeId === id) {
          this.hoveredNodeId = null;
          if (this.lastModel) this.applyLabelHierarchy(this.lastModel);
        }
      });
      const labelLen = this.nodeName(model, id).length;
      const pw = Math.max(82, labelLen * 11 + 42);
      const ph = 38;
      occupied.push({ left: sx - pw / 2, right: sx + pw / 2, top: sy - ph, bottom: sy });
      const [vx, vy] = this.toScreen(home.stand.x + 0.5, home.stand.y + 0.2);
      occupied.push({ left: vx - 38, right: vx + 38, top: vy - 68, bottom: vy + 24 });
    }

    const use = new Map<string, number>();
    for (const r of world.routes.values()) {
      for (const c of r.cells) use.set(key(c.x, c.y), (use.get(key(c.x, c.y)) ?? 0) + 1);
    }

    for (const [k, link] of model.links.entries()) {
      const cells = world.roadBetween(link.target, link.source);
      if (!cells || cells.length < 2) continue;

      const inner = cells.slice(1, -1);
      let best: Point[] = [];
      let run: Point[] = [];
      for (const c of inner) {
        run = use.get(key(c.x, c.y)) === 1 ? [...run, c] : [];
        if (run.length > best.length) best = run;
      }
      const byMiddle = (arr: Point[]) => {
        const mid = Math.floor(arr.length / 2);
        return arr
          .map((c, i) => [Math.abs(i - mid), c] as const)
          .sort((a, b) => a[0] - b[0])
          .map(([, c]) => c);
      };
      const rest = (inner.length ? inner : cells).filter((c) => !best.includes(c));
      const nudges = [
        [0, 0],
        [0, -0.95],
        [0, 0.95],
        [-1.3, 0],
        [1.3, 0],
        [0, -1.55],
        [0, 1.55],
      ];
      const candidates = [...byMiddle(best), ...byMiddle(rest)].flatMap((c) =>
        nudges.map(([dx, dy]) => ({ cell: { x: c.x + dx, y: c.y + dy }, base: c })),
      );

      const estW = 86;
      const estH = 28;
      let chosen = candidates[0] ?? { cell: cells[0], base: cells[0] };
      let least = Infinity;
      for (const cand of candidates) {
        const [sx, sy] = this.toScreen(cand.cell.x + 0.5, cand.cell.y + 0.5);
        const r: Rect = { left: sx - estW / 2, right: sx + estW / 2, top: sy - estH / 2, bottom: sy + estH / 2 };
        const covered = rectOverlap(r, occupied);
        if (covered < least) {
          least = covered;
          chosen = cand;
        }
        if (covered === 0) break;
      }

      const baseIdx = Math.max(0, cells.indexOf(chosen.base as never));
      const p0 = cells[Math.max(0, baseIdx - 1)];
      const p1 = cells[Math.min(cells.length - 1, baseIdx + 1)];
      const angleDeg = Math.round((Math.atan2(p1.y - p0.y, p1.x - p0.x) * 180) / Math.PI);

      const el = document.createElement("button");
      el.type = "button";
      el.className = "plaque";
      const svgNs = "http://www.w3.org/2000/svg";
      const arrowEl = document.createElementNS(svgNs, "svg");
      arrowEl.setAttribute("viewBox", "0 0 12 12");
      arrowEl.setAttribute("class", "plaque-arrow");
      arrowEl.style.transform = `rotate(${angleDeg}deg)`;
      const pathEl = document.createElementNS(svgNs, "path");
      pathEl.setAttribute("d", "M1.5 6h8M6 2.5L9.8 6 6 9.5");
      pathEl.setAttribute("fill", "none");
      pathEl.setAttribute("stroke", "currentColor");
      pathEl.setAttribute("stroke-width", "2.1");
      pathEl.setAttribute("stroke-linecap", "round");
      pathEl.setAttribute("stroke-linejoin", "round");
      arrowEl.append(pathEl);
      const textEl = document.createElement("span");
      el.append(arrowEl, textEl);
      this.layer.append(el);

      const [sx, sy] = this.toScreen(chosen.cell.x + 0.5, chosen.cell.y + 0.5);
      el.style.transform = `translate3d(${Math.round(sx)}px, ${Math.round(sy)}px, 0) translate(-50%, -50%)`;
      occupied.push({ left: sx - estW / 2, right: sx + estW / 2, top: sy - estH / 2, bottom: sy + estH / 2 });

      this.plaques.set(k, { el, arrowEl, textEl, cell: chosen.cell, angleDeg, source: link.source, target: link.target });
      this.updatePlaque(k, model, false, false);

      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this.callbacks.onSelectLink?.(this.selectedLinkKey === k ? null : k);
      });
    }

    this.applyLabelHierarchy(model);
    this.renderInspector(model, world);
  }

  private formatBalance(raw: string | undefined | null): { text: string; cls: "" | "plus" | "minus" | "zero" } {
    const bal = raw ?? "0";
    const sign = Number(bal);
    if (sign > 0) return { text: `+${fmtMoney(bal)}`, cls: "plus" };
    if (sign < 0) return { text: `−${fmtMoney(bal.replace("-", ""))}`, cls: "minus" };
    return { text: "0", cls: "zero" };
  }

  updatePlate(id: string, model: DisplayModel, syncInspector = true, allowTransition = true) {
    this.lastModel = model;
    const p = this.plates.get(id);
    const n = model.nodes.get(id);
    if (!p || !n) return;

    const isFrozen = model.frozen.has(id);
    const fmt = this.formatBalance(n.net_balance);

    if (allowTransition && !isFrozen && p.lastBal !== undefined && p.lastBal !== fmt.text) {
      p.prevBalShown = p.lastBal;
      if (p.changeTimer) clearTimeout(p.changeTimer);
      p.changeTimer = setTimeout(() => {
        p.prevBalShown = undefined;
        p.changeTimer = undefined;
        if (this.lastModel) this.updatePlate(id, this.lastModel, false, false);
      }, 3400);
    }
    p.lastBal = fmt.text;

    const nameSpan = document.createElement("span");
    nameSpan.className = "plate-name";
    nameSpan.textContent = this.nodeName(model, id);

    const small = document.createElement("small");
    if (isFrozen) {
      small.textContent = UI_TEXT[this.lang].paused;
    } else {
      if (fmt.cls) small.className = fmt.cls;
      if (p.prevBalShown) {
        const prevSpan = document.createElement("span");
        prevSpan.className = "bal-prev";
        prevSpan.textContent = `${p.prevBalShown} → `;
        small.append(prevSpan, document.createTextNode(fmt.text));
      } else {
        small.textContent = fmt.text;
      }
    }

    p.el.replaceChildren(nameSpan, small);
    p.el.classList.toggle("business", n.type === "business");
    p.el.classList.toggle("frozen", isFrozen);
    p.el.classList.toggle("just-changed", Boolean(p.prevBalShown));

    this.applyLabelHierarchy(model);
    if (syncInspector && this.selectedNodeId === id) this.refreshInspectorLive(model, true);
  }

  updatePlaque(k: string, model: DisplayModel, pulse = true, syncInspector = true) {
    this.lastModel = model;
    const p = this.plaques.get(k);
    const l = model.links.get(k);
    if (!p || !l) return;
    const used = Number(l.used ?? 0);
    p.textEl.textContent = `${fmtMoney(l.used)}/${fmtMoney(l.trust_limit)}`;
    p.el.classList.toggle("owed", used > 0);
    p.el.classList.toggle("frozen", l.status === "frozen");
    const debtor = this.nodeName(model, l.target);
    const creditor = this.nodeName(model, l.source);
    p.el.title =
      this.lang === "en"
        ? `Trust: ${creditor} → ${debtor} (limit ${fmtMoney(l.trust_limit)}, used ${fmtMoney(l.used)})`
        : `Доверие: ${creditor} → ${debtor} (лимит ${fmtMoney(l.trust_limit)}, занято ${fmtMoney(l.used)})`;
    this.applyLabelHierarchy(model);
    if (pulse) {
      p.el.classList.remove("pulse");
      void p.el.offsetWidth;
      p.el.classList.add("pulse");
    }
    if (
      syncInspector &&
      (this.selectedNodeId === l.source || this.selectedNodeId === l.target || this.selectedLinkKey === k)
    ) {
      this.refreshInspectorLive(model, true);
    }
  }

  setSelection(nodeId: string | null, linkK: string | null, model: DisplayModel, world: World | null) {
    if (world) this.lastWorld = world;
    this.lastModel = model;
    this.selectedNodeId = nodeId;
    this.selectedLinkKey = linkK;
    this.applyLabelHierarchy(model);
    this.renderInspector(model, this.lastWorld);
  }

  private applyLabelHierarchy(model: DisplayModel) {
    const nodeId = this.selectedNodeId;
    const linkK = this.selectedLinkKey;
    const hoverId = this.hoveredNodeId;
    const focus = this.sceneFocus;
    const hasSelection = nodeId !== null || linkK !== null;

    const relatedNodes = new Set<string>();
    if (nodeId) {
      relatedNodes.add(nodeId);
      for (const l of model.links.values()) {
        if (l.source === nodeId) relatedNodes.add(l.target);
        if (l.target === nodeId) relatedNodes.add(l.source);
      }
    } else if (linkK) {
      const l = model.links.get(linkK);
      if (l) {
        relatedNodes.add(l.source);
        relatedNodes.add(l.target);
      }
    }

    for (const [id, p] of this.plates.entries()) {
      const isSelected = id === nodeId;
      const isRelated = hasSelection && !isSelected && relatedNodes.has(id);
      const isSceneFrom = focus?.fromId === id;
      const isSceneTo = focus?.toId === id && focus.kind !== "refused";
      const isSceneRefused = focus?.toId === id && focus.kind === "refused";
      const isSceneRelay = Boolean(focus?.relayIds?.has(id));
      const inScene = isSceneFrom || isSceneTo || isSceneRefused || isSceneRelay || Boolean(focus?.actorIds.has(id));
      const justChanged = Boolean(p.prevBalShown);

      p.el.classList.toggle("selected", isSelected);
      p.el.classList.toggle("related", isRelated);
      p.el.classList.toggle("scene-from", isSceneFrom);
      p.el.classList.toggle("scene-to", isSceneTo);
      p.el.classList.toggle("scene-refused", isSceneRefused);
      p.el.classList.toggle("scene-relay", isSceneRelay);
      p.el.classList.toggle(
        "dimmed",
        (hasSelection && !relatedNodes.has(id) && !inScene && !justChanged) ||
          (Boolean(focus) && !hasSelection && !inScene && !justChanged && id !== hoverId),
      );
    }

    for (const [k, p] of this.plaques.entries()) {
      const incoming = nodeId != null && p.target === nodeId;
      const outgoing = nodeId != null && p.source === nodeId;
      const isLink = k === linkK;
      const hoverLinked = hoverId != null && (p.source === hoverId || p.target === hoverId);
      const sceneActive = Boolean(focus?.linkKeys?.has(k));
      const revealed = this.showAllPlaques || isLink || incoming || outgoing || hoverLinked || sceneActive;

      p.el.classList.toggle("selected", isLink);
      p.el.classList.toggle("incoming", incoming);
      p.el.classList.toggle("outgoing", outgoing);
      p.el.classList.toggle("hover-linked", hoverLinked);
      p.el.classList.toggle("scene-active", sceneActive);
      p.el.classList.toggle("revealed", revealed);
      p.el.classList.toggle(
        "dimmed",
        (hasSelection && !incoming && !outgoing && !isLink && !sceneActive) ||
          (Boolean(focus) && !hasSelection && !sceneActive && !hoverLinked),
      );
    }
  }

  /**
   * Render (or update in-place!) the bottom-left RPG Ledger inspector card.
   * When already open for the same villager/link, updates values surgically so open `<select>`, `<input>`,
   * focused buttons, avatar canvas, and action feedback banner are NEVER wiped out mid-interaction!
   */
  renderInspector(model: DisplayModel, world?: World | null) {
    const panel = this.inspectorEl;
    if (!panel) return;
    if (world) this.lastWorld = world;
    this.lastModel = model;

    if (!this.selectedLinkKey && !this.selectedNodeId) {
      this.closeInspectorDom();
      return;
    }

    if (
      (this.selectedNodeId && this.liveDom?.kind === "node" && this.liveDom.nodeId === this.selectedNodeId) ||
      (this.selectedLinkKey && this.liveDom?.kind === "link" && this.liveDom.linkKey === this.selectedLinkKey)
    ) {
      this.refreshInspectorLive(model, true);
      return;
    }

    if (this.selectedLinkKey) {
      const l = model.links.get(this.selectedLinkKey);
      if (!l) {
        this.closeInspectorDom();
        return;
      }
      panel.hidden = false;
      document.body.classList.add("inspector-open");
      panel.replaceChildren();
      const head = document.createElement("div");
      head.className = "insp-head";
      const grab = document.createElement("div");
      grab.className = "insp-grab";
      grab.dataset.dragHandle = "";
      grab.title = UI_TEXT[this.lang].dragHint;
      const grip = document.createElement("span");
      grip.className = "drag-grip";
      grip.setAttribute("aria-hidden", "true");
      const titleWrap = document.createElement("div");
      titleWrap.className = "insp-title";
      const titleEl = document.createElement("strong");
      titleWrap.append(titleEl);
      grab.append(grip, titleWrap);
      head.append(grab, this.makeCloseBtn());
      const bodyEl = document.createElement("div");
      bodyEl.className = "insp-body";
      panel.append(head, bodyEl);
      this.liveDom = { kind: "link", linkKey: this.selectedLinkKey, titleEl, bodyEl, prevVal: "" };
      this.refreshInspectorLive(model, false);
      this.dragManager?.keepInBounds(panel);
      return;
    }

    const id = this.selectedNodeId!;
    const node = model.nodes.get(id);
    if (!node) {
      this.closeInspectorDom();
      return;
    }

    panel.hidden = false;
    document.body.classList.add("inspector-open");
    panel.replaceChildren();

    const head = document.createElement("div");
    head.className = "insp-head";

    const grab = document.createElement("div");
    grab.className = "insp-grab";
    grab.dataset.dragHandle = "";
    grab.title = UI_TEXT[this.lang].dragHint;
    const grip = document.createElement("span");
    grip.className = "drag-grip";
    grip.setAttribute("aria-hidden", "true");
    grab.append(grip);

    const home = this.lastWorld?.homes.get(id);
    if (this.sheets && home) {
      const portrait = document.createElement("div");
      portrait.className = "insp-portrait";
      const cv = document.createElement("canvas");
      cv.width = SPRITE_W;
      cv.height = SPRITE_H;
      cv.className = "insp-avatar";
      const cctx = cv.getContext("2d");
      if (cctx) {
        cctx.imageSmoothingEnabled = false;
        drawTile(cctx, this.sheets, "v", (Math.abs(home.resident.place.sprite) % 12) * SPRITE_COLS, 0, 0);
      }
      portrait.append(cv);
      grab.append(portrait);
    }

    const titleWrap = document.createElement("div");
    titleWrap.className = "insp-title";
    const nameEl = document.createElement("strong");
    const roleEl = document.createElement("span");
    roleEl.className = "insp-role";
    titleWrap.append(nameEl, roleEl);

    const balBox = document.createElement("div");
    balBox.className = "insp-bal";
    const balLabelEl = document.createElement("small");
    const balValEl = document.createElement("b");
    balBox.append(balLabelEl, balValEl);

    grab.append(titleWrap, balBox);
    head.append(grab, this.makeCloseBtn());

    const body = document.createElement("div");
    body.className = "insp-body";
    const inWrap = document.createElement("div");
    const outWrap = document.createElement("div");
    body.append(inWrap, outWrap);

    let peerSelect: HTMLSelectElement | null = null;
    if (!model.frozen.has(id) && (this.callbacks.onSendPayment || this.callbacks.onSetTrustline)) {
      const actionsBuilt = this.makeActionsSection(id, model);
      if (actionsBuilt) {
        peerSelect = actionsBuilt.select;
        body.append(actionsBuilt.wrap);
      }
    }

    panel.append(head, body);
    this.liveDom = {
      kind: "node",
      nodeId: id,
      nameEl,
      roleEl,
      balLabelEl,
      balValEl,
      inWrap,
      outWrap,
      peerSelect,
      prevBalStr: "",
      prevLinkSnap: new Map(),
    };
    this.refreshInspectorLive(model, false);
    this.dragManager?.keepInBounds(panel);
  }

  /** Surgically update balance badge, role, trustline meters, and peer dropdown inside the open inspector card. */
  private refreshInspectorLive(model: DisplayModel, animateChanges: boolean) {
    if (!this.liveDom || !this.inspectorEl || this.inspectorEl.hidden) return;
    const t = UI_TEXT[this.lang];

    if (this.liveDom.kind === "link") {
      const l = model.links.get(this.liveDom.linkKey);
      if (!l) {
        this.closeInspectorDom();
        return;
      }
      const cred = this.nodeName(model, l.source);
      const debt = this.nodeName(model, l.target);
      this.liveDom.titleEl.textContent = `${debt} → ${cred}`;
      const usedNum = Math.max(0, Number(l.used ?? 0));
      const limNum = Math.max(0, Number(l.trust_limit ?? 0));
      const pct = limNum > 0 ? Math.min(100, Math.round((usedNum / limNum) * 100)) : 0;
      const valStr = `${fmtMoney(l.used)} / ${fmtMoney(l.trust_limit)}`;
      const changed = Boolean(this.liveDom.prevVal && this.liveDom.prevVal !== valStr);
      this.liveDom.prevVal = valStr;
      const rem = fmtMoney(l.available ?? String(Math.max(0, limNum - usedNum)));
      this.liveDom.bodyEl.innerHTML =
        `<div class="insp-row"><span>${t.whoTrusts}</span> <button type="button" class="chip" data-node="${l.source}">${escapeHtml(cred)} ▸</button></div>` +
        `<div class="insp-row"><span>${t.whomTrusted}</span> <button type="button" class="chip" data-node="${l.target}">${escapeHtml(debt)} ▸</button></div>` +
        `<div class="insp-item link-card${changed && animateChanges ? " insp-val-flash" : ""}">` +
        `<span>${t.usedLimit}</span>` +
        `<span class="insp-meter"><i class="insp-meter-fill ${usedNum > 0 ? "owed" : "incoming"}" style="width:${pct}%"></i></span>` +
        `<span class="insp-amt${usedNum > 0 ? " owed" : ""}">${valStr}</span></div>` +
        `<div class="insp-hint">${
          this.lang === "en"
            ? `${escapeHtml(debt)} can pay ${escapeHtml(cred)} up to ${rem} more on trust.`
            : `${escapeHtml(debt)} может заплатить ${escapeHtml(cred)} ещё на ${rem}.`
        }</div>`;
      this.bindNodeChips(this.liveDom.bodyEl);
      return;
    }

    const dom = this.liveDom;
    const id = dom.nodeId;
    const node = model.nodes.get(id);
    if (!node) {
      this.closeInspectorDom();
      return;
    }

    dom.nameEl.textContent = this.nodeName(model, id);
    const fmt = this.formatBalance(node.net_balance);
    const roleLabel = model.frozen.has(id) ? t.frozenRole : node.type === "business" ? t.bizRole : t.personRole;
    dom.roleEl.textContent = roleLabel;
    dom.balLabelEl.textContent = t.balance;
    dom.balValEl.className = fmt.cls === "plus" ? "plus" : fmt.cls === "minus" ? "minus" : "";
    if (dom.balValEl.textContent !== fmt.text) {
      dom.balValEl.textContent = fmt.text;
      if (animateChanges && dom.prevBalStr) this.flashEl(dom.balValEl.parentElement ?? dom.balValEl);
      dom.prevBalStr = fmt.text;
    }

    const incoming = [...model.links.values()].filter((l) => l.target === id);
    const outgoing = [...model.links.values()].filter((l) => l.source === id);
    const nextSnap = new Map<string, string>();

    dom.inWrap.replaceChildren(
      this.makeLinkSection(t.trustedBy, "incoming", incoming, (l) => l.source, model, t.emptyIn, dom.prevLinkSnap, nextSnap, animateChanges),
    );
    dom.outWrap.replaceChildren(
      this.makeLinkSection(t.trusts, "outgoing", outgoing, (l) => l.target, model, t.emptyOut, dom.prevLinkSnap, nextSnap, animateChanges),
    );
    dom.prevLinkSnap = nextSnap;
    this.bindNodeChips(dom.inWrap);
    this.bindNodeChips(dom.outWrap);

    if (dom.peerSelect) {
      const peers = model.orderedNodes().filter((n) => n.id !== id && !model.frozen.has(n.id));
      const curVal = dom.peerSelect.value || this.lastPeerByNode.get(id) || "";
      const currentIds = [...dom.peerSelect.options].map((o) => `${o.value}:${o.textContent}`).join("|");
      const nextIds = peers.map((p) => `${p.id}:${this.nodeName(model, p.id)}`).join("|");
      if (currentIds !== nextIds) {
        dom.peerSelect.replaceChildren();
        for (const p of peers) {
          const opt = document.createElement("option");
          opt.value = p.id;
          opt.textContent = this.nodeName(model, p.id);
          if (p.id === curVal) opt.selected = true;
          dom.peerSelect.append(opt);
        }
      }
    }
  }

  private flashEl(el: HTMLElement) {
    el.classList.remove("insp-val-flash");
    void el.offsetWidth;
    el.classList.add("insp-val-flash");
  }

  private closeInspectorDom() {
    this.liveDom = null;
    document.body.classList.remove("inspector-open");
    if (this.statusTimer) {
      clearTimeout(this.statusTimer);
      this.statusTimer = null;
    }
    if (this.inspectorEl) {
      this.inspectorEl.replaceChildren();
      this.inspectorEl.hidden = true;
    }
  }

  private makeActionsSection(
    id: string,
    model: DisplayModel,
  ): { wrap: HTMLElement; select: HTMLSelectElement } | null {
    const peers = model.orderedNodes().filter((n) => n.id !== id && !model.frozen.has(n.id));
    if (!peers.length) return null;
    const t = UI_TEXT[this.lang];

    const wrap = document.createElement("div");
    wrap.className = "insp-actions";
    const title = document.createElement("div");
    title.className = "insp-sec-title";
    title.textContent = t.actionsTitle;

    const controls = document.createElement("div");
    controls.className = "insp-form";

    const selectWrap = document.createElement("div");
    selectWrap.className = "insp-select-wrap";
    const select = document.createElement("select");
    select.className = "insp-peer";
    const savedPeer = this.lastPeerByNode.get(id);
    for (const p of peers) {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = this.nodeName(model, p.id);
      if (p.id === savedPeer) opt.selected = true;
      select.append(opt);
    }
    select.addEventListener("change", () => this.lastPeerByNode.set(id, select.value));
    selectWrap.append(select);

    const stepper = document.createElement("div");
    stepper.className = "insp-stepper";
    const minusBtn = document.createElement("button");
    minusBtn.type = "button";
    minusBtn.className = "step-btn";
    minusBtn.textContent = "−";
    minusBtn.setAttribute("aria-label", "−");

    const num = document.createElement("input");
    num.type = "number";
    num.className = "insp-num";
    num.min = "1";
    num.max = "9999";
    num.step = "5";
    num.value = this.lastAmount;
    num.addEventListener("input", () => (this.lastAmount = num.value));

    const plusBtn = document.createElement("button");
    plusBtn.type = "button";
    plusBtn.className = "step-btn";
    plusBtn.textContent = "+";
    plusBtn.setAttribute("aria-label", "+");

    const adjustAmount = (dir: -1 | 1) => {
      const cur = Math.max(0, Number(num.value) || 0);
      const step = cur >= 200 ? 25 : cur >= 50 ? 10 : 5;
      const next = Math.max(5, Math.min(9999, cur + dir * step));
      num.value = String(next);
      this.lastAmount = num.value;
    };
    minusBtn.addEventListener("click", () => adjustAmount(-1));
    plusBtn.addEventListener("click", () => adjustAmount(1));

    stepper.append(minusBtn, num, plusBtn);
    controls.append(selectWrap, stepper);

    const btns = document.createElement("div");
    btns.className = "insp-btns";
    const statusLine = document.createElement("div");
    statusLine.className = "insp-status";
    statusLine.hidden = true;

    const showFeedback = (text: string, kind: "ok" | "warn" | "err") => {
      if (this.statusTimer) clearTimeout(this.statusTimer);
      statusLine.className = `insp-status ${kind}`;
      statusLine.textContent = text;
      statusLine.hidden = false;
      this.flashEl(statusLine);
      if (this.inspectorEl) this.dragManager?.keepInBounds(this.inspectorEl);
      this.statusTimer = setTimeout(() => {
        statusLine.hidden = true;
        this.statusTimer = null;
      }, 4800);
    };

    const runAction = async (clickedBtn: HTMLButtonElement, fn: () => Promise<{ text: string; kind: "ok" | "warn" }>) => {
      for (const b of btns.querySelectorAll("button")) b.disabled = true;
      clickedBtn.classList.remove("insp-btn-fired");
      void clickedBtn.offsetWidth;
      clickedBtn.classList.add("insp-btn-fired");
      try {
        const res = await fn();
        showFeedback(res.text, res.kind);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        showFeedback(`⚠ ${msg}`, "err");
      } finally {
        for (const b of btns.querySelectorAll("button")) b.disabled = false;
      }
    };

    if (this.callbacks.onSendPayment) {
      const payBtn = document.createElement("button");
      payBtn.type = "button";
      payBtn.className = "insp-btn primary";
      payBtn.textContent = t.payBtn;
      payBtn.addEventListener("click", () => {
        const amt = Number(num.value);
        if (!(amt > 0)) return;
        const peerId = select.value;
        this.lastPeerByNode.set(id, peerId);
        const peerLabel = this.nodeName(model, peerId);
        const queued = Boolean(this.callbacks.isSceneBusy?.());
        const curText = UI_TEXT[this.lang];
        void runAction(payBtn, async () => {
          const out = await this.callbacks.onSendPayment!(id, peerId, amt.toFixed(2));
          if (out && !out.ok) {
            return { text: curText.fbPayNoRoute(fmtMoney(amt.toFixed(2)), peerLabel), kind: "warn" };
          }
          return {
            text: curText.fbPayOk(fmtMoney(amt.toFixed(2)), peerLabel, out?.hops ?? 1, queued),
            kind: "ok",
          };
        });
      });
      btns.append(payBtn);
    }

    if (this.callbacks.onSetTrustline) {
      const trustBtn = document.createElement("button");
      trustBtn.type = "button";
      trustBtn.className = "insp-btn";
      trustBtn.textContent = t.trustBtn;
      trustBtn.addEventListener("click", () => {
        const lim = Number(num.value);
        if (!(lim >= 0)) return;
        const peerId = select.value;
        this.lastPeerByNode.set(id, peerId);
        const peerLabel = this.nodeName(model, peerId);
        const exists = model.links.has(linkKey(id, peerId));
        const curText = UI_TEXT[this.lang];
        void runAction(trustBtn, async () => {
          await this.callbacks.onSetTrustline!(id, peerId, lim.toFixed(2), exists);
          return { text: curText.fbTrustOk(peerLabel, fmtMoney(lim.toFixed(2)), exists), kind: "ok" };
        });
      });
      btns.append(trustBtn);
    }

    if (this.callbacks.onTriggerClearing) {
      const clrBtn = document.createElement("button");
      clrBtn.type = "button";
      clrBtn.className = "insp-btn clear";
      clrBtn.textContent = t.clearBtn;
      clrBtn.addEventListener("click", () => {
        const curText = UI_TEXT[this.lang];
        void runAction(clrBtn, async () => {
          const out = await this.callbacks.onTriggerClearing!();
          if (out && !out.ok) return { text: curText.fbNoCycle, kind: "warn" };
          return { text: curText.fbClearOk(out?.clearedAmount), kind: "ok" };
        });
      });
      btns.append(clrBtn);
    }

    wrap.append(title, controls, btns, statusLine);
    return { wrap, select };
  }

  private makeCloseBtn(): HTMLButtonElement {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "insp-close";
    btn.textContent = "×";
    btn.title = this.lang === "en" ? "Close (Esc)" : "Закрыть (Esc)";
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      this.selectedNodeId = null;
      this.selectedLinkKey = null;
      this.closeInspectorDom();
      this.callbacks.onSelectNode?.(null);
    });
    return btn;
  }

  private makeLinkSection(
    heading: string,
    cls: "incoming" | "outgoing",
    links: readonly { source: string; target: string; used?: string | null; trust_limit?: string | null }[],
    peerOf: (l: { source: string; target: string }) => string,
    model: DisplayModel,
    emptyText: string,
    prevSnap: ReadonlyMap<string, string>,
    nextSnap: Map<string, string>,
    animateChanges: boolean,
  ): HTMLElement {
    const sec = document.createElement("div");
    sec.className = `insp-sec ${cls}`;
    const h = document.createElement("div");
    h.className = "insp-sec-title";
    h.innerHTML = `<span class="dot ${cls}"></span><span>${escapeHtml(heading)}</span><em class="insp-count">${links.length}</em>`;
    sec.append(h);
    if (!links.length) {
      const empty = document.createElement("div");
      empty.className = "insp-empty";
      empty.textContent = emptyText;
      sec.append(empty);
      return sec;
    }
    const list = document.createElement("div");
    list.className = "insp-list";
    for (const l of links) {
      const peerId = peerOf(l);
      const peerName = this.nodeName(model, peerId);
      const k = linkKey(l.source, l.target);
      const usedNum = Math.max(0, Number(l.used ?? 0));
      const limNum = Math.max(0, Number(l.trust_limit ?? 0));
      const pct = limNum > 0 ? Math.min(100, Math.round((usedNum / limNum) * 100)) : 0;
      const valStr = `${fmtMoney(l.used)}/${fmtMoney(l.trust_limit)}`;
      nextSnap.set(k, valStr);
      const changed = animateChanges && prevSnap.size > 0 && prevSnap.get(k) !== valStr;
      const row = document.createElement("div");
      row.className = `insp-item${changed ? " insp-val-flash" : ""}`;
      row.innerHTML =
        `<button type="button" class="chip" data-node="${peerId}">${escapeHtml(peerName)} <i class="chip-arr">▸</i></button>` +
        `<span class="insp-meter" title="${UI_TEXT[this.lang].debt}: ${fmtMoney(l.used)} / ${fmtMoney(l.trust_limit)}">` +
        `<i class="insp-meter-fill ${usedNum > 0 ? "owed" : cls}" style="width:${pct}%"></i></span>` +
        `<span class="insp-amt${usedNum > 0 ? " owed" : ""}">${fmtMoney(l.used)}<small>/${fmtMoney(l.trust_limit)}</small></span>`;
      list.append(row);
    }
    sec.append(list);
    return sec;
  }

  private bindNodeChips(root: HTMLElement) {
    for (const btn of root.querySelectorAll<HTMLButtonElement>("[data-node]")) {
      btn.addEventListener("click", () => {
        const nid = btn.dataset.node;
        if (nid) this.callbacks.onSelectNode?.(nid, true);
      });
    }
  }

  plaqueCell(k: string): Point | null {
    return this.plaques.get(k)?.cell ?? null;
  }

  bubble(
    speaker: string,
    at: () => Point,
    text: string,
    ms: number,
    now: number,
    lift = 2.05,
    idle = false,
  ): Promise<void> {
    this.hush(speaker, now);
    const el = document.createElement("div");
    el.className = `bubble${idle ? " idle" : ""}`;
    el.textContent = text;
    this.layer.append(el);
    return new Promise((done) => {
      const b: Bubble = {
        speaker,
        el,
        at,
        lift,
        until: now + ms,
        idle,
        halfW: 0,
        height: 0,
        done,
        lastX: NaN,
        lastY: NaN,
      };
      this.bubbles.set(speaker, b);
      this.place(b);
    });
  }

  canSpeak(speaker: string, now: number, quietMs: number) {
    return !this.bubbles.has(speaker) && now - (this.lastWords.get(speaker) ?? -Infinity) >= quietMs;
  }

  /** Immediately dismiss background idle chatter so story/manual scenes have 100% clean attention. */
  clearIdleBubbles() {
    const now = performance.now();
    for (const [speaker, b] of [...this.bubbles.entries()]) {
      if (b.idle) this.hush(speaker, now);
    }
  }

  clearBubbles() {
    const now = performance.now();
    for (const speaker of [...this.bubbles.keys()]) this.hush(speaker, now);
    this.lastWords.clear();
  }

  private hush(speaker: string, now: number) {
    const b = this.bubbles.get(speaker);
    if (!b) return;
    b.el.remove();
    this.bubbles.delete(speaker);
    this.lastWords.set(speaker, now);
    b.done();
  }

  float(tx: number, ty: number, text: string, kind: "plus" | "minus" | "info") {
    const el = document.createElement("div");
    el.className = `float ${kind}`;
    el.textContent = text;
    const [sx, sy] = this.toScreen(tx, ty);
    el.style.left = `${Math.round(sx)}px`;
    el.style.top = `${Math.round(sy)}px`;
    this.layer.append(el);
    const entry = { el, tx, ty };
    this.floats.add(entry);
    el.addEventListener("animationend", () => {
      this.floats.delete(entry);
      el.remove();
    });
  }

  caption(text: string | null) {
    this.currentCaptionText = text;
    this.renderCaption();
  }

  captionMeta(meta: CaptionMeta | null) {
    this.currentMeta = meta;
    this.renderCaption();
  }

  private renderCaption() {
    const text = this.currentCaptionText;
    if (!text) {
      this.captionEl.textContent = "";
      this.captionEl.hidden = true;
      return;
    }
    this.captionEl.hidden = false;
    this.captionEl.replaceChildren();
    const meta = this.currentMeta;
    const t = UI_TEXT[this.lang];
    const bar = document.createElement("div");
    bar.className = "caption-meta";
    const grab = document.createElement("div");
    grab.className = "caption-grab";
    grab.dataset.dragHandle = "";
    grab.title = t.dragHint;
    const grip = document.createElement("span");
    grip.className = "drag-grip";
    grip.setAttribute("aria-hidden", "true");
    grab.append(grip);

    if (meta && meta.total > 0) {
      const step = document.createElement("span");
      step.className = "caption-step";
      step.textContent = t.episode(meta.index, meta.total);
      const dots = document.createElement("span");
      dots.className = "caption-dots";
      for (let i = 1; i <= meta.total; i++) {
        const d = document.createElement("i");
        if (i < meta.index) d.className = "done";
        else if (i === meta.index) d.className = "active";
        dots.append(d);
      }
      grab.append(step, dots);
      bar.append(grab);
      if (meta.paused && this.callbacks.onNextEpisode) {
        const nextBtn = document.createElement("button");
        nextBtn.type = "button";
        nextBtn.className = "caption-next";
        nextBtn.textContent = t.next;
        nextBtn.addEventListener("click", () => this.callbacks.onNextEpisode?.());
        bar.append(nextBtn);
      }
    } else {
      bar.append(grab);
    }
    this.captionEl.append(bar);
    const p = document.createElement("span");
    p.className = "caption-text";
    p.textContent = text;
    this.captionEl.append(p);
    this.dragManager?.keepInBounds(this.captionEl);
  }

  tick(now: number) {
    for (const w of this.walkerTags.values()) this.placeWalkerTag(w);
    for (const b of [...this.bubbles.values()]) {
      if (now >= b.until) this.hush(b.speaker, now);
      else this.place(b);
    }
  }

  private placeWalkerTag(w: WalkerTag) {
    const p = w.at();
    const [sx, sy] = this.toScreen(p.x + 0.5, p.y + 1.02);
    const rx = Math.round(sx);
    const ry = Math.round(sy);
    if (rx === w.lastX && ry === w.lastY) return;
    w.lastX = rx;
    w.lastY = ry;
    w.el.style.transform = `translate3d(${rx}px, ${ry}px, 0) translate(-50%, 3px)`;
  }

  private place(b: Bubble) {
    const p = b.at();
    const [sx, sy] = this.toScreen(p.x + 0.5, p.y - b.lift + 0.35);
    if (!b.halfW) {
      b.halfW = Math.max(48, Math.round((b.el.offsetWidth || 140) / 2));
      b.height = Math.max(30, b.el.offsetHeight || 36);
    }
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 720;
    const rx = Math.max(12 + b.halfW, Math.min(vw - 12 - b.halfW, Math.round(sx)));
    const ry = Math.max(58 + b.height, Math.min(vh - 18, Math.round(sy)));
    if (rx === b.lastX && ry === b.lastY) return;
    b.lastX = rx;
    b.lastY = ry;
    b.el.style.transform = `translate3d(${rx}px, ${ry}px, 0) translate(-50%, -100%)`;
  }
}

function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}
