// JSON over fetch for the GEO simulator API, as simulator-ui/v2 `api/http.ts` does it (reduced to what the village uses).
// Same origin through the Vite proxy (`/api/v1`), cookie session (`geo_sim_sid`), hence `credentials: "include"`.
// The browser adds the `Origin` header to POSTs itself; the backend needs it for cookie-authenticated POSTs (CSRF).

export const DEFAULT_API_BASE = "/api/v1";
/** Bound of one request, headers and body (simulator-ui `DEFAULT_REQUEST_TIMEOUT_MS`). */
export const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;

/** `ApiError.code` when no HTTP answer completed in time (status 0). */
export const API_TIMEOUT_CODE = "TIMEOUT";
/** `ApiError.code` when the request failed below HTTP: no server, connection reset, CORS (status 0). */
export const API_NETWORK_CODE = "NETWORK";
/** `ApiError.code` of a 2xx answer whose body is not JSON (a proxy page). */
export const API_INVALID_JSON_CODE = "INVALID_JSON";

/**
 * A failed call. `status` is the HTTP status, or 0 when no answer came (timeout, network).
 * `code`/`message`/`details` come from the backend envelope `{"error":{"code","message","details"}}` when there is one.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  /** The parsed JSON body of the answer, or its text when it is not JSON; undefined without an answer. */
  readonly body: unknown;
  readonly details?: Record<string, unknown>;
  /** `details.conflict_kind` of a 409, e.g. `global_active_limit` or `owner_active_exists`. */
  readonly conflictKind?: string;

  constructor(message: string, opts: { status: number; code?: string; body?: unknown; details?: Record<string, unknown> }) {
    super(message);
    this.name = "ApiError";
    this.status = opts.status;
    this.code = opts.code;
    this.body = opts.body;
    this.details = opts.details;
    const kind = opts.details?.conflict_kind;
    this.conflictKind = typeof kind === "string" ? kind : undefined;
  }
}

export function isApiError(e: unknown, status?: number): e is ApiError {
  return e instanceof ApiError && (status === undefined || e.status === status);
}

export function isAbortError(e: unknown): boolean {
  return typeof e === "object" && e !== null && (e as { name?: unknown }).name === "AbortError";
}

export function abortError(): Error {
  const e = new Error("Aborted");
  e.name = "AbortError";
  return e;
}

export function joinUrl(base: string, path: string): string {
  return `${base.replace(/\/+$/, "")}${path.startsWith("/") ? path : `/${path}`}`;
}

/**
 * Races `p` against `signal`: resolves to `aborted` as soon as the signal fires, even if `p` ignores it
 * (a transport or a test double that does not honour the signal must not hang the caller).
 * A later rejection of `p` is consumed by the race, so it is never an unhandled one.
 */
export function raceAbort<T, A>(p: Promise<T>, signal: AbortSignal, aborted: A): Promise<T | A> {
  if (signal.aborted) {
    p.catch(() => undefined);
    return Promise.resolve(aborted);
  }
  return new Promise<T | A>((resolve, reject) => {
    const onAbort = () => resolve(aborted);
    signal.addEventListener("abort", onAbort, { once: true });
    p.then(
      (v) => {
        signal.removeEventListener("abort", onAbort);
        resolve(v);
      },
      (e: unknown) => {
        signal.removeEventListener("abort", onAbort);
        reject(e);
      },
    );
  });
}

export interface HttpOptions {
  method?: string;
  /** Sent as JSON (`Content-Type: application/json`) when defined. */
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
}

function parseJson(text: string): unknown {
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function errorFromAnswer(status: number, statusText: string, method: string, path: string, text: string): ApiError {
  const body = parseJson(text);
  // Support both nested `{"error":{"code","message","details"}}` and action endpoints' flat `{"code","message","details"}`.
  const envelope = isRecord(body) ? (isRecord(body.error) ? body.error : typeof body.code === "string" ? body : null) : null;
  const code = typeof envelope?.code === "string" ? envelope.code : undefined;
  const serverMessage = typeof envelope?.message === "string" ? envelope.message : "";
  const details = isRecord(envelope?.details) ? envelope.details : undefined;
  const message = serverMessage || `HTTP ${status}${statusText ? ` ${statusText}` : ""} for ${method} ${path}`;
  return new ApiError(message, { status, code, body, details });
}

/** What a bounded wait resolves to when the request was aborted (caller or timeout; `fail` tells which). */
const ABORTED = Symbol("aborted");

/**
 * One JSON call. Resolves with the parsed body (undefined for 204 / empty body).
 * Rejects with `ApiError` for an HTTP error, a timeout or a network failure, and with an `AbortError` when the
 * caller's `signal` fires. The timer and the listener are released on every exit.
 */
export async function httpJson<T>(apiBase: string, path: string, opts: HttpOptions = {}): Promise<T> {
  const method = (opts.method ?? "GET").toUpperCase();
  const callerSignal = opts.signal;
  if (callerSignal?.aborted) throw abortError();

  const timeoutMs = opts.timeoutMs && opts.timeoutMs > 0 ? opts.timeoutMs : DEFAULT_REQUEST_TIMEOUT_MS;
  const ctrl = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    ctrl.abort();
  }, timeoutMs);
  const onCallerAbort = () => ctrl.abort();
  callerSignal?.addEventListener("abort", onCallerAbort, { once: true });

  const headers: Record<string, string> = { Accept: "application/json" };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";

  const fail = (e: unknown): never => {
    if (callerSignal?.aborted) throw abortError();
    if (timedOut) throw new ApiError(`${method} ${path}: no answer within ${timeoutMs} ms`, { status: 0, code: API_TIMEOUT_CODE });
    if (e instanceof ApiError) throw e;
    const reason = e instanceof Error ? e.message : String(e);
    throw new ApiError(`${method} ${path}: ${reason}`, { status: 0, code: API_NETWORK_CODE });
  };
  const bounded = <V>(p: Promise<V>) => raceAbort(p, ctrl.signal, ABORTED);

  try {
    let res: Response | typeof ABORTED;
    try {
      res = await bounded(
        fetch(joinUrl(apiBase, path), {
          method,
          headers,
          body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
          credentials: "include",
          signal: ctrl.signal,
        }),
      );
    } catch (e) {
      return fail(e);
    }
    if (res === ABORTED) return fail(new Error("aborted"));

    let text: string | typeof ABORTED;
    try {
      text = await bounded(res.text());
    } catch (e) {
      // A body lost after an error status still reports that status; a cancel or a timeout wins over both.
      if (!res.ok && !ctrl.signal.aborted) throw errorFromAnswer(res.status, res.statusText, method, path, "");
      return fail(e);
    }
    if (text === ABORTED) return fail(new Error("aborted"));

    if (!res.ok) throw errorFromAnswer(res.status, res.statusText, method, path, text);
    if (res.status === 204 || !text) return undefined as T;
    try {
      return JSON.parse(text) as T;
    } catch {
      throw new ApiError(`${method} ${path}: HTTP ${res.status} answer is not JSON`, {
        status: res.status,
        code: API_INVALID_JSON_CODE,
        body: text.slice(0, 500),
      });
    }
  } finally {
    clearTimeout(timer);
    callerSignal?.removeEventListener("abort", onCallerAbort);
  }
}
