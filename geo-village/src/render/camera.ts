// Interactive 2D camera for the village: drag-to-pan, cursor-anchored wheel zoom, two-finger touch pinch,
// bounds clamping, and gentle auto-focus on active scenes for compact screens.

import { TILE } from "../village/tiles";
import type { Cell, World } from "../village/world";

export const MIN_SCALE = 1.4;
export const MAX_SCALE = 6.0;

export class Camera {
  scale = 2.8;
  left = 0; // screen px of world (0,0)
  top = 0;
  vw = 0;
  vh = 0;
  /** Gently pan to keep active scenes inside the viewport unless the viewer recently panned manually. */
  autoFollow = true;
  private manualUntil = 0;
  private focusTarget: Cell | null = null;

  /** Pick a crisp default zoom: fits desktop/tablet windows cleanly without clipping side houses, while keeping mobile >= 2.4x. */
  pickDefaultScale(vw: number, vh: number, coreW: number, coreH: number): number {
    const fit = Math.min((vw - 36) / (coreW * TILE), (vh - 96) / (coreH * TILE));
    if (vw < 860) {
      return clamp(Math.round(fit * 1.08 * 4) / 4, 2.4, 4.0);
    }
    return clamp(Math.floor(fit * 20) / 20, MIN_SCALE, 4.0);
  }

  /** Frame the village core nicely in the viewport (`exactFit`: fit the whole village even on narrow screens when `⌂` is clicked). */
  fit(world: World, vw: number, vh: number, exactFit = false) {
    this.vw = vw;
    this.vh = vh;
    if (exactFit) {
      const fit = Math.min((vw - 32) / (world.coreW * TILE), (vh - 96) / (world.coreH * TILE));
      this.scale = clamp(Math.floor(fit * 20) / 20, MIN_SCALE, 4.0);
    } else {
      this.scale = this.pickDefaultScale(vw, vh, world.coreW, world.coreH);
    }
    const cx = (world.ox + world.coreW / 2) * TILE;
    // Frame slightly higher so the bottom-center RPG narrator scroll sits cleanly over the bottom forest margin
    const cy = (world.oy + world.coreH / 2 + 1.25) * TILE;
    this.left = Math.round(vw / 2 - cx * this.scale);
    this.top = Math.round(vh / 2 - cy * this.scale);
    this.manualUntil = 0;
    this.clampToWorld(world);
  }

  /** Keep the same world centre when the browser window resizes. */
  resize(world: World, vw: number, vh: number) {
    if (this.vw <= 0 || this.vh <= 0) {
      this.fit(world, vw, vh);
      return;
    }
    const worldCx = (this.vw / 2 - this.left) / this.scale;
    const worldCy = (this.vh / 2 - this.top) / this.scale;
    this.vw = vw;
    this.vh = vh;
    this.left = Math.round(vw / 2 - worldCx * this.scale);
    this.top = Math.round(vh / 2 - worldCy * this.scale);
    this.clampToWorld(world);
  }

  /** Zoom around a screen point `(sx, sy)` so what is under the cursor stays put. */
  zoomAt(factor: number, sx: number, sy: number, world: World | null, now = performance.now()) {
    const next = clamp(Math.round(this.scale * factor * 20) / 20, MIN_SCALE, MAX_SCALE);
    if (Math.abs(next - this.scale) < 0.001) return;
    const wx = (sx - this.left) / this.scale;
    const wy = (sy - this.top) / this.scale;
    this.scale = next;
    this.left = Math.round(sx - wx * this.scale);
    this.top = Math.round(sy - wy * this.scale);
    this.manualUntil = now + 7000;
    if (world) this.clampToWorld(world);
  }

  panBy(dx: number, dy: number, world: World | null, now = performance.now()) {
    this.left = Math.round(this.left + dx);
    this.top = Math.round(this.top + dy);
    this.manualUntil = now + 9000;
    if (world) this.clampToWorld(world);
  }

  /** Center smoothly on a tile coordinate `(tx, ty)`. */
  focusOn(cell: Cell | null) {
    this.focusTarget = cell;
  }

  /** Immediate jump-to-tile (e.g. clicking a neighbour in the inspector card). */
  centerOnTile(tx: number, ty: number, world: World | null) {
    this.left = Math.round(this.vw / 2 - (tx + 0.5) * TILE * this.scale);
    this.top = Math.round(this.vh / 2 - (ty + 0.5) * TILE * this.scale);
    if (world) this.clampToWorld(world);
  }

