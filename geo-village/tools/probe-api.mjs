// Connection probe: walks the same path the village app will take against the GEO simulator API
// (anonymous session -> scenario -> run -> graph snapshot -> live event stream) and prints what it saw.
//
//   node tools/probe-api.mjs [--base http://localhost:18000/api/v1] [--scenario community-story-10]
//                            [--seconds 75] [--stop] [--upload public/data/community-story-10.json]
//
// --upload puts the scenario on the server when it is missing. Only the administrator may upload
// (app/api/v1/simulator.py upload_scenario), so it needs the admin token in the GEO_ADMIN_TOKEN
// environment variable (the dev compose default is in GEOv0/docker-compose.dev.yml). It is never printed.
//
// It sends an Origin header like a browser page on the village dev server would, because the backend
// refuses cookie-authenticated POSTs without one (app/api/deps.py, _check_csrf_origin).

const args = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 && args[i + 1] && !args[i + 1].startsWith("--") ? args[i + 1] : fallback;
};
const BASE = opt("base", "http://localhost:18000/api/v1").replace(/\/$/, "");
const SCENARIO = opt("scenario", "community-story-10");
const SECONDS = Number(opt("seconds", "75"));
const EQ = opt("equivalent", "UAH");
const ORIGIN = opt("origin", "http://localhost:5181");
const STOP = args.includes("--stop");
// The story scenario pauses after most episodes (`pause_after`) so a narrator can speak; the viewer resumes it.
const AUTORESUME = args.includes("--autoresume");
// --record <file>: save the scenario story, the first snapshot and every SSE frame (with its arrival time) as JSON,
// for offline replay and tests.
const RECORD = opt("record", "");
const frames = [];

let cookie = "";
const log = (...a) => console.log(...a);

async function call(method, path, body) {
  const res = await fetch(`${BASE}${path}`, {
    method,
    headers: {
      Accept: "application/json",
      Origin: ORIGIN,
      ...(cookie ? { Cookie: cookie } : {}),
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const setCookie = res.headers.get("set-cookie");
  if (setCookie) cookie = setCookie.split(";")[0]; // name=value only; never printed
  const text = await res.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    /* not JSON */
  }
  if (!res.ok) {
    const err = new Error(`${method} ${path} -> ${res.status}: ${text.slice(0, 300)}`);
    err.status = res.status;
    err.body = json;
    throw err;
  }
  return json;
}

function brief(ev) {
  const out = { type: ev.type, event_id: ev.event_id };
  for (const k of ["from", "to", "amount", "ttl_ms", "intensity_key", "plan_id", "cleared_cycles", "cleared_amount", "state", "sim_time_ms", "pause_reason"]) {
    if (ev[k] !== undefined && ev[k] !== null) out[k] = ev[k];
  }
  if (ev.error) out.error = ev.error.code;
  for (const k of ["edges", "cycle_edges", "node_patch", "edge_patch", "node_badges"]) {
    if (Array.isArray(ev[k])) out[k] = `${ev[k].length} item(s)`;
  }
  if (ev.payload) out.payload = Object.keys(ev.payload);
  out.keys = Object.keys(ev).join(",");
  return out;
}

async function stream(runId) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), SECONDS * 1000);
  const counts = {};
  const firstOfType = {};
  let lastId = null;
  const started = Date.now();
  try {
    const res = await fetch(`${BASE}/simulator/runs/${runId}/events?equivalent=${encodeURIComponent(EQ)}`, {
      headers: { Accept: "text/event-stream", Origin: ORIGIN, Cookie: cookie },
      signal: ctrl.signal,
    });
    log(`SSE ${res.status} ${res.headers.get("content-type")}`);
    if (!res.ok) throw new Error(`SSE refused: ${res.status} ${await res.text()}`);
    const decoder = new TextDecoder();
    let buf = "";
    for await (const chunk of res.body) {
      buf += decoder.decode(chunk, { stream: true });
      let cut;
      while ((cut = buf.indexOf("\n\n")) >= 0) {
        const frame = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        const data = frame.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim()).join("\n");
        const idLine = frame.split("\n").find((l) => l.startsWith("id:"));
        if (idLine) lastId = idLine.slice(3).trim();
        if (!data) continue;
        const ev = JSON.parse(data);
        frames.push({ t_ms: Date.now() - started, id: idLine ? idLine.slice(3).trim() : null, event: ev });
        counts[ev.type] = (counts[ev.type] ?? 0) + 1;
        const t = ((Date.now() - started) / 1000).toFixed(1).padStart(5);
        const b = brief(ev);
        if (!firstOfType[ev.type]) firstOfType[ev.type] = ev;
        if (ev.type !== "run_status") log(`${t}s ${JSON.stringify(b)}`);
        else if (counts.run_status <= 2 || ev.state !== "running") log(`${t}s run_status ${ev.state} sim=${ev.sim_time_ms} reason=${ev.pause_reason}`);
        if (AUTORESUME && ev.type === "run_status" && ev.state === "paused" && !ev.pause_reason) {
          setTimeout(() => call("POST", `/simulator/runs/${runId}/resume`).catch((e) => log("resume failed:", e.message)), 1500);
        }
      }
    }
  } catch (e) {
    if (e.name !== "AbortError") throw e;
  } finally {
    clearTimeout(timer);
  }
  return { counts, firstOfType, lastId };
}

