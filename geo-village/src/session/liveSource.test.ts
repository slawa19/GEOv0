import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/http";
import { LiveSource } from "./liveSource";

const SCENARIO = "community-story-10";
const RUN = "run_live";
const ts = "2026-12-02T18:00:00.000000Z";
const id = (seq: number, run = RUN) => `evt_${run}_${String(seq).padStart(6, "0")}`;

type Call = { method: string; path: string; body: unknown; headers: Record<string, string> };
type Handler = (call: Call, signal: AbortSignal | undefined) => Response | Promise<Response>;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

/** An SSE answer: the given frames, then EOF (`close`) or an open stream until the request is aborted. */
function sse(frames: object[], signal: AbortSignal | undefined, close = false): Response {
  const text = frames.map((e) => `id: ${(e as { event_id: string }).event_id}\nevent: simulator.event\ndata: ${JSON.stringify(e)}\n\n`).join("");
  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      c.enqueue(new TextEncoder().encode(text));
      if (close) c.close();
      else signal?.addEventListener("abort", () => c.error(new DOMException("Aborted", "AbortError")));
    },
  });
  return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

const runStatus = (seq: number, state = "running", run = RUN) => ({
  event_id: id(seq, run),
  ts,
  type: "run_status",
  run_id: run,
  scenario_id: SCENARIO,
  state,
});
const txUpdated = (seq: number, run = RUN) => ({ event_id: id(seq, run), ts, type: "tx.updated", equivalent: "UAH", from: "a", to: "b" });
const snapshot = { equivalent: "UAH", generated_at: ts, nodes: [{ id: `${RUN}:p1` }], links: [] };

let calls: Call[];
function installFetch(handler: Handler) {
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const url = new URL(input, "http://village.test");
      const call: Call = {
        method: (init.method ?? "GET").toUpperCase(),
        path: url.pathname.replace(/^\/api\/v1/, "") + url.search,
        body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
        headers: (init.headers ?? {}) as Record<string, string>,
      };
      calls.push(call);
      return handler(call, init.signal ?? undefined);
    }),
  );
}

/** The common routes; `over` answers first, `undefined` falls through. */
function routes(over: (c: Call, s: AbortSignal | undefined) => Response | Promise<Response> | undefined): Handler {
  return (c, s) => {
    const own = over(c, s);
    if (own) return own;
    const key = `${c.method} ${c.path}`;
    if (key === "POST /simulator/session/ensure") return json({ actor_kind: "anon", owner_id: "anon:1" });
    if (key === `GET /simulator/scenarios/${SCENARIO}`) return json({ scenario_id: SCENARIO, episodes: [] });
    if (key === `GET /simulator/runs/${RUN}`) return json({ run_id: RUN, scenario_id: SCENARIO, state: "running" });
    if (key === `GET /simulator/runs/${RUN}/graph/snapshot?equivalent=UAH`) return json(snapshot);
    if (key === `GET /simulator/runs/${RUN}/events?equivalent=UAH`) return sse([runStatus(2), txUpdated(3)], s);
    return json({ error: { code: "E404", message: `no route ${key}` } }, 404);
  };
}

function record(src: LiveSource) {
  const log: string[] = [];
  src.on("scenario", (s) => log.push(`scenario:${s.scenario_id}`));
  src.on("status", (s) => log.push(`status:${s.state}`));
  src.on("snapshot", (_s, runId) => log.push(`snapshot:${runId}`));
  src.on("connection", (c) => log.push(`connection:${c}`));
  src.on("event", (e) => log.push(`event:${e.type}:${e.event_id.slice(-2)}`));
  return log;
}

/** Waits on real `setImmediate` turns (not faked below), so fake time does not move while we wait. */
async function until(cond: () => boolean, turns = 500): Promise<void> {
  for (let i = 0; i < turns; i++) {
    if (cond()) return;
    await new Promise((r) => setImmediate(r));
  }
  throw new Error("condition not reached");
}

const sources: LiveSource[] = [];
function source() {
  const src = new LiveSource({ scenarioId: SCENARIO });
  sources.push(src);
  return src;
}

