// Moving things on top of the map: 24x32 4-directional RPG villagers, spinning gold coins, sparkles.
// Positions are in tiles (floats); drawing rounds to whole map pixels so the art stays crisp.

import { COIN_ROW, SPRITE_COLS, SPRITE_H, SPRITE_W, TILE } from "../village/tiles";
import type { Cell } from "../village/world";
import { drawTile, type Sheets } from "./tileLayer";

const WALK_TILES_PER_SEC = 4.2;
const WALK_CYCLE = [1, 0, 2, 0] as const; // stepA -> neutral -> stepB -> neutral

/** 0 = down, 1 = up, 2 = right, 3 = left (matches columns in `villagers.png`). */
export type Dir = 0 | 1 | 2 | 3;

export class Mover {
  x: number;
  y: number;
  hidden = false;
  facing: 1 | -1 = 1;
  dir: Dir = 0;
  private path: Cell[] = [];
  private speed = WALK_TILES_PER_SEC;
  private arrive: (() => void) | null = null;
  protected walked = 0;

  constructor(start: Cell) {
    this.x = start.x;
    this.y = start.y;
  }
  get moving() {
    return this.path.length > 0;
  }
  /** The cell it stands on (or is closest to). */
  get cell(): Cell {
    return { x: Math.round(this.x), y: Math.round(this.y) };
  }
  /** Walk along `cells` (starting from wherever it is now). Resolves on arrival; a new walk resolves the old one. */
  walk(cells: readonly Cell[], speedFactor = 1): Promise<void> {
    this.arrive?.();
    this.arrive = null;
    this.path = cells.slice();
    this.speed = WALK_TILES_PER_SEC * speedFactor;
    if (!this.path.length) return Promise.resolve();
    return new Promise((resolve) => (this.arrive = resolve));
  }
  place(c: Cell) {
    this.path = [];
    this.arrive?.();
    this.arrive = null;
    this.x = c.x;
    this.y = c.y;
    this.dir = 0;
  }
  faceToward(target: Cell) {
    const dx = target.x - this.x;
    const dy = target.y - this.y;
    if (Math.abs(dx) >= Math.abs(dy)) {
      this.dir = dx < 0 ? 3 : 2;
      this.facing = dx < 0 ? -1 : 1;
    } else {
      this.dir = dy < 0 ? 1 : 0;
    }
  }
  update(dt: number) {
    let budget = this.speed * dt;
    while (budget > 0 && this.path.length) {
      const t = this.path[0];
      const dx = t.x - this.x;
      const dy = t.y - this.y;
      const d = Math.hypot(dx, dy);
      if (d > 0.001) {
        if (Math.abs(dx) >= Math.abs(dy)) {
          this.dir = dx < 0 ? 3 : 2;
          this.facing = dx < 0 ? -1 : 1;
        } else {
          this.dir = dy < 0 ? 1 : 0;
        }
      }
      if (d <= budget) {
        this.x = t.x;
        this.y = t.y;
        budget -= d;
        this.walked += d;
        this.path.shift();
      } else {
        this.x += (dx / d) * budget;
        this.y += (dy / d) * budget;
        this.walked += budget;
        budget = 0;
      }
    }
    if (!this.path.length && this.arrive) {
      const done = this.arrive;
      this.arrive = null;
      this.dir = 0; // face the viewer nicely once settled
      done();
    }
  }
}

/** What a villager is up to: at home (free for idle life), out for a stroll, or taken by a scene. */
export type Activity = "home" | "stroll" | "scene";

export class Villager extends Mover {
  carrying = false;
  activity: Activity = "home";
  private hopUntil = 0;
  private hopStart = 0;
  private readonly idlePhase: number;

