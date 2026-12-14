// The static village: ground, houses, roads along trust lines, props and trees, on a tile grid.
// Rebuilt from scratch whenever the set of residents or trust lines changes (deterministic, so it looks the same).

import { CORE_H, CORE_W, type Resident } from "./layout";
import {
  FLOWERS,
  GRASS_BLADES,
  GRASS_PLAIN,
  KITS,
  PATCH,
  POND,
  rg,
  STONE_PATCH,
  TREES,
  type PatchPart,
  type RoofTint,
  type SheetKey,
  type TileRef,
} from "./tiles";

export interface Cell {
  x: number;
  y: number;
}
export interface PlacedObject {
  sheet: SheetKey;
  id: number;
  x: number;
  y: number;
  dx: number;
  dy: number;
  z: number;
}
export interface Home {
  resident: Resident;
  x: number; // world tiles
  y: number;
  w: number;
  h: number;
  door: Cell; // the road cell in front of the door
  stand: Cell; // where the resident waits beside the door
}
export interface RoadLink {
  source: string;
  target: string;
}
export interface Route {
  link: RoadLink;
  cells: Cell[]; // from link.source's door step to link.target's door step
}

export const key = (x: number, y: number) => `${x},${y}`;
export const pairKey = (a: string, b: string) => (a < b ? `${a}|${b}` : `${b}|${a}`);
const DIRS: [number, number, number][] = [[0, -1, 1], [1, 0, 2], [0, 1, 4], [-1, 0, 8]]; // dx, dy, road bit

