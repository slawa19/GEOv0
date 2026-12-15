// Draws the static village (ground, decals, roads, grounded drop-shadows, houses with shingle texture & chimneys,
// props, trees, forest vignette) into an offscreen canvas at 1 map pixel per pixel, plus live pixel-locked
// environment animations (pixel windmill sails, chimney smoke puffs, pond sparkles, oven firelight).

import { ROAD, SHEETS, TILE, type RoofTint, type SheetKey } from "../village/tiles";
import { key, type World } from "../village/world";

export type Sheets = Record<SheetKey, HTMLImageElement>;

export function loadSheets(): Promise<Sheets> {
  const load = (src: string) =>
    new Promise<HTMLImageElement>((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error(`Не удалось загрузить ${src}`));
      img.src = src;
    });
  const keys = Object.keys(SHEETS) as SheetKey[];
  return Promise.all(keys.map((k) => load(SHEETS[k].src))).then((imgs) => Object.fromEntries(keys.map((k, i) => [k, imgs[i]])) as Sheets);
}

export function drawTile(ctx: CanvasRenderingContext2D, sheets: Sheets, sheet: SheetKey, id: number, px: number, py: number) {
  const s = SHEETS[sheet];
  const tw = s.tileW ?? TILE;
  const th = s.tileH ?? TILE;
  const pitchX = s.pitch ?? tw;
  const pitchY = s.pitch ?? th;
  ctx.drawImage(sheets[sheet], (id % s.cols) * pitchX, Math.floor(id / s.cols) * pitchY, tw, th, px, py, tw, th);
}

const ROOF_SHINGLES: Record<RoofTint, { ridge: string; hi: string; sh: string }> = {
  clay: { ridge: "#8c5230", hi: "#de9d6c", sh: "#a4633c" },
  wood: { ridge: "#78553a", hi: "#d8b898", sh: "#9c7658" },
  slate: { ridge: "#6f7b91", hi: "#dce4f2", sh: "#9ba7bd" },
  sand: { ridge: "#9c8767", hi: "#f0e4cd", sh: "#bfa988" },
};

export function renderTileLayer(world: World, sheets: Sheets): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = world.w * TILE;
  canvas.height = world.h * TILE;
  const ctx = canvas.getContext("2d")!;
  ctx.imageSmoothingEnabled = false;

  // 1. Ground, decals, and dirt roads
  for (let y = 0; y < world.h; y++) {
    for (let x = 0; x < world.w; x++) {
      const [sheet, id] = world.ground[y][x];
      drawTile(ctx, sheets, sheet, id, x * TILE, y * TILE);
      const decal = world.decals.get(key(x, y));
      if (decal) drawTile(ctx, sheets, decal[0], decal[1], x * TILE, y * TILE);
      if (world.path.has(key(x, y))) drawTile(ctx, sheets, "r", ROAD[world.roadMask(x, y)], x * TILE, y * TILE);
    }
  }

  // 2. Grounded drop-shadows & ambient occlusion under houses, trees, and props (eliminates the flat "sticker" look!)
  paintGroundShadows(ctx, world);

  // 3. Houses, trees, and props sorted top-to-bottom
  const objs = [...world.objects].sort((a, b) => a.y - b.y || a.z - b.z);
  for (const o of objs) drawTile(ctx, sheets, o.sheet, o.id, o.x * TILE + o.dx, o.y * TILE + o.dy);

  // 4. Pixel roof ridges, staggered shingle courses & brick chimneys
  paintRoofDetailsAndChimneys(ctx, world);

  // 5. Frozen houses get cool twilight tint
  ctx.fillStyle = "rgba(38, 52, 78, 0.42)";
  for (const d of world.dim) ctx.fillRect(d.x * TILE, d.y * TILE, d.w * TILE, d.h * TILE);

  shadeForest(ctx, world);
  return canvas;
}

function paintGroundShadows(ctx: CanvasRenderingContext2D, world: World) {
  // House cast shadows (bottom-right sun angle) + dark 1px foundation contact line
  const houseCells = new Set<string>();
  for (const h of world.homes.values()) {
    for (let y = h.y; y < h.y + h.h; y++) {
      for (let x = h.x; x < h.x + h.w; x++) houseCells.add(key(x, y));
    }
    const px = h.x * TILE;
    const py = h.y * TILE;
    const pw = h.w * TILE;
    const ph = h.h * TILE;
    // Right-side cast shadow (tapered below the roof eave)
    ctx.fillStyle = "rgba(14, 32, 18, 0.24)";
    ctx.fillRect(px + pw, py + 14, 4, ph - 12);
    ctx.fillRect(px + pw + 4, py + 18, 2, ph - 16);
    // Bottom foundation shadow
    ctx.fillRect(px + 3, py + ph, pw + 1, 2);
    ctx.fillStyle = "rgba(14, 32, 18, 0.36)";
    ctx.fillRect(px + 1, py + ph, pw - 1, 1);
  }

  // Tree trunk & prop base shadows (only on core meadow/plaza cells, skipping house interiors & upper tree canopies)
  ctx.fillStyle = "rgba(14, 32, 18, 0.22)";
  const shadowed = new Set<string>();
  for (const o of world.objects) {
    const k = key(o.x, o.y);
    if (!world.inCore(o.x, o.y) || houseCells.has(k) || shadowed.has(k) || o.z >= 2) continue;
    shadowed.add(k);
    ctx.fillRect(o.x * TILE + 3, o.y * TILE + 13, 12, 3);
    ctx.fillRect(o.x * TILE + 13, o.y * TILE + 11, 3, 4);
  }
}