  constructor(
    readonly id: string,
    readonly sprite: number,
    public home: Cell,
  ) {
    super(home);
    let h = 2166136261;
    for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619);
    this.idlePhase = ((h >>> 0) % 1000) * 7.3;
  }
  get atHome() {
    return !this.moving && Math.round(this.x) === this.home.x && Math.round(this.y) === this.home.y;
  }
  goHome(speedFactor: number, via: Cell[] = []) {
    return this.walk([...via, this.home], speedFactor);
  }
  /** A little jump of joy (or a shrug). */
  hop(now: number, ms = 600) {
    this.hopStart = now;
    this.hopUntil = now + ms;
  }
  turn() {
    this.facing = this.facing === 1 ? -1 : 1;
    this.dir = this.dir === 0 ? (this.facing === -1 ? 3 : 2) : 0;
  }
  draw(
    ctx: CanvasRenderingContext2D,
    sheets: Sheets,
    now: number,
    selected = false,
    sceneSpotlight: "actor" | "target" | "refused-target" | null = null,
  ) {
    if (this.hidden) return;
    let lift = 0;
    if (now < this.hopUntil) {
      const t = (now - this.hopStart) / (this.hopUntil - this.hopStart);
      lift += Math.round(Math.sin(t * Math.PI * 2) ** 2 * 5);
    }
    // Anchor feet near bottom of the 16x16 tile so the 24x32 body rises cleanly above the road
    const cx = Math.round(this.x * TILE + TILE / 2);
    const footY = Math.round(this.y * TILE + TILE - 1);

    if (selected || sceneSpotlight) {
      ctx.save();
      const pulse = 0.85 + 0.15 * Math.sin(now / 150);
      if (selected || sceneSpotlight === "actor") {
        const rX = sceneSpotlight === "actor" ? 10.5 * pulse : 9;
        const rY = sceneSpotlight === "actor" ? 5.2 * pulse : 4.5;
        ctx.strokeStyle = "#ffd966";
        ctx.lineWidth = sceneSpotlight === "actor" ? 1.8 : 1.5;
        ctx.fillStyle = sceneSpotlight === "actor" ? "rgba(255, 217, 102, 0.30)" : "rgba(255, 217, 102, 0.24)";
        ctx.beginPath();
        ctx.ellipse(cx, footY - 1, rX, rY, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      } else {
        const isRefused = sceneSpotlight === "refused-target";
        ctx.strokeStyle = isRefused ? "#ff947d" : "#62e887";
        ctx.lineWidth = 1.6;
        ctx.fillStyle = isRefused ? "rgba(255, 148, 125, 0.24)" : "rgba(98, 232, 135, 0.24)";
        ctx.beginPath();
        ctx.ellipse(cx, footY - 1, 9.5 * pulse, 4.8 * pulse, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
      ctx.restore();
    }

    // Ground shadow stays put while the character hops
    ctx.fillStyle = "rgba(18, 28, 18, 0.30)";
    ctx.fillRect(cx - 6, footY - 2, 12, 3);
    ctx.fillRect(cx - 5, footY - 3, 10, 5);

    const row = Math.abs(this.sprite) % 12;
    let col: number;
    if (this.moving) {
      col = this.dir * 3 + WALK_CYCLE[Math.floor(this.walked * 3.4) % 4];
    } else if (this.dir === 0) {
      const t = now + this.idlePhase;
      const blinking = t % 4300 < 150;
      const breathing = (t % 2600) > 1550;
      col = blinking ? 13 : breathing ? 12 : 0;
    } else {
      col = this.dir * 3;
    }
    const frameId = row * SPRITE_COLS + col;
    const drawX = cx - Math.floor(SPRITE_W / 2);
    const drawY = footY - SPRITE_H + 2 - lift;
    drawTile(ctx, sheets, "v", frameId, drawX, drawY);

    if (this.carrying) {
      const spin = Math.floor(now / 130) % 4;
      const bob = Math.round(Math.sin(now / 150) * 1.5);
      // Coin center in its 24x32 frame is at y=20; -26 places it cleanly above tall hats and hair!
      drawTile(ctx, sheets, "v", COIN_ROW * SPRITE_COLS + spin, drawX, drawY - 26 + bob);
    }
  }
}

/** A spinning gold coin travelling the roads on its own. */
export class Token extends Mover {
  draw(ctx: CanvasRenderingContext2D, sheets: Sheets, now: number) {
    if (this.hidden) return;
    const cx = Math.round(this.x * TILE + TILE / 2);
    const py = Math.round(this.y * TILE) - 10 - Math.round(Math.sin(now / 120) * 2);
    // Soft glow beneath the travelling coin
    ctx.fillStyle = "rgba(253, 190, 83, 0.28)";
    ctx.beginPath();
    ctx.arc(cx, py + 20, 6, 0, Math.PI * 2);
    ctx.fill();
    const spin = Math.floor(now / 110) % 4;
    drawTile(ctx, sheets, "v", COIN_ROW * SPRITE_COLS + spin, cx - Math.floor(SPRITE_W / 2), py);
  }
}

/** Cozy pixel dust cloud + sparkles (e.g. when a new house is raised on `topology.changed`). */
export class Sparkle {
  private readonly bits: { a: number; v: number; c: string; puff?: boolean }[];
  constructor(
    readonly x: number,
    readonly y: number,
    readonly born: number,
    readonly life = 750,
    count = 12,
    dusty = false,
  ) {
    const colours = dusty
      ? ["#f5ebd6", "#e6d5b8", "#fdbe53", "#ffffff", "#d4be98"]
      : ["#fdbe53", "#fff3b8", "#ffffff", "#f09235"];
    this.bits = Array.from({ length: count }, (_, i) => ({
      a: (i / count) * Math.PI * 2 + Math.random() * 0.4,
      v: (dusty ? 11 : 8) + Math.random() * (dusty ? 12 : 8),
      c: colours[i % colours.length],
      puff: dusty && i % 2 === 0,
    }));
  }
  draw(ctx: CanvasRenderingContext2D, now: number): boolean {
    const t = (now - this.born) / this.life;
    if (t >= 1) return false;
    const cx = this.x * TILE;
    const cy = this.y * TILE;
    for (const b of this.bits) {
      const r = b.v * t * (2 - t);
      ctx.fillStyle = b.c;
      const s = b.puff ? (t < 0.5 ? 4 : 3) : t < 0.65 ? 2 : 1;
      ctx.globalAlpha = b.puff ? (1 - t) * 0.75 : 1;
      ctx.fillRect(Math.round(cx + Math.cos(b.a) * r), Math.round(cy + Math.sin(b.a) * r - t * 6), s, s);
    }
    ctx.globalAlpha = 1;
    return true;
  }
}
