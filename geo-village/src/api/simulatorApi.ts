// Typed calls of the GEO simulator API the village uses (GEOv0 `api/openapi.yaml`, mirrored from
// simulator-ui/v2 `api/simulatorApi.ts`). Every call takes an optional AbortSignal so a source can cancel in-flight work.

import type { GraphSnapshot, RunStatus, ScenarioDetail } from "../core/types";
import { DEFAULT_API_BASE, httpJson, joinUrl } from "./http";

/** `POST /simulator/session/ensure`: the anonymous visitor behind the `geo_sim_sid` cookie. */
export interface SessionInfo {
  actor_kind: string;
  owner_id: string;
  [extra: string]: unknown;
}

const enc = encodeURIComponent;

export class SimulatorApi {
  readonly apiBase: string;

  constructor(apiBase: string = DEFAULT_API_BASE) {
    this.apiBase = apiBase;
  }

  ensureSession(signal?: AbortSignal): Promise<SessionInfo> {
    return httpJson<SessionInfo>(this.apiBase, "/simulator/session/ensure", { method: "POST", signal });
  }

  /** The scenarios this visitor may run (`items` of the list answer). */
  async listScenarios(signal?: AbortSignal): Promise<ScenarioDetail[]> {
    const res = await httpJson<{ items?: ScenarioDetail[] }>(this.apiBase, "/simulator/scenarios", { signal });
    return Array.isArray(res?.items) ? res.items : [];
  }

  getScenario(scenarioId: string, signal?: AbortSignal): Promise<ScenarioDetail> {
    return httpJson<ScenarioDetail>(this.apiBase, `/simulator/scenarios/${enc(scenarioId)}`, { signal });
  }

  /** The run this owner has active, or null. */
  async getActiveRun(signal?: AbortSignal): Promise<string | null> {
    const res = await httpJson<{ run_id?: string | null }>(this.apiBase, "/simulator/runs/active", { signal });
    const id = typeof res?.run_id === "string" ? res.run_id.trim() : "";
    return id || null;
  }

  /**
   * Starts a run and returns its id. `intensity_percent` is sent only when given: without it the server takes the
   * scenario's own `playback.intensity_percent` (0 for the story scenario, whose steps are scripted).
   */
  async startRun(scenarioId: string, intensityPercent?: number, signal?: AbortSignal): Promise<string> {
    const body: { scenario_id: string; intensity_percent?: number } = { scenario_id: scenarioId };
    if (intensityPercent !== undefined) body.intensity_percent = intensityPercent;
    const res = await httpJson<{ run_id: string }>(this.apiBase, "/simulator/runs", { method: "POST", body, signal });
    return res.run_id;
  }

  getRun(runId: string, signal?: AbortSignal): Promise<RunStatus> {
    return httpJson<RunStatus>(this.apiBase, `/simulator/runs/${enc(runId)}`, { signal });
  }

  getSnapshot(runId: string, equivalent: string, signal?: AbortSignal): Promise<GraphSnapshot> {
    return httpJson<GraphSnapshot>(
      this.apiBase,
      `/simulator/runs/${enc(runId)}/graph/snapshot?equivalent=${enc(equivalent)}`,
      { signal },
    );
  }

  pause(runId: string, signal?: AbortSignal): Promise<RunStatus> {
    return httpJson<RunStatus>(this.apiBase, `/simulator/runs/${enc(runId)}/pause`, { method: "POST", signal });
  }

  resume(runId: string, signal?: AbortSignal): Promise<RunStatus> {
    return httpJson<RunStatus>(this.apiBase, `/simulator/runs/${enc(runId)}/resume`, { method: "POST", signal });
  }

  stop(runId: string, signal?: AbortSignal): Promise<RunStatus> {
    return httpJson<RunStatus>(this.apiBase, `/simulator/runs/${enc(runId)}/stop`, { method: "POST", signal });
  }

  /** Manual payment action (`POST /simulator/runs/{id}/actions/payment-real`). */
  actionPayment(
    runId: string,
    body: { from_pid: string; to_pid: string; equivalent: string; amount: string },
    signal?: AbortSignal,
  ): Promise<unknown> {
    return httpJson(this.apiBase, `/simulator/runs/${enc(runId)}/actions/payment-real`, { method: "POST", body, signal });
  }

  /** Create a new trust line (`POST /simulator/runs/{id}/actions/trustline-create`). */
  actionTrustlineCreate(
    runId: string,
    body: { from_pid: string; to_pid: string; equivalent: string; limit: string },
    signal?: AbortSignal,
  ): Promise<unknown> {
    return httpJson(this.apiBase, `/simulator/runs/${enc(runId)}/actions/trustline-create`, { method: "POST", body, signal });
  }

  /** Update an existing trust line limit (`POST /simulator/runs/{id}/actions/trustline-update`). */
  actionTrustlineUpdate(
    runId: string,
    body: { from_pid: string; to_pid: string; equivalent: string; new_limit: string },
    signal?: AbortSignal,
  ): Promise<unknown> {
    return httpJson(this.apiBase, `/simulator/runs/${enc(runId)}/actions/trustline-update`, { method: "POST", body, signal });
  }

  /** Trigger mutual debt clearing (`POST /simulator/runs/{id}/actions/clearing-real`). */
  actionClearing(runId: string, equivalent: string, signal?: AbortSignal): Promise<unknown> {
    return httpJson(this.apiBase, `/simulator/runs/${enc(runId)}/actions/clearing-real`, {
      method: "POST",
      body: { equivalent },
      signal,
    });
  }

  /** The run's SSE stream (read with `connectSse`). */
  eventsUrl(runId: string, equivalent: string): string {
    return joinUrl(this.apiBase, `/simulator/runs/${enc(runId)}/events?equivalent=${enc(equivalent)}`);
  }
}
