// Dynamic road visualizations drawn on the world canvas between the ground and the villagers:
//   1. Directional chevrons on every active road pointing in payment/IOU flow direction (`target -> source`:
//      who can pay / who owes -> who trusts / who is owed), matching the direction villagers walk with coins!
//   2. Selected villager / link highlight: green = selected villager can pay out / is trusted,
//      sky-blue = others can pay selected villager / selected villager trusts them (offset side-by-side when mutual A<->B)
//   3. Active multi-hop payment route glow (`tx.updated`), flowing `payer -> payee`
//   4. Luminous golden clearing ring (`clearing.done`), flowing around the cycle in the dancers' walk direction

import type { EdgeRef } from "../core/types";
import { DisplayModel, linkKey } from "../village/model";
import { TILE } from "../village/tiles";
import { pairKey, type Cell, type World } from "../village/world";

export interface ClearingRingEffect {
  legs: Cell[][];
  edges: EdgeRef[];
  born: number;
  until: number;
}

export interface ActiveRouteEffect {
  legs: Cell[][];
  born: number;
}

export interface SceneFocus {
  kind: "payment" | "refused" | "clearing" | "topology";
  actorIds: Set<string>;
  fromId?: string;
  toId?: string;
  relayIds?: Set<string>;
  linkKeys?: Set<string>;
  born: number;
}

export interface SampledChevron {
  x: number;
  y: number;
  ux: number; // unit forward direction (tip points along +ux, +uy)
  uy: number;
}

/**
 * Sample chevron positions and unit forward vectors along `pts` (`pts[0] -> pts[last]`).
 * As `now` increases, `offset` increases, so every chevron advances strictly forward along `(+ux, +uy)`
 * with smooth arc-length interpolation across tile boundaries.
 */