function paintRoofDetailsAndChimneys(ctx: CanvasRenderingContext2D, world: World) {
  for (const r of world.roofs) {
    const pal = ROOF_SHINGLES[r.tint];
    const x0 = r.x * TILE;
    const y0 = r.y * TILE;
    const wPx = r.w * TILE;
    // Crisp horizontal ridge cap across the flat top between left & right roof bevels
    ctx.fillStyle = pal.ridge;
    ctx.fillRect(x0 + 9, y0 + 1, wPx - 18, 1);
    ctx.fillStyle = pal.hi;
    ctx.fillRect(x0 + 9, y0 + 2, wPx - 18, 1);

    // Subtle staggered pixel shingle courses across the upper roof slope
    const maxY = r.rows * TILE - 3;
    for (let ry = 5; ry < maxY; ry += 4) {
      const inset = Math.max(4, 11 - Math.floor(ry * 0.6));
      const shift = ((ry / 4) | 0) % 2 === 0 ? 0 : 3;
      for (let rx = inset + shift; rx < wPx - inset - 2; rx += 6) {
        ctx.fillStyle = pal.sh;
        ctx.fillRect(x0 + rx, y0 + ry, 3, 1);
        ctx.fillStyle = pal.hi;
        ctx.fillRect(x0 + rx, y0 + ry + 1, 2, 1);
      }
    }
  }

  // Pixel brick chimneys perched on the right roof slope
  for (const ch of world.chimneys) {
    const cx = ch.x * TILE + 5;
    const cy = ch.y * TILE - 3;
    ctx.fillStyle = "rgba(14, 32, 18, 0.25)";
    ctx.fillRect(cx + 5, cy + 2, 2, 7);
    ctx.fillStyle = "#7d3d2c";
    ctx.fillRect(cx, cy + 1, 5, 7);
    ctx.fillStyle = "#a8563e";
    ctx.fillRect(cx, cy + 2, 4, 2);
    ctx.fillRect(cx + 1, cy + 5, 4, 2);
    // Stone chimney cap & dark flue
    ctx.fillStyle = "#5c3024";
    ctx.fillRect(cx - 1, cy, 7, 2);
    ctx.fillStyle = "#cbbba8";
    ctx.fillRect(cx - 1, cy, 6, 1);
  }
}

/** Soft forest vignette away from the village clearing so the perimeter blends naturally. */
function shadeForest(ctx: CanvasRenderingContext2D, world: World) {
  const x0 = world.ox * TILE;
  const y0 = world.oy * TILE;
  const x1 = x0 + world.coreW * TILE;
  const y1 = y0 + world.coreH * TILE;
  const block = 4;
  const reach = 9 * TILE;
  for (let y = 0; y < world.h * TILE; y += block) {
    for (let x = 0; x < world.w * TILE; x += block) {
      const cx = x + block / 2;
      const cy = y + block / 2;
      const d = Math.hypot(Math.max(x0 - cx, 0, cx - x1), Math.max(y0 - cy, 0, cy - y1));
      if (d <= 0) continue;
      const t = Math.min(1, d / reach);
      ctx.fillStyle = `rgba(14, 34, 22, ${(0.62 * (1 - (1 - t) * (1 - t))).toFixed(3)})`;
      ctx.fillRect(x, y, block, block);
    }
  }
}

// Reusable 1x-texel offscreen buffer so rotating windmill sails snap to crisp map pixels (never smooth vector edges!)
let sailCanvas: HTMLCanvasElement | null = null;
const SAIL_SIZE = 38;