export function rng(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export class World {
  readonly ground: TileRef[][];
  readonly blocked: boolean[][];
  readonly decals = new Map<string, TileRef>();
  readonly square = new Set<string>(); // paved plaza cells (for ambient strolls)
  readonly path = new Set<string>();
  readonly doors = new Set<string>(); // door cells: a road cell below one joins it upwards
  readonly objects: PlacedObject[] = [];
  readonly homes = new Map<string, Home>(); // by resident (node) id
  readonly routes = new Map<string, Route>(); // by pairKey(source, target)
  readonly dim: { x: number; y: number; w: number; h: number }[] = []; // frozen houses
  readonly roofs: { x: number; y: number; w: number; rows: number; tint: RoofTint }[] = [];
  readonly chimneys: { x: number; y: number; active: boolean }[] = []; // tile coords of chimney bases
  readonly ovens: { x: number; y: number }[] = []; // glowing outdoor bread ovens
  readonly waterCells: { x: number; y: number }[] = []; // interior pond tiles for water sparkles
  readonly windmills: { x: number; y: number }[] = []; // dynamic windmill sail hubs (in world tiles)

  constructor(
    readonly w: number,
    readonly h: number,
    readonly ox: number, // where the core starts, in world tiles
    readonly oy: number,
    readonly coreW: number = CORE_W,
    readonly coreH: number = CORE_H,
  ) {
    this.ground = Array.from({ length: h }, () => new Array<TileRef>(w).fill(["r", GRASS_PLAIN]));
    this.blocked = Array.from({ length: h }, () => new Array<boolean>(w).fill(false));
  }
  inCore(x: number, y: number) {
    return x >= this.ox && y >= this.oy && x < this.ox + this.coreW && y < this.oy + this.coreH;
  }
  free(x: number, y: number) {
    return x >= 0 && y >= 0 && x < this.w && y < this.h && !this.blocked[y][x];
  }
  grass(x: number, y: number) {
    if (x < 0 || y < 0 || x >= this.w || y >= this.h) return false;
    const [sheet, id] = this.ground[y][x];
    return sheet === "r" && (id === GRASS_PLAIN || id === GRASS_BLADES) && !this.decals.has(key(x, y)) && !this.path.has(key(x, y));
  }
  put(sheet: SheetKey, id: number, x: number, y: number, { block = true, dx = 0, dy = 0, z = 0 } = {}) {
    this.objects.push({ sheet, id, x, y, dx, dy, z });
    if (block && x >= 0 && y >= 0 && x < this.w && y < this.h) this.blocked[y][x] = true;
  }
  roadMask(x: number, y: number) {
    let mask = 0;
    for (const [dx, dy, bit] of DIRS) {
      const k = key(x + dx, y + dy);
      if (this.path.has(k) || (bit === 1 && this.doors.has(k))) mask |= bit;
    }
    return mask;
  }
  /** The road between two residents, oriented from `from` to `to`; null when they have no road. */
  roadBetween(from: string, to: string): Cell[] | null {
    const r = this.routes.get(pairKey(from, to));
    if (!r) return null;
    return r.link.source === from ? r.cells : [...r.cells].reverse();
  }
}

export function buildWorld(
  residents: readonly Resident[],
  links: readonly RoadLink[],
  viewW: number,
  viewH: number,
  scale: number,
  tileSize: number,
): World {
  let reqW = CORE_W;
  let reqH = CORE_H;
  for (const r of residents) {
    const kit = KITS[r.place.kit] ?? KITS.redWood;
    reqW = Math.max(reqW, r.place.x + kit.rows[0].length + 3);
    reqH = Math.max(reqH, r.place.y + kit.rows.length + 3);
  }

  const margin = 8; // lush forest fringe all around so camera pan/zoom always sees trees, never hard canvas edges
  const cols = Math.ceil(viewW / (tileSize * Math.max(1, scale))) + 4;
  const rows = Math.ceil(viewH / (tileSize * Math.max(1, scale))) + 4;
  const w = Math.max(cols, reqW + margin * 2);
  const h = Math.max(rows, reqH + margin * 2);
  const world = new World(w, h, Math.floor((w - reqW) / 2), Math.floor((h - reqH) / 2), reqW, reqH);
  const rand = rng(19);

  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const r = rand();
      world.ground[y][x] = ["r", r < 0.8 ? GRASS_PLAIN : GRASS_BLADES];
    }
  }
  paintForestFringe(world, rand);

  for (const res of residents) {
    const kit = KITS[res.place.kit] ?? KITS.redWood;
    const hx = world.ox + res.place.x;
    const hy = world.oy + res.place.y;
    kit.rows.forEach((row, ry) =>
      row.forEach((stack, rx) => {
        stack.forEach((id, z) => world.put("r", id, hx + rx, hy + ry, { block: true, z }));
      }),
    );
    const door = { x: hx + kit.door, y: hy + kit.rows.length };
    world.doors.add(key(door.x, door.y - 1));
    const wdt = kit.rows[0].length;
    const hgt = kit.rows.length;
    world.homes.set(res.id, { resident: res, x: hx, y: hy, w: wdt, h: hgt, door, stand: door });
    world.roofs.push({ x: hx, y: hy, w: wdt, rows: kit.roofRows, tint: kit.roofTint });
    if (kit.chimney) world.chimneys.push({ x: hx + wdt - 1, y: hy, active: !res.frozen });
    if (res.frozen) world.dim.push({ x: hx, y: hy, w: wdt, h: hgt });
    if (kit.windmill && !res.frozen) world.windmills.push({ x: hx + wdt / 2, y: hy + 1.15 });
  }

  const isHandMade = reqW === CORE_W && reqH === CORE_H && residents.some((r) => r.key?.startsWith("cs_"));
  decorate(world, isHandMade, rand);

  for (const link of links) {
    const a = world.homes.get(link.source);
    const b = world.homes.get(link.target);
    const k = pairKey(link.source, link.target);
    if (!a || !b || world.routes.has(k)) continue;
    const cells = findPath(world, a.door, b.door);
    if (!cells) continue;
    cells.forEach(({ x, y }) => world.path.add(key(x, y)));
    world.routes.set(k, { link, cells });
  }
  for (const home of world.homes.values()) world.path.add(key(home.door.x, home.door.y));

  // Each resident waits beside their door, off the road.
  for (const home of world.homes.values()) {
    const side = [1, -1]
      .map((s) => ({ x: home.door.x + s, y: home.door.y }))
      .find((c) => world.free(c.x, c.y) && !world.path.has(key(c.x, c.y)));
    home.stand = side ?? home.door;
    world.blocked[home.stand.y][home.stand.x] = true;
  }

  plantTreesAndFlowers(world, rand);
  return world;
}