describe("LiveSource boot", () => {
  beforeEach(() => vi.spyOn(Math, "random").mockReturnValue(0.5)); // no jitter
  afterEach(() => {
    for (const s of sources.splice(0)) s.dispose();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("attaches to the owner's active run of the same scenario: snapshot first, then admitted events", async () => {
    installFetch(routes((c) => (c.path === "/simulator/runs/active" ? json({ run_id: RUN }) : undefined)));
    const src = source();
    const log = record(src);
    await src.start();
    expect(src.runId).toBe(RUN);
    await vi.waitFor(() => expect(log).toContain("event:tx.updated:03"));

    expect(log).toEqual([
      "connection:connecting",
      `scenario:${SCENARIO}`,
      "status:running",
      `snapshot:${RUN}`,
      "connection:live",
      "event:run_status:02",
      "status:running",
      "event:tx.updated:03",
    ]);
    expect(calls.some((c) => c.method === "POST" && c.path === "/simulator/runs")).toBe(false);
    const events = calls.find((c) => c.path.includes("/events"))!;
    expect(events.headers.Accept).toBe("text/event-stream");
    expect(events.headers["Last-Event-ID"]).toBeUndefined();
  });

  it("starts a new run with only scenario_id when there is no active run (or it is of another scenario)", async () => {
    installFetch(
      routes((c) => {
        if (c.path === "/simulator/runs/active") return json({ run_id: "run_old" });
        if (c.path === "/simulator/runs/run_old") return json({ run_id: "run_old", scenario_id: "other", state: "running" });
        if (c.method === "POST" && c.path === "/simulator/runs") return json({ run_id: RUN });
        return undefined;
      }),
    );
    const src = source();
    const log = record(src);
    await src.start();
    expect(src.runId).toBe(RUN);
    const post = calls.find((c) => c.method === "POST" && c.path === "/simulator/runs")!;
    expect(post.body).toEqual({ scenario_id: SCENARIO }); // no intensity_percent: the scenario's own 0 applies
    expect(log.slice(0, 4)).toEqual(["connection:connecting", `scenario:${SCENARIO}`, "status:running", `snapshot:${RUN}`]);
  });

  it("on 409 attaches to the active run", async () => {
    let activeReads = 0;
    installFetch(
      routes((c) => {
        if (c.path === "/simulator/runs/active") return json({ run_id: activeReads++ === 0 ? null : RUN });
        if (c.method === "POST" && c.path === "/simulator/runs") {
          return json({ error: { code: "E008", message: "Owner already has an active run", details: { conflict_kind: "owner_active_exists" } } }, 409);
        }
        return undefined;
      }),
    );
    const src = source();
    const log = record(src);
    await src.start();
    expect(src.runId).toBe(RUN);
    expect(activeReads).toBe(2);
    expect(log).toContain(`snapshot:${RUN}`);
  });

  it("a 409 with no active run to attach to (global limit) fails the start with the server's reason", async () => {
    installFetch(
      routes((c) => {
        if (c.path === "/simulator/runs/active") return json({ run_id: null });
        if (c.method === "POST" && c.path === "/simulator/runs") {
          return json(
            { error: { code: "E008", message: "Global active runs limit reached", details: { conflict_kind: "global_active_limit" } } },
            409,
          );
        }
        return undefined;
      }),
    );
    const src = source();
    const log = record(src);
    const err = await src.start().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(409);
    expect((err as ApiError).conflictKind).toBe("global_active_limit");
    expect(log.at(-1)).toBe("connection:error");
  });
});

describe("LiveSource stream loop", () => {
  beforeEach(() => vi.spyOn(Math, "random").mockReturnValue(0.5));
  afterEach(() => {
    for (const s of sources.splice(0)) s.dispose();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("reconnects after EOF with the cursor, and on 410 re-reads the snapshot and reconnects without it", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    let connects = 0;
    installFetch(
      routes((c, s) => {
        if (c.path === "/simulator/runs/active") return json({ run_id: RUN });
        if (c.path.startsWith(`/simulator/runs/${RUN}/events`)) {
          connects++;
          if (connects === 1) return sse([runStatus(2), txUpdated(3)], s, true); // then EOF
          if (connects === 2) return json({ error: { code: "E410", message: "cursor gone" } }, 410);
          return sse([runStatus(9), txUpdated(10)], s);
        }
        return undefined;
      }),
    );
    const src = source();
    const log = record(src);
    await src.start();
    await until(() => log.includes("connection:reconnecting"));
    expect(connects).toBe(1);

    await vi.advanceTimersByTimeAsync(999);
    expect(connects).toBe(1);
    await vi.advanceTimersByTimeAsync(1); // back-off step 1: 1000 ms (jitter off)
    await until(() => log.includes("event:tx.updated:10"));

    const streams = calls.filter((c) => c.path.includes("/events"));
    expect(streams.map((c) => c.headers["Last-Event-ID"])).toEqual([undefined, id(3), undefined]);
    expect(log.filter((l) => l.startsWith("snapshot:"))).toHaveLength(2);
    const resyncAt = log.lastIndexOf(`snapshot:${RUN}`);
    expect(log.indexOf("event:tx.updated:10")).toBeGreaterThan(resyncAt);
  });

  it("buffers events arriving while the 410 resync snapshot is still in flight and replays them after snapshot", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    let connects = 0;
    let snapReads = 0;
    let releaseSecondSnap!: (r: Response) => void;
    let enqueueAfterBootstrap!: (ev: object) => void;

    installFetch(
      routes((c, s) => {
        if (c.path === "/simulator/runs/active") return json({ run_id: RUN });
        if (c.path === `/simulator/runs/${RUN}/graph/snapshot?equivalent=UAH`) {
          snapReads++;
          if (snapReads === 1) return json(snapshot);
          return new Promise<Response>((resolve) => {
            releaseSecondSnap = resolve;
          });
        }
        if (c.path.startsWith(`/simulator/runs/${RUN}/events`)) {
          connects++;
          if (connects === 1) return sse([runStatus(2), txUpdated(3)], s, true);
          if (connects === 2) return json({ error: { code: "E410", message: "cursor gone" } }, 410);
          const enc = new TextEncoder();
          const stream = new ReadableStream<Uint8Array>({
            start(ctrl) {
              const pushEv = (e: object) => {
                ctrl.enqueue(enc.encode(`id: ${(e as { event_id: string }).event_id}\ndata: ${JSON.stringify(e)}\n\n`));
              };
              pushEv(runStatus(9));
              enqueueAfterBootstrap = pushEv;
              s?.addEventListener("abort", () => ctrl.error(new DOMException("Aborted", "AbortError")));
            },
          });
          return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } });
        }
        return undefined;
      }),
    );

    const src = source();
    const log = record(src);
    await src.start();
    await until(() => log.includes("connection:reconnecting"));
    await vi.advanceTimersByTimeAsync(1000);
    await until(() => snapReads === 2);

    // Publish event 11 WHILE snapshot #2 is still in flight!
    enqueueAfterBootstrap(txUpdated(11));
    await new Promise((r) => setImmediate(r));
    expect(log).not.toContain("event:tx.updated:11"); // held in resync buffer until snapshot lands

    releaseSecondSnap(json(snapshot));
    await until(() => log.includes("event:tx.updated:11"));
    const secondSnapIdx = log.lastIndexOf(`snapshot:${RUN}`);
    expect(log.indexOf("event:tx.updated:11")).toBeGreaterThan(secondSnapIdx);
  });

  it("goes offline when the stream ends and the run has stopped; dispose() leaves no timers", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    let stopped = false;
    installFetch(
      routes((c, s) => {
        if (c.path === "/simulator/runs/active") return json({ run_id: RUN });
        if (c.path === `/simulator/runs/${RUN}` && stopped) return json({ run_id: RUN, scenario_id: SCENARIO, state: "stopped" });
        if (c.path.startsWith(`/simulator/runs/${RUN}/events`)) {
          stopped = true;
          return sse([runStatus(2, "stopped")], s, true);
        }
        return undefined;
      }),
    );
    const src = source();
    const log = record(src);
    await src.start();
    await until(() => log.at(-1) === "connection:offline");
    src.dispose();
    expect(vi.getTimerCount()).toBe(0);
  });
});
