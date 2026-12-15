import { describe, expect, it } from "vitest";
import { sampleChevrons } from "./roadEffects";

describe("roadEffects chevron direction & motion", () => {
  it("moves chevrons strictly forward in the exact direction their arrow tips point", () => {
    // Road going left-to-right (0,0) -> (120,0)
    const rightPts: [number, number][] = [[0, 0], [120, 0]];
    const c1 = sampleChevrons(rightPts, 24, 6);
    const c2 = sampleChevrons(rightPts, 24, 10); // later in time (+4px phase)
    expect(c1.length).toBeGreaterThan(2);
    expect(c1[0].ux).toBeCloseTo(1, 5);
    expect(c1[0].uy).toBeCloseTo(0, 5);
    expect(c2[0].x).toBeGreaterThan(c1[0].x); // moved +x, matching tip (+ux = +1)

    // Road going bottom-to-top (0,120) -> (0,0)
    const upPts: [number, number][] = [[0, 120], [0, 0]];
    const u1 = sampleChevrons(upPts, 24, 6);
    const u2 = sampleChevrons(upPts, 24, 10);
    expect(u1[0].ux).toBeCloseTo(0, 5);
    expect(u1[0].uy).toBeCloseTo(-1, 5); // tip points up (-y)
    expect(u2[0].y).toBeLessThan(u1[0].y); // moved up (-y), matching tip!
  });
});