function paintForestFringe(world: World, rand: () => number) {
  const { w, h } = world;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      if (world.inCore(x, y)) continue;
      world.blocked[y][x] = true;
      // Dense natural RPG forest around the village clearing
      if (y > 0 && rand() < 0.58) {
        const r = rand();
        const pine = r < 0.55;
        const autumn = r > 0.88;
        const top = pine ? (autumn ? rg(17, 10) : rg(16, 10)) : autumn ? rg(14, 10) : rg(13, 10);
        const bot = pine ? (autumn ? rg(17, 11) : rg(16, 11)) : autumn ? rg(14, 11) : rg(13, 11);
        if (!world.inCore(x, y - 1)) world.put("r", top, x, y - 1, { block: false, z: 2 });
        world.put("r", bot, x, y, { block: true, z: 1 });
      } else if (rand() < 0.25) {
        world.put("r", rg(19, 9), x, y, { block: true });
      }
    }
  }
}

function patchPart(x: number, y: number, w: number, h: number): PatchPart {
  const v = y === 0 ? "t" : y === h - 1 ? "b" : "";
  const hp = x === 0 ? "l" : x === w - 1 ? "r" : "";
  return ((v + hp) || "c") as PatchPart;
}

function decorate(world: World, isHandMade: boolean, rand: () => number) {
  const { ox, oy, coreW, coreH } = world;
  const byKey = new Map([...world.homes.values()].filter((h) => h.resident.key).map((h) => [h.resident.key as string, h]));

  // Cobblestone village square in the centre with benches, lantern and market stall
  const sx = isHandMade ? ox + 12 : ox + Math.floor(coreW / 2) - 3;
  const sy = isHandMade ? oy + 9 : oy + Math.floor(coreH / 2) - 2;
  const sw = 7;
  const sh = 5;
  if (sx > ox && sy > oy && sx + sw < ox + coreW && sy + sh < oy + coreH) {
    let clear = true;
    for (let y = 0; y < sh; y++) for (let x = 0; x < sw; x++) if (!world.free(sx + x, sy + y)) clear = false;
    if (clear) {
      for (let y = 0; y < sh; y++) {
        for (let x = 0; x < sw; x++) {
          const k = key(sx + x, sy + y);
          world.decals.set(k, ["r", STONE_PATCH[patchPart(x, y, sw, sh)]]);
          world.square.add(k);
        }
      }
      // Symmetric market stall, benches, lantern & barrel on the cobblestone square
      world.put("r", rg(10, 0), sx + 2, sy + 1, { z: 2 });
      world.put("r", rg(10, 0), sx + 3, sy + 1, { z: 2 });
      world.put("r", rg(12, 6), sx + 2, sy + 2, { z: 1 });
      world.put("r", rg(13, 6), sx + 3, sy + 2, { z: 1 });
      world.put("r", rg(16, 4), sx + 1, sy + 3);
      world.put("r", rg(17, 4), sx + 2, sy + 3);
      world.put("r", rg(51, 17), sx + sw - 2, sy + 1);
      world.put("r", rg(22, 0), sx + sw - 2, sy + 3);
    }
  }

  for (const home of world.homes.values()) {
    if (home.resident.type === "business") continue;
    const fx = home.x - 1;
    const fy = home.y + home.h - 1;
    if (world.free(fx, fy)) world.decals.set(key(fx, fy), ["r", FLOWERS[Math.floor(rand() * FLOWERS.length)]]);
  }

  if (!isHandMade) return;

  const mill = byKey.get("cs_mill");
  if (mill) {
    world.put("r", rg(24, 2), mill.x - 2, mill.y + 2);
    world.put("r", rg(25, 2), mill.x - 2, mill.y + 3);
    world.put("r", rg(22, 0), mill.x - 1, mill.y + 3);
    world.put("r", rg(24, 2), mill.x + mill.w, mill.y + 3);
  }
  const bakery = byKey.get("cs_bakery");
  if (bakery) {
    world.put("r", rg(14, 0), bakery.x + bakery.w, bakery.y + 3);
    world.ovens.push({ x: bakery.x + bakery.w, y: bakery.y + 3 });
    world.put("r", rg(24, 2), bakery.x + bakery.w, bakery.y + 2);
    world.put("r", rg(19, 0), bakery.x - 1, bakery.y + 3);
  }
  const farm = byKey.get("cs_farm");
  if (farm) {
    const fx = farm.x + farm.w + 2;
    const fy = farm.y;
    const fw = 7;
    const fh = 5;
    const gate = Math.floor(fw / 2);
    for (let i = 0; i < fw; i++) {
      world.put("r", i === 0 ? rg(51, 24) : i === fw - 1 ? rg(53, 24) : rg(48, 24), fx + i, fy);
      if (i !== gate) {
        world.put("r", i === 0 ? rg(51, 24) : i === fw - 1 ? rg(53, 24) : rg(48, 24), fx + i, fy + fh - 1);
      }
    }
    for (let y = fy + 1; y < fy + fh - 1; y++) {
      world.put("r", rg(51, 24), fx, y);
      world.put("r", rg(51, 24), fx + fw - 1, y);
      for (let x = fx + 1; x < fx + fw - 1; x++) {
        world.decals.set(key(x, y), ["r", PATCH[patchPart(x - fx - 1, y - fy - 1, fw - 2, fh - 2)]]);
        const crop = (x + y) % 2 === 0 ? rg(24, 9) : rg(43, 11);
        world.put("r", crop, x, y);
      }
    }
    world.put("r", rg(22, 0), fx - 1, fy + 2);
    world.put("r", rg(23, 0), fx - 1, fy + 3);
    world.put("r", rg(20, 0), farm.x - 1, farm.y + 3);
  }
  const shop = byKey.get("cs_shop");
  if (shop) {
    world.put("r", rg(19, 0), shop.x - 1, shop.y + 3);
    world.put("r", rg(22, 0), shop.x + shop.w, shop.y + 3);
    world.put("r", rg(34, 10), shop.x + shop.w, shop.y + 2);
  }

  // Pond with grassy shore and lilypads (pure Roguelike RPG water, zero harsh outlines).
  const px = ox + 13;
  const py = oy + 18;
  const pw = 6;
  const ph = 4;
  for (let y = 0; y < ph; y++) {
    for (let x = 0; x < pw; x++) {
      const part = patchPart(x, y, pw, ph);
      world.ground[py + y][px + x] = ["r", POND[part]];
      world.blocked[py + y][px + x] = true;
      if (x > 0 && x < pw - 1 && y > 0 && y < ph - 1) world.waterCells.push({ x: px + x, y: py + y });
    }
  }
  world.decals.set(key(px + 1, py + 1), ["r", rg(24, 11)]);
  world.decals.set(key(px + 4, py + 2), ["r", rg(25, 11)]);
  world.decals.set(key(px - 1, py + 3), ["r", FLOWERS[2]]);
  world.decals.set(key(px + pw, py + 1), ["r", FLOWERS[0]]);
}