/** Draws pixel-grid-locked turning wooden windmill blades on `mill` buildings. */
export function drawWindmills(ctx: CanvasRenderingContext2D, world: World, now: number) {
  if (!world.windmills.length || typeof document === "undefined") return;
  if (!sailCanvas) {
    sailCanvas = document.createElement("canvas");
    sailCanvas.width = SAIL_SIZE;
    sailCanvas.height = SAIL_SIZE;
  }
  const sctx = sailCanvas.getContext("2d")!;
  // Step rotation in 48 discrete pixel-art ticks per turn so motion feels authentically retro
  const steps = 48;
  const angle = (Math.floor((now / 3800) * steps) / steps) * Math.PI * 2;
  const mid = SAIL_SIZE / 2;

  sctx.clearRect(0, 0, SAIL_SIZE, SAIL_SIZE);
  sctx.save();
  sctx.translate(mid, mid);
  for (let i = 0; i < 4; i++) {
    sctx.save();
    sctx.rotate(angle + (i * Math.PI) / 2);
    sctx.fillStyle = "#5e3b22";
    sctx.fillRect(-1, 0, 2, 16);
    sctx.fillStyle = "#f3e6cb";
    sctx.fillRect(1, 3, 4, 12);
    sctx.fillStyle = "#bfa57a";
    sctx.fillRect(1, 6, 4, 1);
    sctx.fillRect(1, 10, 4, 1);
    sctx.restore();
  }
  sctx.fillStyle = "#4d2f1a";
  sctx.fillRect(-2, -2, 4, 4);
  sctx.fillStyle = "#e0b153";
  sctx.fillRect(-1, -1, 2, 2);
  sctx.restore();

  // Quantize alpha to crisp 100% opaque texels so every diagonal has clean pixel steps matching the 16x16 tileset!
  const img = sctx.getImageData(0, 0, SAIL_SIZE, SAIL_SIZE);
  const d = img.data;
  for (let i = 3; i < d.length; i += 4) d[i] = d[i] >= 115 ? 255 : 0;
  sctx.putImageData(img, 0, 0);

  for (const m of world.windmills) {
    const cx = Math.round(m.x * TILE);
    const cy = Math.round(m.y * TILE);
    ctx.save();
    ctx.globalAlpha = 0.22;
    ctx.filter = "brightness(0)";
    ctx.drawImage(sailCanvas, cx - mid + 2, cy - mid + 2);
    ctx.restore();
    ctx.drawImage(sailCanvas, cx - mid, cy - mid);
  }
}

/** Live ambient world touches: pond water sparkles, warm oven firelight, and gentle pixel chimney smoke. */
export function drawWorldAmbience(ctx: CanvasRenderingContext2D, world: World, now: number) {
  // 1. Pond water sparkles
  for (let i = 0; i < world.waterCells.length; i++) {
    const wc = world.waterCells[i];
    const phase = (now / 900 + i * 1.7) % 3;
    if (phase < 1.2) {
      const ox = ((i * 7) % 10) + 3;
      const oy = ((i * 5) % 9) + 4;
      const bright = phase < 0.6;
      ctx.fillStyle = bright ? "rgba(255, 255, 255, 0.78)" : "rgba(205, 245, 255, 0.55)";
      ctx.fillRect(wc.x * TILE + ox, wc.y * TILE + oy, bright ? 2 : 3, 1);
    }
  }

  // 2. Bakery oven warm flickering glow & tiny rising spark
  for (const ov of world.ovens) {
    const cx = ov.x * TILE + 8;
    const cy = ov.y * TILE + 12;
    const flicker = 0.22 + 0.08 * Math.sin(now / 110) + 0.04 * Math.cos(now / 67);
    const grad = ctx.createRadialGradient(cx, cy, 1, cx, cy, 14);
    grad.addColorStop(0, `rgba(255, 184, 77, ${flicker.toFixed(3)})`);
    grad.addColorStop(1, "rgba(255, 140, 40, 0)");
    ctx.fillStyle = grad;
    ctx.fillRect(cx - 14, cy - 14, 28, 28);
  }

  // 3. Pixel smoke puffs drifting gently from active chimneys
  for (let i = 0; i < world.chimneys.length; i++) {
    const ch = world.chimneys[i];
    if (!ch.active) continue;
    const baseX = ch.x * TILE + 7;
    const baseY = ch.y * TILE - 5;
    for (let p = 0; p < 3; p++) {
      const life = ((now / 2600 + i * 0.37 + p / 3) % 1);
      const px = Math.round(baseX + life * 7 + Math.sin(life * 5 + i) * 1.2);
      const py = Math.round(baseY - life * 15);
      const alpha = (1 - life) * (life < 0.15 ? life / 0.15 : 1) * 0.52;
      const size = life < 0.35 ? 2 : life < 0.75 ? 3 : 4;
      ctx.fillStyle = `rgba(248, 246, 242, ${alpha.toFixed(3)})`;
      ctx.fillRect(px, py, size, size - 1);
      ctx.fillRect(px + 1, py - 1, Math.max(1, size - 2), 1);
    }
  }
}
