import { describe, expect, it } from "vitest";
import { Camera, MAX_SCALE, MIN_SCALE } from "./camera";
import { placeResidents } from "../village/layout";
import { TILE } from "../village/tiles";
import { buildWorld } from "../village/world";

function sampleWorld() {
  const nodes = [
    { id: "r:p1", name: "Олена", type: "person" },
    { id: "r:p2", name: "Пекарня", type: "business" },
  ];
  const res = placeResidents(nodes, ["cs_olena", "cs_bakery"], new Set());
  return buildWorld(res, [{ source: "r:p2", target: "r:p1" }], 1280, 720, 2.8, TILE);
}

describe("Camera", () => {
  it("picks a generous default zoom (>= 2.4x) even on narrow screens so pixel art stays readable", () => {
    const cam = new Camera();
    expect(cam.pickDefaultScale(390, 844, 38, 24)).toBeGreaterThanOrEqual(2.4);
    expect(cam.pickDefaultScale(1920, 1080, 38, 24)).toBeGreaterThanOrEqual(2.5);
  });

  it("zoomAt keeps the world point under the cursor stationary and clamps to [MIN_SCALE, MAX_SCALE]", () => {
    const world = sampleWorld();
    const cam = new Camera();
    cam.fit(world, 1280, 720);
    const sx = 520;
    const sy = 310;
    const before = cam.toTile(sx, sy);
    cam.zoomAt(1.5, sx, sy, null);
    const after = cam.toTile(sx, sy);
    expect(after.x).toBeCloseTo(before.x, 1);
    expect(after.y).toBeCloseTo(before.y, 1);

    cam.zoomAt(100, sx, sy, world);
    expect(cam.scale).toBe(MAX_SCALE);
    cam.zoomAt(0.001, sx, sy, world);
    expect(cam.scale).toBe(MIN_SCALE);
  });

  it("auto-follows a focus target outside the safe zone unless manually overridden", () => {
    const world = sampleWorld();
    const cam = new Camera();
    cam.fit(world, 480, 360);
    const startLeft = cam.left;
    cam.focusOn({ x: world.ox + 2, y: world.oy + 4 });
    const moved = cam.tick(0.2, 1000, world);
    expect(moved).toBe(true);
    expect(cam.left).not.toBe(startLeft);

    // Manual pan suppresses auto-follow temporarily
    cam.panBy(-40, 0, world, 2000);
    const pannedLeft = cam.left;
    expect(cam.tick(0.2, 2500, world)).toBe(false);
    expect(cam.left).toBe(pannedLeft);
  });
});
