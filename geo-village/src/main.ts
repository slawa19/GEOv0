// Entry: wires a data source (live run or a recording) to `WorldStore` (canonical truth), `DisplayModel` (animated
// view), the RPG village map, interactive camera, road trust/clearing effects, director, narrator, WebAudio SFX,
// RU/EN localization, and player controls.
//
//   /                 live: follows a run on the backend behind the proxy (or auto-replay on standalone Node demo host)
//   /?mode=replay     offline: plays a recorded run from public/data/recordings/ through the same pipeline

import "./styles.css";
import { SimulatorApi } from "./api/simulatorApi";
import { SoundEffects } from "./audio/sfx";
import { Ambient } from "./chatter/ambient";
import { displayScenarioTitle } from "./chatter/names";
import { PhraseBank, setMomentBank, type Lang, type PhraseFile } from "./chatter/phrases";
import type { ConnectionState, Recording, RunStatus, RunStatusEvent, ScenarioDetail, VillageSource } from "./core/types";
import { Director, type Stage } from "./director/director";
import { ReplaySource } from "./offline/replaySource";
import { Villager, type Sparkle, type Token } from "./render/actors";
import { attachCameraInput, Camera } from "./render/camera";
import { WindowDragManager } from "./render/draggable";
import { Overlay } from "./render/overlay";
import { drawRoadEffects } from "./render/roadEffects";
import { drawWindmills, drawWorldAmbience, loadSheets, renderTileLayer, type Sheets } from "./render/tileLayer";
import { LiveSource } from "./session/liveSource";
import { WorldStore } from "./state/worldStore";
import { StoryTeller } from "./story/storyTeller";
import { placeResidents } from "./village/layout";
import { DisplayModel } from "./village/model";
import { assetUrl, TILE } from "./village/tiles";
import { buildWorld, type World } from "./village/world";

declare global {
  interface Window {
    __VILLAGE_DEFAULT_MODE__?: "live" | "replay";
  }
}

const DEFAULT_SCENARIO = "community-story-10";
const SCENARIO_LABELS: Record<Lang, Record<string, string>> = {
  ru: {
    "community-story-10": "История общины (10)",
    "clearing-demo-10": "Демо клиринга (10)",
    "riverside-town-50-realistic-v2": "Речной городок (50)",
    "greenfield-village-100-realistic-v2": "Большое село (100)",
  },
  en: {
    "community-story-10": "Community Story (10)",
    "clearing-demo-10": "Clearing Demo (10)",
    "riverside-town-50-realistic-v2": "Riverside Town (50)",
    "greenfield-village-100-realistic-v2": "Greenfield Village (100)",
  },
};

const HUD_TEXT = {
  ru: {
    pause: "Пауза",
    resume: "Дальше",
    restart: "Заново",
    toLive: "Вживую",
    toReplay: "Запись",
    plaquesHint: "Показать все лимиты доверия на дорогах",
    hintHtml:
      '<span class="hint-item"><kbd>ЛКМ</kbd> житель / дорога</span>' +
      '<span class="hint-dot">·</span>' +
      '<span class="hint-item"><kbd>Тянуть</kbd> карта</span>' +
      '<span class="hint-dot">·</span>' +
      '<span class="hint-item"><kbd>Колесо</kbd> зум</span>',
    sub: (n: number, l: number) => `${n} жителей · ${l} линий доверия`,
    conn: {
      connecting: "подключаюсь…",
      live: "в эфире",
      reconnecting: "переподключаюсь…",
      offline: "завершено",
      error: "нет связи",
    } as Record<ConnectionState, string>,
    replayPrefix: "запись",
  },
  en: {
    pause: "Pause",
    resume: "Continue",
    restart: "Restart",
    toLive: "Live",
    toReplay: "Replay",
    plaquesHint: "Show all road trust limits",
    hintHtml:
      '<span class="hint-item"><kbd>Click</kbd> villager / road</span>' +
      '<span class="hint-dot">·</span>' +
      '<span class="hint-item"><kbd>Drag</kbd> pan</span>' +
      '<span class="hint-dot">·</span>' +
      '<span class="hint-item"><kbd>Wheel</kbd> zoom</span>',
    sub: (n: number, l: number) => `${n} villagers · ${l} trust lines`,
    conn: {
      connecting: "connecting…",
      live: "live",
      reconnecting: "reconnecting…",
      offline: "finished",
      error: "offline",
    } as Record<ConnectionState, string>,
    replayPrefix: "replay",
  },
} as const;