/**
 * Dijkstra on the tile grid: prefers straight lines and existing roads, keeps a step away from walls, and does not
 * run alongside another road (two roads side by side would merge into a wide patch).
 */
export function findPath(world: World, start: Cell, goal: Cell): Cell[] | null {
  const { w, h } = world;
  const idx = (x: number, y: number, d: number) => (y * w + x) * 4 + d;
  const dist = new Float64Array(w * h * 4).fill(Infinity);
  const prev = new Int32Array(w * h * 4).fill(-1);
  const open: [number, number][] = [];
  const push = (c: number, s: number) => {
    open.push([c, s]);
    let i = open.length - 1;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (open[p][0] <= open[i][0]) break;
      [open[p], open[i]] = [open[i], open[p]];
      i = p;
    }
  };
  const pop = () => {
    const top = open[0];
    const last = open.pop()!;
    if (open.length) {
      open[0] = last;
      let i = 0;
      for (;;) {
        const l = i * 2 + 1;
        const r = l + 1;
        let m = i;
        if (l < open.length && open[l][0] < open[m][0]) m = l;
        if (r < open.length && open[r][0] < open[m][0]) m = r;
        if (m === i) break;
        [open[m], open[i]] = [open[i], open[m]];
        i = m;
      }
    }
    return top;
  };
  const passable = (x: number, y: number) => (x === goal.x && y === goal.y) || (x === start.x && y === start.y) || world.free(x, y);
  const nearWall = (x: number, y: number) => DIRS.some(([dx, dy]) => !world.free(x + dx, y + dy));
  const besideRoad = (x: number, y: number, fx: number, fy: number) =>
    DIRS.some(([dx, dy]) => (x + dx !== fx || y + dy !== fy) && world.path.has(key(x + dx, y + dy)));

  for (let d = 0; d < 4; d++) {
    dist[idx(start.x, start.y, d)] = 0;
    push(0, idx(start.x, start.y, d));
  }
  while (open.length) {
    const [c, s] = pop();
    if (c > dist[s]) continue;
    const cell = s >> 2;
    const d = s & 3;
    const x = cell % w;
    const y = (cell / w) | 0;
    if (x === goal.x && y === goal.y) {
      const out: Cell[] = [];
      for (let k = s; k !== -1; k = prev[k]) out.push({ x: (k >> 2) % w, y: ((k >> 2) / w) | 0 });
      return out.reverse();
    }
    for (let nd = 0; nd < 4; nd++) {
      const nx = x + DIRS[nd][0];
      const ny = y + DIRS[nd][1];
      if (!passable(nx, ny)) continue;
      const onRoad = world.path.has(key(nx, ny));
      let step = onRoad ? 0.45 : 1;
      if (nd !== d) step += 0.8;
      if (nearWall(nx, ny)) step += 0.35;
      if (!onRoad && besideRoad(nx, ny, x, y) && !(nx === goal.x && ny === goal.y)) step += 2.5;
      const ns = idx(nx, ny, nd);
      if (c + step < dist[ns]) {
        dist[ns] = c + step;
        prev[ns] = s;
        push(c + step, ns);
      }
    }
  }
  return null;
}

