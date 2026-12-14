import { afterEach, describe, expect, it, vi } from "vitest";
import { API_INVALID_JSON_CODE, API_NETWORK_CODE, API_TIMEOUT_CODE, ApiError, httpJson, isAbortError } from "./http";

describe("httpJson", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("parses JSON 200 responses and returns undefined on 204", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.endsWith("/empty")
          ? new Response(null, { status: 204 })
          : new Response(JSON.stringify({ ok: true }), { status: 200 }),
      ),
    );
    expect(await httpJson<{ ok: boolean }>("/api/v1", "/ping")).toEqual({ ok: true });
    expect(await httpJson<void>("/api/v1", "/empty")).toBeUndefined();
  });

  it("parses both nested {error:{code,message,details}} and flat action {code,message,details} error envelopes", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.endsWith("/nested")
          ? new Response(
              JSON.stringify({ error: { code: "E008", message: "Conflict", details: { conflict_kind: "owner_active_exists" } } }),
              { status: 409 },
            )
          : new Response(JSON.stringify({ code: "ROUTING_NO_ROUTE", message: "No trust route" }), { status: 400 }),
      ),
    );

    const e1 = await httpJson<never>("/api/v1", "/nested").catch((e: unknown) => e as ApiError);
    expect(e1).toBeInstanceOf(ApiError);
    expect(e1.status).toBe(409);
    expect(e1.code).toBe("E008");
    expect(e1.conflictKind).toBe("owner_active_exists");

    const e2 = await httpJson<never>("/api/v1", "/flat").catch((e: unknown) => e as ApiError);
    expect(e2).toBeInstanceOf(ApiError);
    expect(e2.status).toBe(400);
    expect(e2.code).toBe("ROUTING_NO_ROUTE");
    expect(e2.message).toBe("No trust route");
  });

  it("rejects with INVALID_JSON when a 200 body is HTML instead of JSON", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>proxy error</html>", { status: 200 })));
    const err = await httpJson<never>("/api/v1", "/bad").catch((e: unknown) => e as ApiError);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe(API_INVALID_JSON_CODE);
  });

  it("rejects with TIMEOUT when the request exceeds timeoutMs and with AbortError when caller aborts", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));

    const pTimeout = httpJson<never>("/api/v1", "/slow", { timeoutMs: 500 }).catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(500);
    const eTimeout = (await pTimeout) as ApiError;
    expect(eTimeout).toBeInstanceOf(ApiError);
    expect(eTimeout.code).toBe(API_TIMEOUT_CODE);

    const ctrl = new AbortController();
    const pAbort = httpJson<never>("/api/v1", "/cancel", { signal: ctrl.signal }).catch((e: unknown) => e);
    ctrl.abort();
    expect(isAbortError(await pAbort)).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("maps low-level fetch rejections to NETWORK ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    const err = await httpJson<never>("/api/v1", "/down").catch((e: unknown) => e as ApiError);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(0);
    expect(err.code).toBe(API_NETWORK_CODE);
  });
});
