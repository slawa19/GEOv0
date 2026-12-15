// Server-Sent Events over a streaming `fetch`, as simulator-ui/v2 `api/sse.ts` does it: unlike `EventSource` it can
// send `Last-Event-ID` itself and is bounded in time. The caller owns reconnection (see session/liveSource.ts).

import { raceAbort } from "./http";

export interface SseFrame {
  id: string | null;
  event: string | null;
  data: string;
}

/**
 * Incremental SSE parser (pure). Feed it decoded text in any chunking; it returns the frames completed by that chunk.
 * - line ends: LF, CRLF and lone CR (a CR at the end of a chunk waits for the next chunk, so a CRLF split in two is one end);
 * - `:` lines are comments (`: keep-alive`) and yield nothing;
 * - several `data:` lines join with `\n`; one space after the colon is dropped, as the SSE spec says;
 * - a frame without any `data:` line is not dispatched; unknown fields are ignored.
 */
export function createSseParser(): { push(chunk: string): SseFrame[] } {
  let pendingCr = false;
  let line = "";
  let id: string | null = null;
  let event: string | null = null;
  let data: string[] = [];

  const takeLine = (out: SseFrame[]) => {
    const current = line;
    line = "";
    if (current === "") {
      if (data.length > 0) out.push({ id, event, data: data.join("\n") });
      id = null;
      event = null;
      data = [];
      return;
    }
    if (current.startsWith(":")) return;
    const colon = current.indexOf(":");
    const field = colon < 0 ? current : current.slice(0, colon);
    let value = colon < 0 ? "" : current.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "data") data.push(value);
    else if (field === "id") id = value;
    else if (field === "event") event = value;
  };

  return {
    push(chunk: string): SseFrame[] {
      const out: SseFrame[] = [];
      for (let i = 0; i < chunk.length; i++) {
        const ch = chunk[i];
        if (pendingCr) {
          pendingCr = false;
          if (ch === "\n") continue; // the LF of a CRLF whose CR already ended the line
        }
        if (ch === "\r") {
          pendingCr = true;
          takeLine(out);
        } else if (ch === "\n") {
          takeLine(out);
        } else {
          line += ch;
        }
      }
      return out;
    },
  };
}

export type SseEnd =
  /** The server closed the stream. */
  | { kind: "eof" }
  /** No byte within `connectTimeoutMs` of the call, or within `idleTimeoutMs` of the previous byte. */
  | { kind: "idle-timeout" }
  /** The server refused the stream (404 no run, 410 cursor gone, ...). */
  | { kind: "http-error"; status: number }
  /** The caller's signal fired. */
  | { kind: "aborted" }
  /** The request or the read failed below HTTP (no server, connection reset). Not in the original four: a stream
   *  that cannot be opened has to end somehow, and the caller treats it like EOF (status check, then back-off). */
  | { kind: "network-error"; message: string };

export interface SseConnectOptions {
  lastEventId?: string | null;
  signal?: AbortSignal;
  onFrame(frame: SseFrame): void;
  /** From the call to the first byte. simulator-ui: the REST bound, 30 s. */
  connectTimeoutMs?: number;
  /** Between two reads. The server writes `: keep-alive` every 15 s; three missed ones mean the stream is dead. */
  idleTimeoutMs?: number;
}

export const SSE_CONNECT_TIMEOUT_MS = 30_000;
export const SSE_IDLE_TIMEOUT_MS = 45_000;

const STOPPED = Symbol("stopped");

/**
 * One SSE connection, read until it ends; never rejects (a throwing `onFrame` is logged and the read goes on).
 * Every timer and listener is released and the reader cancelled on every exit.
 */
export async function connectSse(url: string, opts: SseConnectOptions): Promise<SseEnd> {
  const callerSignal = opts.signal;
  if (callerSignal?.aborted) return { kind: "aborted" };

  const ctrl = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let timedOut = false;
  const arm = (ms: number) => {
    if (timer !== undefined) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = undefined;
      timedOut = true;
      ctrl.abort();
    }, ms);
  };
  const onCallerAbort = () => ctrl.abort();
  callerSignal?.addEventListener("abort", onCallerAbort, { once: true });

  const ended = (e?: unknown): SseEnd => {
    if (callerSignal?.aborted) return { kind: "aborted" };
    if (timedOut) return { kind: "idle-timeout" };
    return { kind: "network-error", message: e instanceof Error ? e.message : String(e ?? "stream aborted") };
  };

  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (opts.lastEventId) headers["Last-Event-ID"] = opts.lastEventId;

  let reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  try {
    arm(opts.connectTimeoutMs ?? SSE_CONNECT_TIMEOUT_MS);
    let res: Response | typeof STOPPED;
    try {
      res = await raceAbort(
        fetch(url, { headers, credentials: "include", cache: "no-store", signal: ctrl.signal }),
        ctrl.signal,
        STOPPED,
      );
    } catch (e) {
      return ended(e);
    }
    if (res === STOPPED) return ended();

    if (!res.ok) {
      res.body?.cancel().catch(() => undefined);
      return { kind: "http-error", status: res.status };
    }
    if (!res.body) return { kind: "eof" };

    reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    const parser = createSseParser();
    const idleMs = opts.idleTimeoutMs ?? SSE_IDLE_TIMEOUT_MS;

    while (true) {
      let step: ReadableStreamReadResult<Uint8Array> | typeof STOPPED;
      try {
        step = await raceAbort(reader.read(), ctrl.signal, STOPPED);
      } catch (e) {
        return ended(e);
      }
      if (step === STOPPED) return ended();
      if (step.done) {
        // A frame is dispatched only by its blank line, so a frame cut by EOF is dropped, as EventSource does.
        decoder.decode();
        return { kind: "eof" };
      }
      // Any byte proves the stream alive - a keep-alive comment too, which yields no frame.
      arm(idleMs);
      for (const frame of parser.push(decoder.decode(step.value, { stream: true }))) {
        if (ctrl.signal.aborted) break;
        try {
          opts.onFrame(frame);
        } catch (err) {
          console.error("[sse] onFrame failed", err);
        }
      }
    }
  } finally {
    if (timer !== undefined) clearTimeout(timer);
    callerSignal?.removeEventListener("abort", onCallerAbort);
    if (reader) reader.cancel().catch(() => undefined);
  }
}