export function sampleChevrons(
  pts: readonly [number, number][],
  spacing: number,
  phaseOffset: number,
): SampledChevron[] {
  if (pts.length < 2 || spacing <= 0) return [];
  const cum = new Float64Array(pts.length);
  for (let i = 1; i < pts.length; i++) {
    cum[i] = cum[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  }
  const total = cum[pts.length - 1];
  if (total < 10) return [];

  const normPhase = ((phaseOffset % spacing) + spacing) % spacing;
  const out: SampledChevron[] = [];
  let segIdx = 0;

  for (let d = normPhase; d <= total - 5; d += spacing) {
    if (d < 5) continue;
    while (segIdx < pts.length - 2 && cum[segIdx + 1] < d) segIdx++;
    const segLen = cum[segIdx + 1] - cum[segIdx];
    if (segLen < 0.001) continue;
    const t = (d - cum[segIdx]) / segLen;
    const x0 = pts[segIdx][0];
    const y0 = pts[segIdx][1];
    const x1 = pts[segIdx + 1][0];
    const y1 = pts[segIdx + 1][1];
    out.push({
      x: x0 + (x1 - x0) * t,
      y: y0 + (y1 - y0) * t,
      ux: (x1 - x0) / segLen,
      uy: (y1 - y0) / segLen,
    });
  }
  return out;
}

/** Draw all road-level visual cues in world pixel space (`1 unit = 1 map px`, `1 tile = 16 px`). */
export function drawRoadEffects(
  ctx: CanvasRenderingContext2D,
  world: World,
  model: DisplayModel,
  opts: {
    now: number;
    selectedNodeId: string | null;
    selectedLinkKey: string | null;
    activeRoute: ActiveRouteEffect | null;
    clearingRing: ClearingRingEffect | null;
    sceneFocus?: SceneFocus | null;
  },
) {
  const { now, selectedNodeId, selectedLinkKey, activeRoute, clearingRing, sceneFocus } = opts;

  // 1. Selected villager / selected plaque highlight ONLY (keep roads clean dirt paths when not active!)
  if (selectedNodeId || selectedLinkKey) {
    const byPair = new Map<string, string[]>();
    for (const [k, l] of model.links.entries()) {
      const pk = pairKey(l.source, l.target);
      const arr = byPair.get(pk);
      if (arr) arr.push(k);
      else byPair.set(pk, [k]);
    }

    for (const [k, link] of model.links.entries()) {
      const isSelectedLink = selectedLinkKey === k;
      const isTrustedByPeer = selectedNodeId != null && link.target === selectedNodeId;
      const isTrustingPeer = selectedNodeId != null && link.source === selectedNodeId;
      if (!isSelectedLink && !isTrustedByPeer && !isTrustingPeer) continue;

      const payCells = world.roadBetween(link.target, link.source);
      if (!payCells || payCells.length < 2) continue;
      const siblings = byPair.get(pairKey(link.source, link.target)) ?? [k];
      const laneOffset = siblings.length > 1 ? 2.4 : 0;
      const color = isSelectedLink ? "#ffd966" : isTrustedByPeer ? "#5ce080" : "#66c7ff";
      drawFlowPath(ctx, payCells, laneOffset, color, 2.4, 0.85);
      drawAnimatedChevrons(ctx, payCells, laneOffset, color, now, 22, 3.4);
    }
  }

  // Highlight selected house border
  if (selectedNodeId) {
    const home = world.homes.get(selectedNodeId);
    if (home) {
      ctx.save();
      ctx.strokeStyle = "#ffd966";
      ctx.lineWidth = 1.6;
      ctx.setLineDash([4, 2]);
      ctx.strokeRect(home.x * TILE - 2, home.y * TILE - 2, home.w * TILE + 4, home.h * TILE + 4);
      ctx.restore();
    }
  }

  // Scene participant framing & target beacon (e.g. Petro -> Nina even when there is no trust road!)
  if (sceneFocus) {
    const pulse = 0.72 + 0.28 * Math.sin((now - sceneFocus.born) / 160);
    if (sceneFocus.fromId) {
      const fromHome = world.homes.get(sceneFocus.fromId);
      if (fromHome) {
        ctx.save();
        ctx.strokeStyle = "rgba(247, 200, 92, 0.85)";
        ctx.lineWidth = 1.5;
        ctx.strokeRect(fromHome.x * TILE - 1.5, fromHome.y * TILE - 1.5, fromHome.w * TILE + 3, fromHome.h * TILE + 3);
        ctx.restore();
      }
    }
    if (sceneFocus.toId) {
      const toHome = world.homes.get(sceneFocus.toId);
      if (toHome) {
        const isRefused = sceneFocus.kind === "refused";
        const accent = isRefused ? "#ff947d" : "#62e887";
        ctx.save();
        ctx.strokeStyle = accent;
        ctx.globalAlpha = 0.88;
        ctx.lineWidth = 1.6;
        if (isRefused) ctx.setLineDash([4, 3]);
        ctx.strokeRect(toHome.x * TILE - 1.5, toHome.y * TILE - 1.5, toHome.w * TILE + 3, toHome.h * TILE + 3);
        ctx.setLineDash([]);

        // Pulsing beacon ring at target doorstep so the viewer immediately sees WHO the payer is trying to reach
        const tx = toHome.door.x * TILE + TILE / 2;
        const ty = toHome.door.y * TILE + TILE / 2;
        ctx.globalAlpha = 0.65 * pulse;
        ctx.beginPath();
        ctx.arc(tx, ty, 7 + 2.5 * pulse, 0, Math.PI * 2);
        ctx.stroke();

        // On `tx.failed`, draw a soft dashed sightline from sender doorstep toward receiver doorstep
        if (isRefused && sceneFocus.fromId) {
          const fromHome = world.homes.get(sceneFocus.fromId);
          if (fromHome) {
            const fx = fromHome.door.x * TILE + TILE / 2;
            const fy = fromHome.door.y * TILE + TILE / 2;
            ctx.globalAlpha = 0.55;
            ctx.lineWidth = 1.4;
            ctx.setLineDash([3, 4]);
            ctx.beginPath();
            ctx.moveTo(fx, fy);
            ctx.lineTo(tx, ty);
            ctx.stroke();
          }
        }
        ctx.restore();
      }
    }
  }

  // 2. Active payment route glow (`hop.from -> hop.to`, exact walk direction of the payer)
  if (activeRoute) {
    for (const leg of activeRoute.legs) {
      drawFlowPath(ctx, leg, 0, "#ffd166", 2.8, 0.62);
      drawAnimatedChevrons(ctx, leg, 0, "#fff6bd", now, 22, 3.3, 0.95, 34);
    }
  }

  // 3. Clearing ring: luminous golden loop around the closed cycle (`e.from -> e.to`, exact walk direction of dancers)
  if (clearingRing && now < clearingRing.until) {
    const fadeOut = Math.min(1, (clearingRing.until - now) / 400);
    const pulse = 0.78 + 0.22 * Math.sin((now - clearingRing.born) / 140);
    for (const leg of clearingRing.legs) {
      drawFlowPath(ctx, leg, 0, "rgba(255, 174, 43, 0.55)", 6.5, fadeOut * pulse);
      drawFlowPath(ctx, leg, 0, "#ffe47a", 2.6, fadeOut);
      drawAnimatedChevrons(ctx, leg, 0, "#ffffff", now, 20, 3.6, fadeOut, 38);
    }
  }
}

/** Convert tile cells into pixel polyline points shifted sideways by `laneOffset` (right-hand rule). */
function offsetPolyline(cells: readonly Cell[], laneOffset: number): [number, number][] {
  const pts: [number, number][] = cells.map((c) => [c.x * TILE + TILE / 2, c.y * TILE + TILE / 2]);
  if (laneOffset === 0 || pts.length < 2) return pts;
  return pts.map(([x, y], i) => {
    const prev = pts[Math.max(0, i - 1)];
    const next = pts[Math.min(pts.length - 1, i + 1)];
    const dx = next[0] - prev[0];
    const dy = next[1] - prev[1];
    const len = Math.hypot(dx, dy) || 1;
    return [x + (-dy / len) * laneOffset, y + (dx / len) * laneOffset];
  });
}

function drawFlowPath(
  ctx: CanvasRenderingContext2D,
  cells: readonly Cell[],
  laneOffset: number,
  color: string,
  width: number,
  alpha: number,
) {
  const pts = offsetPolyline(cells, laneOffset);
  if (pts.length < 2) return;
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
  ctx.stroke();
  ctx.restore();
}

function drawAnimatedChevrons(
  ctx: CanvasRenderingContext2D,
  cells: readonly Cell[],
  laneOffset: number,
  color: string,
  now: number,
  spacing: number,
  size: number,
  alpha = 0.95,
  speedPxPerSec = 28,
) {
  const pts = offsetPolyline(cells, laneOffset);
  // Strictly increasing phase (`+now * speed`): chevrons glide forward in the exact direction their tips point!
  const phase = (now * speedPxPerSec) / 1000;
  renderChevrons(ctx, sampleChevrons(pts, spacing, phase), size, color, alpha);
}

function renderChevrons(
  ctx: CanvasRenderingContext2D,
  chevrons: readonly SampledChevron[],
  size: number,
  color: string,
  alpha: number,
) {
  if (!chevrons.length) return;
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.6;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  for (const { x, y, ux, uy } of chevrons) {
    const px = -uy;
    const py = ux;
    ctx.beginPath();
    ctx.moveTo(x - ux * size + px * size, y - uy * size + py * size);
    ctx.lineTo(x + ux * (size * 0.75), y + uy * (size * 0.75));
    ctx.lineTo(x - ux * size - px * size, y - uy * size - py * size);
    ctx.stroke();
  }
  ctx.restore();
}

export function findModelLinkKey(model: DisplayModel, a: string, b: string): string | null {
  const forward = linkKey(a, b);
  if (model.links.has(forward)) return forward;
  const reverse = linkKey(b, a);
  return model.links.has(reverse) ? reverse : null;
}
