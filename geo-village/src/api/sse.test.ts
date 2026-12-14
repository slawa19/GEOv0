import { afterEach, describe, expect, it, vi } from "vitest";
import { connectSse, createSseParser, type SseFrame } from "./sse";

function parseAll(chunks: string[]): SseFrame[] {
  const parser = createSseParser();
  return chunks.flatMap((c) => parser.push(c));
}

describe("createSseParser", () => {
  const wire = 'id: evt_r_000001\nevent: simulator.event\ndata: {"type":"run_status"}\n\n';

  it("parses a whole frame", () => {
    expect(parseAll([wire])).toEqual([{ id: "evt_r_000001", event: "simulator.event", data: '{"type":"run_status"}' }]);
  });

  it("gives the same frames however the text is split, one character at a time included", () => {
    const two = wire + wire.replace("000001", "000002");
    const whole = parseAll([two]);
    expect(whole).toHaveLength(2);
    expect(parseAll(two.split(""))).toEqual(whole);
    expect(parseAll([two.slice(0, 17), two.slice(17, 60), two.slice(60)])).toEqual(whole);
  });

  it("emits nothing until the blank line that ends the frame", () => {
    const parser = createSseParser();
    expect(parser.push("id: a\ndata: x\n")).toEqual([]);
    expect(parser.push("\n")).toEqual([{ id: "a", event: null, data: "x" }]);
  });

  it("accepts CRLF and lone CR line ends, a CRLF split between chunks included", () => {
    const crlf = wire.replace(/\n/g, "\r\n");
    expect(parseAll([crlf])).toEqual(parseAll([wire]));
    const cut = crlf.indexOf("\r\n") + 1; // chunk ends between CR and LF
    expect(parseAll([crlf.slice(0, cut), crlf.slice(cut)])).toEqual(parseAll([wire]));
    expect(parseAll([wire.replace(/\n/g, "\r")])).toEqual(parseAll([wire]));
  });

  it("ignores comments (keep-alive) and frames without data", () => {
    expect(parseAll([": keep-alive\n\n", "id: only-id\n\n", ": c\n", wire])).toEqual(parseAll([wire]));
  });

  it("joins multi-line data with LF and drops only one space after the colon", () => {
    expect(parseAll(["data: line one\ndata:line two\ndata:  indented\n\n"])).toEqual([
      { id: null, event: null, data: "line one\nline two\n indented" },
    ]);
  });
});

describe("connectSse", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  function streamOf(parts: string[], close: boolean): ReadableStream<Uint8Array> {
    const enc = new TextEncoder();
    return new ReadableStream<Uint8Array>({
      start(c) {
        for (const p of parts) c.enqueue(enc.encode(p));
        if (close) c.close();
      },
    });
  }

  it("sends Accept and Last-Event-ID, delivers frames and ends with eof", async () => {
    const fetchMock = vi.fn(async () => new Response(streamOf([": hi\n\n", "id: e1\ndata: {}\n\n"], true), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const frames: SseFrame[] = [];
    const end = await connectSse("/events", { lastEventId: "e0", onFrame: (f) => frames.push(f) });
    expect(end).toEqual({ kind: "eof" });
    expect(frames).toEqual([{ id: "e1", event: null, data: "{}" }]);
    const init = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const headers = init[1].headers as Record<string, string>;
    expect(headers.Accept).toBe("text/event-stream");
    expect(headers["Last-Event-ID"]).toBe("e0");
  });

  it("reports an HTTP refusal by its status", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("gone", { status: 410 })));
    expect(await connectSse("/events", { onFrame: () => undefined })).toEqual({ kind: "http-error", status: 410 });
  });

  it("ends with idle-timeout when the open stream stays silent, and with aborted on the caller's signal", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(streamOf(["data: 1\n\n"], false), { status: 200 })));
    const idle = connectSse("/events", { onFrame: () => undefined, idleTimeoutMs: 45_000 });
    await vi.advanceTimersByTimeAsync(44_999);
    let settled = false;
    void idle.then(() => (settled = true));
    await vi.advanceTimersByTimeAsync(0);
    expect(settled).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(await idle).toEqual({ kind: "idle-timeout" });

    const ctrl = new AbortController();
    const aborted = connectSse("/events", { onFrame: () => undefined, signal: ctrl.signal });
    await vi.advanceTimersByTimeAsync(10);
    ctrl.abort();
    expect(await aborted).toEqual({ kind: "aborted" });
    expect(vi.getTimerCount()).toBe(0);
  });
});