async function main() {
  log(`API ${BASE}`);
  const health = await call("GET", "/health");
  log("health:", JSON.stringify(health).slice(0, 200));

  const who = await call("POST", "/simulator/session/ensure");
  log("session:", who.actor_kind, cookie ? "(cookie set)" : "(no cookie!)");

  const list = await call("GET", "/simulator/scenarios");
  const items = list.items ?? list.scenarios ?? list;
  const ids = (Array.isArray(items) ? items : []).map((s) => s.scenario_id ?? s.id);
  log(`scenarios (${ids.length}):`, ids.join(", "));
  if (!ids.includes(SCENARIO)) {
    const file = opt("upload", "");
    const token = process.env.GEO_ADMIN_TOKEN ?? "";
    if (!file || !token) throw new Error(`scenario ${SCENARIO} is not on the server (pass --upload <file> with GEO_ADMIN_TOKEN set)`);
    const { readFile } = await import("node:fs/promises");
    const scenario = JSON.parse(await readFile(file, "utf8"));
    const res = await fetch(`${BASE}/simulator/scenarios`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Admin-Token": token },
      body: JSON.stringify({ scenario }),
    });
    const text = await res.text();
    if (!res.ok) throw new Error(`upload refused: ${res.status} ${text.slice(0, 300)}`);
    log("uploaded:", text.slice(0, 200));
  }

  let { run_id: runId } = await call("GET", "/simulator/runs/active");
  if (runId) log("reusing active run", runId);
  else {
    ({ run_id: runId } = await call("POST", "/simulator/runs", { scenario_id: SCENARIO }));
    log("started run", runId);
  }
  const status = await call("GET", `/simulator/runs/${runId}`);
  log("status:", JSON.stringify({ state: status.state, scenario: status.scenario_id, intensity: status.intensity_percent, sim_time_ms: status.sim_time_ms }));

  const snap = await call("GET", `/simulator/runs/${runId}/graph/snapshot?equivalent=${encodeURIComponent(EQ)}`);
  log(`snapshot: ${snap.nodes.length} nodes, ${snap.links.length} links, palette ${Object.keys(snap.palette ?? {}).length}`);
  log("  node sample:", JSON.stringify(snap.nodes[0]));
  log("  link sample:", JSON.stringify(snap.links[0]));

  log(`listening ${SECONDS}s ...`);
  const { counts, firstOfType, lastId } = await stream(runId);
  log("event counts:", JSON.stringify(counts), "last id:", lastId);
  for (const [type, ev] of Object.entries(firstOfType)) {
    log(`first ${type}:`, JSON.stringify(ev).slice(0, 900));
  }

  if (STOP) {
    const stopped = await call("POST", `/simulator/runs/${runId}/stop`);
    log("stopped:", stopped.state);
  }

  if (RECORD) {
    const { writeFile, mkdir } = await import("node:fs/promises");
    const { dirname } = await import("node:path");
    const scenario = await call("GET", `/simulator/scenarios/${SCENARIO}`);
    await mkdir(dirname(RECORD), { recursive: true });
    const recording = { recorded_at: new Date().toISOString(), scenario_id: SCENARIO, equivalent: EQ, run_id: runId, scenario, snapshot: snap, frames };
    await writeFile(RECORD, JSON.stringify(recording, null, 1), "utf8");
    log(`recorded ${frames.length} frames to ${RECORD}`);
  }
}

main().catch((e) => {
  console.error("PROBE FAILED:", e.message);
  process.exitCode = 1;
});