const standaloneDemo = import.meta.env.VITE_STANDALONE_DEMO === "1" || window.__VILLAGE_DEFAULT_MODE__ === "replay";
const params = new URLSearchParams(location.search);
const modeParam = params.get("mode");
const mode: "live" | "replay" = modeParam === "replay" || (modeParam !== "live" && standaloneDemo) ? "replay" : "live";
let lang: Lang = params.get("lang") === "en" ? "en" : "ru";
let currentScenarioId = params.get("scenario") || DEFAULT_SCENARIO;

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const stageEl = document.querySelector<HTMLElement>(".stage")!;
const hintEl = document.querySelector<HTMLElement>(".hint")!;
const canvas = $<HTMLCanvasElement>("world");
const ctx = canvas.getContext("2d")!;
const captionPanelEl = $("caption");
const inspectorPanelEl = $("inspector");
const overlay = new Overlay($("labels"), captionPanelEl, inspectorPanelEl);
const dragManager = new WindowDragManager(stageEl);
dragManager.register(captionPanelEl);
dragManager.register(inspectorPanelEl);
overlay.setDragManager(dragManager);
const connEl = $("conn");
const scenarioSelect = $<HTMLSelectElement>("scenario");
const playBtn = $<HTMLButtonElement>("play");
const speedSelect = $<HTMLSelectElement>("speed");
const restartBtn = $<HTMLButtonElement>("restart");
const zoomInBtn = $<HTMLButtonElement>("zoom-in");
const zoomOutBtn = $<HTMLButtonElement>("zoom-out");
const zoomFitBtn = $<HTMLButtonElement>("zoom-fit");
const plaquesBtn = $<HTMLButtonElement>("plaques-toggle");
const muteBtn = $<HTMLButtonElement>("mute");
const langBtn = $<HTMLButtonElement>("lang");
const modeLink = $<HTMLAnchorElement>("mode");

const camera = new Camera();
const sfx = new SoundEffects();
const worldStore = new WorldStore();
const phraseCache = new Map<Lang, PhraseFile>();

let sheets: Sheets;
let phraseBank: PhraseBank;
let participantIds: string[] = [];
let world: World | null = null;
let tileLayer: HTMLCanvasElement | null = null;
let story: StoryTeller | null = null;
let rawScenarioTitle: string | null = null;
let status: RunStatus | RunStatusEvent | null = null;
let lastConnState: ConnectionState = "connecting";
let pausedSince = 0;
let resumeSent = false;
let autoplay = true;
let playbackSpeed = 1;
let source: VillageSource | null = null;
let selectedNodeId: string | null = null;
let selectedLinkKey: string | null = null;

function reconcileWithTruth() {
  const diff = worldStore.reconcile(stage.model);
  if (diff.topologyChanged) {
    rebuild(false);
    return;
  }
  for (const id of diff.nodeIds) overlay.updatePlate(id, stage.model);
  for (const k of diff.linkKeys) overlay.updatePlaque(k, stage.model, false);
}

const stage: Stage = {
  world: null as unknown as World,
  model: new DisplayModel(),
  villagers: new Map<string, Villager>(),
  tokens: new Set<Token>(),
  effects: new Set<Sparkle>(),
  overlay,
  sfx,
  lang: () => lang,
  activeRoute: null,
  clearingRing: null,
  sceneFocus: null,
  onFocus: (cell) => camera.focusOn(cell),
  onSettled: () => reconcileWithTruth(),
  now: () => performance.now(),
  rebuild: () => rebuild(false),
};
const director = new Director(stage);
let ambient: Ambient | null = null;

// ---- selection & manual actions ----

function selectNode(nodeId: string | null, jump = false) {
  selectedNodeId = nodeId;
  selectedLinkKey = null;
  overlay.setSelection(selectedNodeId, null, stage.model, world);
  if (jump && nodeId && world) {
    const h = world.homes.get(nodeId);
    if (h) {
      camera.centerOnTile(h.x + h.w / 2, h.y + h.h / 2, world);
      overlay.syncPositions();
    }
  }
}

