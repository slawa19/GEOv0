import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
// @ts-expect-error plain ESM server script
import { createVillageServer } from "../../server.mjs";

describe("Node.js standalone demo server (server.mjs)", () => {
  const srv = createVillageServer();
  let baseUrl = "";

  beforeAll(
    () =>
      new Promise<void>((resolve) => {
        srv.listen(0, "127.0.0.1", () => {
          const { port } = srv.address() as AddressInfo;
          baseUrl = `http://127.0.0.1:${port}`;
          resolve();
        });
      }),
  );

  afterAll(
    () =>
      new Promise<void>((resolve) => {
        srv.close(() => resolve());
      }),
  );

  it("auto-discovers scenario recordings at /api/demo/recordings", async () => {
    const res = await fetch(`${baseUrl}/api/demo/recordings`);
    expect(res.status).toBe(200);
    const body = (await res.json()) as { mode: string; items: { scenario_id: string }[] };
    expect(body.mode).toBe("replay");
    expect(body.items.some((i) => i.scenario_id === "community-story-10")).toBe(true);
  });

  it("serves index.html with __VILLAGE_DEFAULT_MODE__='replay' injected when no backend is configured", async () => {
    const res = await fetch(`${baseUrl}/`);
    expect(res.status).toBe(200);
    const html = await res.text();
    expect(html).toContain('window.__VILLAGE_DEFAULT_MODE__="replay"');
  });
});
