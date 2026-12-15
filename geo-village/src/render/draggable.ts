// Grid-snapped drag-and-drop manager for floating RPG UI windows (`#inspector` and `#caption`).
// Uses explicit `[data-drag-handle]` zones so interactive controls (`<select>`, `<input>`, buttons, chips, `×`)
// never conflict with window dragging, and shows an unobtrusive 24px grid + snap target ghost while dragging.

export const SNAP_GRID_PX = 24;
export const VIEWPORT_PAD_PX = 10;
const DRAG_THRESHOLD_PX = 3;

export interface WindowPos {
  left: number;
  top: number;
}

/** Clamp `(left, top)` so a window of `(winW, winH)` stays comfortably inside `(viewW, viewH)`. */
export function clampWindowPosition(
  left: number,
  top: number,
  winW: number,
  winH: number,
  viewW: number,
  viewH: number,
  pad = VIEWPORT_PAD_PX,
): WindowPos {
  const maxLeft = Math.max(pad, viewW - winW - pad);
  const maxTop = Math.max(pad, viewH - winH - pad);
  return {
    left: Math.round(Math.max(pad, Math.min(maxLeft, left))),
    top: Math.round(Math.max(pad, Math.min(maxTop, top))),
  };
}

/** Snap `(rawLeft, rawTop)` to the nearest `grid` intersection, clamped safely within `(viewW, viewH)`. */
export function snapWindowPosition(
  rawLeft: number,
  rawTop: number,
  winW: number,
  winH: number,
  viewW: number,
  viewH: number,
  grid = SNAP_GRID_PX,
  pad = VIEWPORT_PAD_PX,
): WindowPos {
  const g = Math.max(1, grid);
  const snappedLeft = Math.round(rawLeft / g) * g;
  const snappedTop = Math.round(rawTop / g) * g;
  return clampWindowPosition(snappedLeft, snappedTop, winW, winH, viewW, viewH, pad);
}

/**
 * Returns true ONLY when the event target is inside an explicit `[data-drag-handle]` of `panel`
 * and is NOT inside any interactive control (`button`, `select`, `input`, `textarea`, `a`, `label`).
 */
export function isDragHandleTarget(target: EventTarget | null, panel: { contains: (el: Node) => boolean }): boolean {
  if (!target || typeof (target as Element).closest !== "function") return false;
  const el = target as Element;
  if (el.closest("button, select, input, textarea, a, label, option")) return false;
  const handle = el.closest("[data-drag-handle]");
  return Boolean(handle && panel.contains(handle));
}

interface ManagedWindow {
  panel: HTMLElement;
  placed: WindowPos | null;
}

export class WindowDragManager {
  private readonly windows = new Map<HTMLElement, ManagedWindow>();
  private readonly gridEl: HTMLElement;
  private readonly ghostEl: HTMLElement;
  private topZ = 10;

  constructor(private readonly stageEl: HTMLElement) {
    this.gridEl = document.createElement("div");
    this.gridEl.className = "snap-grid";
    this.gridEl.setAttribute("aria-hidden", "true");

    this.ghostEl = document.createElement("div");
    this.ghostEl.className = "snap-ghost";
    this.ghostEl.setAttribute("aria-hidden", "true");
    this.ghostEl.hidden = true;

    this.stageEl.append(this.gridEl, this.ghostEl);
  }