function selectLink(linkK: string | null) {
  selectedLinkKey = linkK;
  selectedNodeId = null;
  overlay.setSelection(null, selectedLinkKey, stage.model, world);
}

overlay.setCallbacks({
  onSelectNode: (id, jump) => selectNode(id, jump),
  onSelectLink: (k) => selectLink(k),
  onNextEpisode: () => stepForward(),
  isSceneBusy: () => !director.idle,
  onSendPayment: async (fromPid, toPid, amount) => {
    if (!source?.sendPayment) return;
    return source.sendPayment(fromPid, toPid, amount);
  },
  onSetTrustline: async (fromPid, toPid, limit, exists) => {
    if (!source?.setTrustline) return;
    return source.setTrustline(fromPid, toPid, limit, exists);
  },
  onTriggerClearing: async () => {
    if (!source?.triggerClearing) return;
    return source.triggerClearing();
  },
});

// ---- map build & camera ----

function rebuild(resetView: boolean) {
  const vw = window.innerWidth;
  const vh = window.innerHeight;

  const residents = placeResidents(stage.model.orderedNodes(), participantIds, stage.model.frozen);
  const links = [...stage.model.links.values()].map((l) => ({ source: l.source, target: l.target }));
  const targetScale = resetView
    ? camera.pickDefaultScale(vw, vh, CORE_FALLBACK(residents).w, CORE_FALLBACK(residents).h)
    : camera.scale;
  world = buildWorld(residents, links, vw, vh, targetScale, TILE);
  stage.world = world;
  tileLayer = renderTileLayer(world, sheets);

  if (resetView || camera.vw === 0) camera.fit(world, vw, vh);
  else camera.resize(world, vw, vh);

  const syncLabelScale = () => {
    const s = Math.max(0.92, Math.min(1.45, camera.scale / 2.75));
    document.documentElement.style.setProperty("--label-scale", s.toFixed(3));
  };
  syncLabelScale();
  overlay.setView((tx, ty) => {
    syncLabelScale();
    return camera.toScreen(tx, ty);
  });

  for (const id of [...stage.villagers.keys()]) if (!world.homes.has(id)) stage.villagers.delete(id);
  for (const home of world.homes.values()) {
    let v = stage.villagers.get(home.resident.id);
    if (!v) {
      v = new Villager(home.resident.id, home.resident.place.sprite, home.stand);
      stage.villagers.set(v.id, v);
    }
    v.home = home.stand;
    if (resetView || !v.moving) v.place(home.stand);
    v.hidden = home.resident.frozen;
  }
  if (resetView) {
    stage.tokens.clear();
    stage.effects.clear();
  }
  if (selectedNodeId && !stage.model.nodes.has(selectedNodeId)) selectedNodeId = null;
  if (selectedLinkKey && !stage.model.links.has(selectedLinkKey)) selectedLinkKey = null;
  overlay.build(world, stage.model);
  updateSubtitle();
}

function CORE_FALLBACK(residents: readonly { place: { x: number; y: number } }[]) {
  let w = 38;
  let h = 24;
  for (const r of residents) {
    w = Math.max(w, r.place.x + 7);
    h = Math.max(h, r.place.y + 7);
  }
  return { w, h };
}

// ---- simulation & render loop ----

let last = performance.now();

function stepSimulation(dt: number, now: number) {
  for (const v of stage.villagers.values()) v.update(dt);
  for (const t of stage.tokens) t.update(dt);
  if (camera.tick(dt, now, world)) overlay.syncPositions();
  overlay.tick(now);
  story?.tick(now);
  ambient?.tick(now);
  maybeResume(now);
}