function plantTreesAndFlowers(world: World, rand: () => number) {
  const { ox, oy, coreW, coreH } = world;
  const total = TREES.reduce((s, t) => s + t.weight, 0);
  const pick = () => {
    let r = rand() * total;
    return TREES.find((t) => (r -= t.weight) < 0) ?? TREES[0];
  };
  const edgeOf = (x: number, y: number) => Math.min(x - ox, y - oy, ox + coreW - 1 - x, oy + coreH - 1 - y);
  const roomy = (x: number, y: number) =>
    DIRS.every(([dx, dy]) => !world.path.has(key(x + dx, y + dy)) && (world.free(x + dx, y + dy) || !world.inCore(x + dx, y + dy)));
  const canPlant = (x: number, y: number) => world.inCore(x, y) && world.free(x, y) && world.grass(x, y) && (edgeOf(x, y) <= 1 || roomy(x, y));

  for (let y = oy; y < oy + coreH; y++) {
    for (let x = ox; x < ox + coreW; x++) {
      if (!canPlant(x, y)) {
        if (world.inCore(x, y) && world.free(x, y) && world.grass(x, y) && rand() < 0.045) {
          world.decals.set(key(x, y), ["r", FLOWERS[Math.floor(rand() * FLOWERS.length)]]);
        }
        continue;
      }
      const edge = edgeOf(x, y);
      const chance = edge === 0 ? 0.56 : edge === 1 ? 0.28 : edge === 2 ? 0.1 : 0.03;
      if (rand() >= chance) {
        if (rand() < 0.05) world.decals.set(key(x, y), ["r", FLOWERS[Math.floor(rand() * FLOWERS.length)]]);
        continue;
      }
      let tree = pick();
      if (tree.top != null && !canPlant(x, y - 1)) tree = TREES.find((t) => t.top == null) ?? tree;
      if (tree.top != null) world.put("r", tree.top, x, y - 1, { block: true, z: 2 });
      world.put("r", tree.bottom, x, y, { block: true, z: 1 });
    }
  }
}