  /** Register a floating panel (`#inspector`, `#caption`) for handle-only grid-snapped dragging. */
  register(panel: HTMLElement) {
    if (this.windows.has(panel)) return;
    const entry: ManagedWindow = { panel, placed: null };
    this.windows.set(panel, entry);

    // Prevent clicks, drags, and wheel scrolling inside UI windows from panning/zooming the village canvas
    panel.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      this.bringToFront(panel);
    });
    panel.addEventListener("wheel", (e) => e.stopPropagation(), { passive: true });

    // Double-clicking the drag handle restores the default docked corner/edge position
    panel.addEventListener("dblclick", (e) => {
      if (!isDragHandleTarget(e.target, panel)) return;
      e.preventDefault();
      this.resetPosition(panel);
    });

    let activePointerId: number | null = null;
    let startClientX = 0;
    let startClientY = 0;
    let originLeft = 0;
    let originTop = 0;
    let winW = 0;
    let winH = 0;
    let dragging = false;
    let lastTapAt = 0;
    let lastTapX = 0;
    let lastTapY = 0;

    panel.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.pointerType === "mouse") return;
      if (!isDragHandleTarget(e.target, panel)) return;

      const now = performance.now();
      if (now - lastTapAt < 360 && Math.hypot(e.clientX - lastTapX, e.clientY - lastTapY) < 14) {
        lastTapAt = 0;
        activePointerId = null;
        this.resetPosition(panel);
        return;
      }
      lastTapAt = now;
      lastTapX = e.clientX;
      lastTapY = e.clientY;

      const rect = panel.getBoundingClientRect();
      activePointerId = e.pointerId;
      startClientX = e.clientX;
      startClientY = e.clientY;
      originLeft = rect.left;
      originTop = rect.top;
      winW = rect.width;
      winH = rect.height;
      dragging = false;
    });

    panel.addEventListener("pointermove", (e) => {
      if (activePointerId !== e.pointerId) return;
      const dx = e.clientX - startClientX;
      const dy = e.clientY - startClientY;

      if (!dragging) {
        if (Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) return;
        dragging = true;
        lastTapAt = 0;
        panel.setPointerCapture(e.pointerId);
        panel.classList.add("is-placed", "is-dragging");
        this.stageEl.classList.add("window-dragging");
        this.ghostEl.hidden = false;
      }

      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 720;
      const live = clampWindowPosition(originLeft + dx, originTop + dy, winW, winH, vw, vh);
      const snapped = snapWindowPosition(originLeft + dx, originTop + dy, winW, winH, vw, vh);

      panel.style.left = `${live.left}px`;
      panel.style.top = `${live.top}px`;

      this.ghostEl.style.left = `${snapped.left}px`;
      this.ghostEl.style.top = `${snapped.top}px`;
      this.ghostEl.style.width = `${Math.round(winW)}px`;
      this.ghostEl.style.height = `${Math.round(winH)}px`;
    });

    const finishDrag = (e: PointerEvent) => {
      if (activePointerId !== e.pointerId) return;
      activePointerId = null;
      if (!dragging) return;
      dragging = false;

      const dx = e.clientX - startClientX;
      const dy = e.clientY - startClientY;
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 720;
      const snapped = snapWindowPosition(originLeft + dx, originTop + dy, winW, winH, vw, vh);

      entry.placed = snapped;
      panel.classList.remove("is-dragging");
      panel.style.left = `${snapped.left}px`;
      panel.style.top = `${snapped.top}px`;

      this.stageEl.classList.remove("window-dragging");
      this.ghostEl.hidden = true;
    };

    panel.addEventListener("pointerup", finishDrag);
    panel.addEventListener("pointercancel", finishDrag);
  }

  private bringToFront(panel: HTMLElement) {
    this.topZ++;
    panel.style.zIndex = String(this.topZ);
  }

  /** Reset `panel` back to its CSS-defined default anchor (e.g. top-right for `#inspector`, bottom-center for `#caption`). */
  resetPosition(panel: HTMLElement) {
    const entry = this.windows.get(panel);
    if (!entry) return;
    entry.placed = null;
    panel.classList.remove("is-placed", "is-dragging");
    panel.style.left = "";
    panel.style.top = "";
  }

  /** Re-apply and viewport-clamp a custom dragged position after content height or window size changes. */
  keepInBounds(panel: HTMLElement) {
    const entry = this.windows.get(panel);
    if (!entry?.placed || panel.hidden) return;
    const rect = panel.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 720;
    const clamped = snapWindowPosition(entry.placed.left, entry.placed.top, rect.width, rect.height, vw, vh);
    entry.placed = clamped;
    panel.classList.add("is-placed");
    panel.style.left = `${clamped.left}px`;
    panel.style.top = `${clamped.top}px`;
  }

  keepAllInBounds() {
    for (const entry of this.windows.values()) this.keepInBounds(entry.panel);
  }
}