function frame(now: number) {
  const dt = Math.min(0.1, (now - last) / 1000);
  last = now;
  stepSimulation(dt, now);

  const dpr = window.devicePixelRatio || 1;
  const cw = Math.round(camera.vw * dpr);
  const ch = Math.round(camera.vh * dpr);
  if (canvas.width !== cw || canvas.height !== ch) {
    canvas.width = cw;
    canvas.height = ch;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.imageSmoothingEnabled = false;
  ctx.fillStyle = "rgb(14, 34, 22)";
  ctx.fillRect(0, 0, camera.vw, camera.vh);

  if (tileLayer && world) {
    ctx.drawImage(tileLayer, camera.left, camera.top, tileLayer.width * camera.scale, tileLayer.height * camera.scale);
    ctx.save();
    ctx.translate(camera.left, camera.top);
    ctx.scale(camera.scale, camera.scale);
    ctx.imageSmoothingEnabled = false;

    drawWorldAmbience(ctx, world, now);
    const focus = stage.sceneFocus ?? null;
    drawRoadEffects(ctx, world, stage.model, {
      now,
      selectedNodeId,
      selectedLinkKey,
      activeRoute: stage.activeRoute ?? null,
      clearingRing: stage.clearingRing ?? null,
      sceneFocus: focus,
    });
    drawWindmills(ctx, world, now);

    const people = [...stage.villagers.values()].sort((a, b) => a.y - b.y);
    for (const v of people) {
      const spotlight = focus?.actorIds.has(v.id)
        ? "actor"
        : focus?.toId === v.id
          ? focus.kind === "refused"
            ? "refused-target"
            : "target"
          : null;
      v.draw(ctx, sheets, now, v.id === selectedNodeId, spotlight);
    }
    for (const t of stage.tokens) t.draw(ctx, sheets, now);
    for (const e of stage.effects) if (!e.draw(ctx, now)) stage.effects.delete(e);
    ctx.restore();
  }

  requestAnimationFrame(frame);
}

setInterval(() => {
  if (!document.hidden) return;
  const now = performance.now();
  const dt = Math.min(0.12, (now - last) / 1000);
  last = now;
  stepSimulation(dt, now);
}, 100);

function maybeResume(now: number) {
  if (!source || !autoplay || !pausedSince || resumeSent) return;
  const minPause = 1100 / Math.max(0.5, playbackSpeed);
  if (!director.idle || (story && !story.settled(now)) || now - pausedSince < minPause) return;
  resumeSent = true;
  source.resume().catch((e) => {
    console.warn("resume failed", e);
    resumeSent = false;
  });
}

function stepForward() {
  autoplay = true;
  playBtn.textContent = HUD_TEXT[lang].pause;
  story?.hurry(performance.now());
  if (source && status?.state === "paused") {
    resumeSent = true;
    void source
      .resume()
      .catch(console.warn)
      .finally(() => (resumeSent = false));
  }
}

// ---- localization, audio & HUD ----

async function loadPhrasesFor(l: Lang): Promise<PhraseFile> {
  const cached = phraseCache.get(l);
  if (cached) return cached;
  const file = (await fetch(assetUrl(`data/phrases.${l}.json`)).then((r) => r.json())) as PhraseFile;
  phraseCache.set(l, file);
  return file;
}

async function applyLanguage(nextLang: Lang) {
  lang = nextLang;
  document.documentElement.lang = lang;
  langBtn.textContent = lang.toUpperCase();
  const file = await loadPhrasesFor(lang);
  setMomentBank(file.moments);
  phraseBank?.setLines(file.phrases);
  story?.setLang(lang);
  overlay.setLang(lang, stage.model, world);

  const t = HUD_TEXT[lang];
  $("title").textContent =
    SCENARIO_LABELS[lang][currentScenarioId]?.replace(/\s*\(.*\)\s*$/, "") ??
    displayScenarioTitle(rawScenarioTitle, lang);
  playBtn.textContent = autoplay ? t.pause : t.resume;
  restartBtn.textContent = t.restart;
  plaquesBtn.title = t.plaquesHint;
  hintEl.innerHTML = t.hintHtml;
  syncModeLink();
  setConnection(lastConnState);
  updateSubtitle();
  for (const opt of scenarioSelect.options) {
    const label = SCENARIO_LABELS[lang][opt.value];
    if (label) opt.textContent = mode === "replay" ? `${label}` : label;
  }
}

function updateSubtitle() {
  if (!stage.model.nodes.size) return;
  $("subtitle").textContent = HUD_TEXT[lang].sub(stage.model.nodes.size, stage.model.links.size);
}

function syncModeLink() {
  if (standaloneDemo && mode === "replay") {
    modeLink.hidden = true;
    return;
  }
  modeLink.hidden = false;
  const next = new URLSearchParams(location.search);
  if (mode === "replay") next.set("mode", "live");
  else next.set("mode", "replay");
  if (lang === "en") next.set("lang", "en");
  else next.delete("lang");
  const qs = next.toString();
  modeLink.href = qs ? `${location.pathname}?${qs}` : location.pathname;
  modeLink.textContent = mode === "replay" ? HUD_TEXT[lang].toLive : HUD_TEXT[lang].toReplay;
}

function setConnection(state: ConnectionState, detail?: string) {
  lastConnState = state;
  const t = HUD_TEXT[lang];
  connEl.textContent =
    mode === "replay" ? (state === "live" ? t.replayPrefix : `${t.replayPrefix}: ${t.conn[state]}`) : t.conn[state];
  connEl.dataset.state = state;
  if (state === "error" && detail) {
    overlay.captionMeta(null);
    overlay.caption(
      lang === "en"
        ? `Backend unreachable: ${detail}. Start GEOv0 in Docker (see README) or switch to Replay.`
        : `Нет связи с движком: ${detail}. Запустите бэкенд в Docker (см. README) или нажмите «Запись» вверху.`,
    );
  }
}

function setStatus(s: RunStatus | RunStatusEvent) {
  status = s;
  story?.onStatus(s);
  if (s.state === "paused" && !s.pause_reason) {
    if (!pausedSince) pausedSince = performance.now();
  } else {
    pausedSince = 0;
    resumeSent = false;
  }
  playBtn.textContent = autoplay ? HUD_TEXT[lang].pause : HUD_TEXT[lang].resume;
}

playBtn.addEventListener("click", () => {
  if (!source) return;
  if (autoplay) {
    autoplay = false;
    if (status?.state === "running") void source.pause().catch(console.warn);
  } else {
    stepForward();
  }
  playBtn.textContent = autoplay ? HUD_TEXT[lang].pause : HUD_TEXT[lang].resume;
});

restartBtn.addEventListener("click", () => {
  if (!source) return;
  restartBtn.disabled = true;
  autoplay = true;
  playBtn.textContent = HUD_TEXT[lang].pause;
  void source
    .restart()
    .catch((e) => overlay.caption(`Не удалось начать заново: ${e instanceof Error ? e.message : e}`))
    .finally(() => (restartBtn.disabled = false));
});

speedSelect.addEventListener("change", () => {
  const v = Number(speedSelect.value) || 1;
  playbackSpeed = v;
  director.userSpeed = v;
  if (story) story.speed = v;
  if (source instanceof ReplaySource) source.setSpeed(v);
});

scenarioSelect.addEventListener("change", () => {
  const nextId = scenarioSelect.value;
  if (!nextId || nextId === currentScenarioId) return;
  currentScenarioId = nextId;
  void bootScenario(currentScenarioId);
});

plaquesBtn.addEventListener("click", () => {
  const next = !overlay.showingAllPlaques;
  overlay.setShowAllPlaques(next, stage.model);
  plaquesBtn.setAttribute("aria-pressed", String(next));
});

muteBtn.addEventListener("click", () => {
  const on = sfx.toggle();
  muteBtn.textContent = on ? "🔊" : "🔇";
  muteBtn.setAttribute("aria-pressed", String(on));
});

langBtn.addEventListener("click", () => {
  void applyLanguage(lang === "ru" ? "en" : "ru");
});

zoomInBtn.addEventListener("click", () => {
  camera.zoomAt(1.25, camera.vw / 2, camera.vh / 2, world);
  overlay.syncPositions();
});
zoomOutBtn.addEventListener("click", () => {
  camera.zoomAt(1 / 1.25, camera.vw / 2, camera.vh / 2, world);
  overlay.syncPositions();
});
zoomFitBtn.addEventListener("click", () => {
  if (!world) return;
  camera.autoFollow = true;
  camera.fit(world, window.innerWidth, window.innerHeight, true);
  overlay.syncPositions();
});

window.addEventListener("keydown", (e) => {
  if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) return;
  if (e.key === "Escape") selectNode(null);
  else if (e.key === "=" || e.key === "+") {
    camera.zoomAt(1.2, camera.vw / 2, camera.vh / 2, world);
    overlay.syncPositions();
  } else if (e.key === "-") {
    camera.zoomAt(1 / 1.2, camera.vw / 2, camera.vh / 2, world);
    overlay.syncPositions();
  }
});