  /** Per-frame smooth follow when an active scene moves outside the comfortable middle of a smaller viewport. */
  tick(dt: number, now: number, world: World | null): boolean {
    if (!world || !this.autoFollow || !this.focusTarget || now < this.manualUntil) return false;
    const [sx, sy] = this.toScreen(this.focusTarget.x + 0.5, this.focusTarget.y + 0.5);
    const padX = Math.min(180, this.vw * 0.26);
    const padY = Math.min(150, this.vh * 0.26);
    let wantDx = 0;
    let wantDy = 0;
    if (sx < padX || sx > this.vw - padX) wantDx = this.vw / 2 - sx;
    if (sy < padY + 36 || sy > this.vh - padY) wantDy = this.vh / 2 - sy;
    if (Math.abs(wantDx) < 2 && Math.abs(wantDy) < 2) return false;

    const k = 1 - Math.exp(-dt * 4.5);
    const prevL = this.left;
    const prevT = this.top;
    this.left = Math.round(this.left + wantDx * k);
    this.top = Math.round(this.top + wantDy * k);
    this.clampToWorld(world);
    return this.left !== prevL || this.top !== prevT;
  }

  toScreen = (tx: number, ty: number): [number, number] => [
    this.left + tx * TILE * this.scale,
    this.top + ty * TILE * this.scale,
  ];

  toTile(sx: number, sy: number): { x: number; y: number } {
    return {
      x: (sx - this.left) / (TILE * this.scale),
      y: (sy - this.top) / (TILE * this.scale),
    };
  }

  clampToWorld(world: World) {
    const mapW = world.w * TILE * this.scale;
    const mapH = world.h * TILE * this.scale;
    if (mapW <= this.vw) {
      this.left = Math.round((this.vw - mapW) / 2);
    } else {
      this.left = clamp(this.left, Math.round(this.vw - mapW), 0);
    }
    if (mapH <= this.vh) {
      this.top = Math.round((this.vh - mapH) / 2);
    } else {
      this.top = clamp(this.top, Math.round(this.vh - mapH), 0);
    }
  }
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

export interface CameraInputCallbacks {
  getWorld: () => World | null;
  onChange: () => void;
  onTap: (clientX: number, clientY: number) => void;
}

/** Wires pointer drag, two-finger pinch zoom, wheel zoom, and clean tap detection on `el`. */
export function attachCameraInput(el: HTMLElement, camera: Camera, cb: CameraInputCallbacks) {
  const pointers = new Map<number, { x: number; y: number }>();
  let downAt: { x: number; y: number; moved: number } | null = null;
  let lastPinchDist = 0;

  el.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.14 : 1 / 1.14;
      camera.zoomAt(factor, e.clientX, e.clientY, cb.getWorld());
      cb.onChange();
    },
    { passive: false },
  );

  el.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    el.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 1) {
      downAt = { x: e.clientX, y: e.clientY, moved: 0 };
      el.classList.add("dragging");
    } else if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      lastPinchDist = Math.hypot(b.x - a.x, b.y - a.y);
      downAt = null;
    }
  });

  el.addEventListener("pointermove", (e) => {
    const prev = pointers.get(e.pointerId);
    if (!prev) return;
    const cur = { x: e.clientX, y: e.clientY };
    pointers.set(e.pointerId, cur);

    if (pointers.size === 1) {
      const dx = cur.x - prev.x;
      const dy = cur.y - prev.y;
      if (downAt) downAt.moved += Math.hypot(dx, dy);
      if (!downAt || downAt.moved > 4) {
        camera.panBy(dx, dy, cb.getWorld());
        cb.onChange();
      }
    } else if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      const dist = Math.hypot(b.x - a.x, b.y - a.y);
      const midX = (a.x + b.x) / 2;
      const midY = (a.y + b.y) / 2;
      if (lastPinchDist > 12 && dist > 12) {
        camera.zoomAt(dist / lastPinchDist, midX, midY, cb.getWorld());
        cb.onChange();
      }
      lastPinchDist = dist;
    }
  });

  const release = (e: PointerEvent) => {
    pointers.delete(e.pointerId);
    if (pointers.size === 0) {
      el.classList.remove("dragging");
      if (downAt && downAt.moved <= 6) cb.onTap(e.clientX, e.clientY);
      downAt = null;
      lastPinchDist = 0;
    } else if (pointers.size === 1) {
      lastPinchDist = 0;
    }
  };
  el.addEventListener("pointerup", release);
  el.addEventListener("pointercancel", release);
}