attachCameraInput(canvas, camera, {
  getWorld: () => world,
  onChange: () => overlay.syncPositions(),
  onTap: (clientX, clientY) => {
    if (!world) return;
    const t = camera.toTile(clientX, clientY);
    let hitId: string | null = null;
    let bestDist = Infinity;
    for (const v of stage.villagers.values()) {
      if (v.hidden) continue;
      const dx = Math.abs(t.x - (v.x + 0.5));
      const dy = t.y - v.y;
      if (dx <= 0.85 && dy >= -1.1 && dy <= 1.05) {
        const d = Math.hypot(dx, dy);
        if (d < bestDist) {
          bestDist = d;
          hitId = v.id;
        }
      }
    }
    if (!hitId) {
      for (const h of world.homes.values()) {
        if (t.x >= h.x - 0.15 && t.x <= h.x + h.w + 0.15 && t.y >= h.y - 0.25 && t.y <= h.y + h.h + 0.35) {
          hitId = h.resident.id;
          break;
        }
      }
    }
    selectNode(hitId && hitId === selectedNodeId ? null : hitId);
  },
});

if (import.meta.env.DEV) {
  Object.assign(window, {
    __village: {
      stage,
      worldStore,
      director,
      camera,
      sfx,
      selectNode,
      selectLink,
      get story() {
        return story;
      },
      get source() {
        return source;
      },
      get state() {
        return {
          status,
          pausedSince,
          resumeSent,
          autoplay,
          playbackSpeed,
          lang,
          selectedNodeId,
          selectedLinkKey,
          now: performance.now(),
        };
      },
    },
  });
}

// ---- scenario loading & boot ----

async function loadTemplateIds(scenarioId: string): Promise<string[]> {
  try {
    const r = await fetch(assetUrl(`data/${scenarioId}.json`));
    if (!r.ok) return [];
    const data = (await r.json()) as { participants?: { id: string }[] };
    return Array.isArray(data.participants) ? data.participants.map((p) => p.id) : [];
  } catch {
    return [];
  }
}

interface RecordingEntry {
  scenario_id: string;
  name?: { ru?: string; en?: string } | string;
}

async function populateScenarioMenu() {
  if (mode === "replay") {
    let items: RecordingEntry[] = [];
    // Prefer dynamic list from Node.js demo server (`/api/demo/recordings`), falling back to static `index.json`
    for (const url of [assetUrl("api/demo/recordings/"), assetUrl("data/recordings/index.json")]) {
      try {
        const r = await fetch(url);
        if (r.ok) {
          const body = (await r.json()) as { items?: RecordingEntry[] };
          if (Array.isArray(body.items) && body.items.length) {
            items = body.items;
            break;
          }
        }
      } catch {
        // Ignore and try fallback
      }
    }
    if (!items.length) items = [{ scenario_id: DEFAULT_SCENARIO }];
    scenarioSelect.innerHTML = "";
    for (const it of items) {
      const opt = document.createElement("option");
      opt.value = it.scenario_id;
      const customName = typeof it.name === "object" ? it.name?.[lang] ?? it.name?.ru : it.name;
      opt.textContent = SCENARIO_LABELS[lang][it.scenario_id] ?? customName ?? it.scenario_id;
      scenarioSelect.append(opt);
    }
    scenarioSelect.disabled = items.length <= 1;
    if ([...scenarioSelect.options].some((o) => o.value === currentScenarioId)) {
      scenarioSelect.value = currentScenarioId;
    } else {
      currentScenarioId = scenarioSelect.options[0].value;
    }
    return;
  }

  try {
    const api = new SimulatorApi();
    const items = await api.listScenarios();
    if (!items.length) return;
    scenarioSelect.disabled = false;
    scenarioSelect.innerHTML = "";
    for (const s of items) {
      const opt = document.createElement("option");
      opt.value = s.scenario_id;
      const cleanName = s.name ? s.name.replace(/\s*\(.*\)\s*$/, "") : "";
      opt.textContent = SCENARIO_LABELS[lang][s.scenario_id] ?? (cleanName || s.scenario_id);
      scenarioSelect.append(opt);
    }
    if ([...scenarioSelect.options].some((o) => o.value === currentScenarioId)) {
      scenarioSelect.value = currentScenarioId;
    } else if (scenarioSelect.options.length > 0) {
      currentScenarioId = scenarioSelect.options[0].value;
    }
  } catch {
    // Backend may be offline initially; LiveSource.start() will report connection state.
  }
}

async function bootScenario(scenarioId: string) {
  source?.dispose();
  source = null;
  director.reset();
  selectNode(null);
  autoplay = true;
  playBtn.textContent = HUD_TEXT[lang].pause;
  pausedSince = 0;
  resumeSent = false;

  participantIds = await loadTemplateIds(scenarioId);

  if (mode === "replay") {
    const recUrl = assetUrl(`data/recordings/${scenarioId}.json`);
    const recording = (await fetch(recUrl).then((r) => {
      if (!r.ok) throw new Error(`нет записи ${recUrl}`);
      return r.json();
    })) as Recording;
    source = new ReplaySource({
      recording,
      speed: playbackSpeed,
      maxGapMs: 700,
      getModel: () => worldStore.model,
    });
  } else {
    source = new LiveSource({ scenarioId });
  }

  source.on("scenario", (d: ScenarioDetail) => {
    if (d.scenario_id && d.scenario_id !== currentScenarioId) {
      currentScenarioId = d.scenario_id;
      if ([...scenarioSelect.options].some((o) => o.value === d.scenario_id)) scenarioSelect.value = d.scenario_id;
      void loadTemplateIds(d.scenario_id).then((ids) => {
        if (ids.length) {
          participantIds = ids;
          if (world) rebuild(false);
        }
      });
    }
    rawScenarioTitle = d.name ?? null;
    $("title").textContent =
      SCENARIO_LABELS[lang][d.scenario_id]?.replace(/\s*\(.*\)\s*$/, "") ??
      displayScenarioTitle(rawScenarioTitle, lang);
    story = new StoryTeller(overlay, d.episodes ?? [], lang);
    story.speed = playbackSpeed;
  });

  source.on("snapshot", (snap) => {
    worldStore.resetFromSnapshot(snap);
    stage.model = DisplayModel.fromSnapshot(snap);
    director.reset();
    story?.reset();
    stage.villagers.clear();
    stage.tokens.clear();
    stage.effects.clear();
    overlay.clearBubbles();
    ambient?.reset();
    pausedSince = 0;
    resumeSent = false;
    rebuild(true);
  });

  source.on("event", (ev) => {
    worldStore.applyEvent(ev);
    if (ev.type === "run_status") setStatus(ev);
    else {
      const isManualLocal = ev.event_id.includes("_900");
      director.push(ev, isManualLocal);
    }
  });
  source.on("status", setStatus);
  source.on("connection", setConnection);

  await source.start();
}

async function main() {
  const [loadedSheets, phraseFile] = await Promise.all([
    loadSheets(),
    loadPhrasesFor(lang),
    document.fonts.load('16px "Pixelify Sans"'),
  ]);
  sheets = loadedSheets;
  overlay.setSheets(sheets);
  setMomentBank(phraseFile.moments);
  phraseBank = new PhraseBank(phraseFile.phrases);
  ambient = new Ambient(stage, phraseBank, () => director.idle);
  await applyLanguage(lang);

  let pendingResize = 0;
  window.addEventListener("resize", () => {
    cancelAnimationFrame(pendingResize);
    pendingResize = requestAnimationFrame(() => {
      if (!world) return;
      camera.resize(world, window.innerWidth, window.innerHeight);
      overlay.syncPositions();
      dragManager.keepAllInBounds();
    });
  });

  stageEl.addEventListener("pointerdown", () => stageEl.classList.add("dragging"));
  window.addEventListener("pointerup", () => stageEl.classList.remove("dragging"));

  requestAnimationFrame(frame);
  await populateScenarioMenu();
  await bootScenario(currentScenarioId);
}

main().catch((err) => {
  console.error(err);
  setConnection("error", err instanceof Error ? err.message : String(err));
});
