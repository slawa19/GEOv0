// Zero-dependency production & demo server for Node.js hosting (`npm run build && npm start`).
//
// Modes:
// 1. Standalone Scripted Demo (default when `GEO_BACKEND_ORIGIN` is unset):
//    - Opens `/` directly in `replay` mode (`window.__VILLAGE_DEFAULT_MODE__ = "replay"`),
//    - Auto-discovers all scenario recordings dropped into `public/data/recordings/*.json` (even without rebuilding!),
//    - Serves `/data/*` with live override from `public/data/` so new scenarios/phrases can be uploaded anytime.
// 2. Full Live Proxy (when `GEO_BACKEND_ORIGIN` is set, e.g. `http://127.0.0.1:18000`):
//    - Proxies `/api/v1/*` (including unbuffered SSE streams and session cookies) to the GEOv0 backend.

import { createReadStream, existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import http from "node:http";
import https from "node:https";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createGzip } from "node:zlib";

const ROOT = resolve(fileURLToPath(new URL(".", import.meta.url)));
const DIST_DIR = join(ROOT, "dist");
const PUBLIC_DIR = join(ROOT, "public");
const PORT = Number(process.env.PORT || 5181);
const HOST = process.env.HOST || "0.0.0.0";
const BACKEND = (process.env.GEO_BACKEND_ORIGIN || "").replace(/\/+$/, "");

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".ttf": "font/ttf",
  ".woff2": "font/woff2",
  ".txt": "text/plain; charset=utf-8",
};
const COMPRESSIBLE = new Set([".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt"]);

function listRecordings() {
  const dirs = [join(PUBLIC_DIR, "data/recordings"), join(DIST_DIR, "data/recordings")];
  const seen = new Map();
  for (const dir of dirs) {
    if (!existsSync(dir)) continue;
    for (const f of readdirSync(dir)) {
      if (!f.endsWith(".json") || f === "index.json") continue;
      const id = f.slice(0, -5);
      if (seen.has(id)) continue;
      try {
        const raw = JSON.parse(readFileSync(join(dir, f), "utf8"));
        const name = raw?.scenario?.name || id;
        seen.set(id, { scenario_id: id, name });
      } catch {
        seen.set(id, { scenario_id: id, name: id });
      }
    }
  }
  return [...seen.values()];
}

function proxyApi(req, res) {
  const target = new URL(req.url, BACKEND);
  const client = target.protocol === "https:" ? https : http;
  const headers = { ...req.headers, host: target.host };
  const upstream = client.request(
    target,
    { method: req.method, headers },
    (upRes) => {
      const outHeaders = { ...upRes.headers };
      if ((outHeaders["content-type"] || "").includes("text/event-stream")) {
        outHeaders["cache-control"] = "no-cache, no-transform";
        outHeaders["x-accel-buffering"] = "no";
      }
      res.writeHead(upRes.statusCode || 502, outHeaders);
      upRes.pipe(res);
    },
  );
  upstream.on("error", (err) => {
    if (!res.headersSent) {
      res.writeHead(502, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ error: { code: "BAD_GATEWAY", message: err.message } }));
    } else {
      res.destroy();
    }
  });
  req.pipe(upstream);
}

function safeFile(baseDir, urlPath) {
  const rel = normalize(decodeURIComponent(urlPath)).replace(/^(\.\.(\/|\\|$))+/, "");
  const full = resolve(baseDir, "." + (rel.startsWith("/") || rel.startsWith("\\") ? rel : "/" + rel));
  if (!full.startsWith(baseDir)) return null;
  if (existsSync(full) && statSync(full).isFile()) return full;
  return null;
}

function sendIndexHtml(req, res) {
  const indexPath = join(DIST_DIR, "index.html");
  if (!existsSync(indexPath)) {
    res.writeHead(503, { "Content-Type": "text/plain; charset=utf-8" });
    res.end("Build missing: run `npm run build` before `npm start`.");
    return;
  }
  let html = readFileSync(indexPath, "utf8");
  if (!BACKEND) {
    html = html.replace("</head>", '  <script>window.__VILLAGE_DEFAULT_MODE__="replay";</script>\n</head>');
  }
  const acceptGzip = /\bgzip\b/.test(req.headers["accept-encoding"] || "");
  res.setHeader("Content-Type", MIME[".html"]);
  res.setHeader("Cache-Control", "no-cache");
  if (acceptGzip) {
    res.setHeader("Content-Encoding", "gzip");
    res.writeHead(200);
    const gz = createGzip();
    gz.pipe(res);
    gz.end(html);
  } else {
    res.writeHead(200);
    res.end(html);
  }
}

export function createVillageServer() {
  return http.createServer((req, res) => {
    const url = new URL(req.url || "/", "http://localhost");
    const pathname = url.pathname;

    if ((pathname === "/api/demo/recordings" || pathname === "/api/demo/recordings/") && req.method === "GET") {
      const body = JSON.stringify({ items: listRecordings(), mode: BACKEND ? "live" : "replay" });
      res.writeHead(200, { "Content-Type": MIME[".json"], "Cache-Control": "no-cache" });
      res.end(body);
      return;
    }

    if (pathname.startsWith("/api/v1/") || pathname === "/api/v1") {
      if (!BACKEND) {
        res.writeHead(503, { "Content-Type": MIME[".json"] });
        res.end(JSON.stringify({ error: { code: "DEMO_ONLY", message: "Server is running in standalone replay demo mode" } }));
        return;
      }
      proxyApi(req, res);
      return;
    }

    if (pathname === "/" || pathname === "/index.html") {
      sendIndexHtml(req, res);
      return;
    }

    // Prefer live-dropped files in `public/data/` so new scenario recordings work without rebuilding `dist/`
    const file =
      (pathname.startsWith("/data/") ? safeFile(PUBLIC_DIR, pathname) : null) ||
      safeFile(DIST_DIR, pathname) ||
      safeFile(PUBLIC_DIR, pathname);

    if (!file) {
      sendIndexHtml(req, res);
      return;
    }

    const ext = extname(file).toLowerCase();
    res.setHeader("Content-Type", MIME[ext] || "application/octet-stream");
    res.setHeader(
      "Cache-Control",
      pathname.startsWith("/assets/") ? "public, max-age=31536000, immutable" : "public, max-age=300",
    );

    const acceptGzip = COMPRESSIBLE.has(ext) && /\bgzip\b/.test(req.headers["accept-encoding"] || "");
    if (acceptGzip) {
      res.setHeader("Content-Encoding", "gzip");
      res.writeHead(200);
      createReadStream(file).pipe(createGzip()).pipe(res);
    } else {
      res.writeHead(200);
      createReadStream(file).pipe(res);
    }
  });
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const srv = createVillageServer();
  srv.listen(PORT, HOST, () => {
    console.log(`geo-village listening on http://${HOST}:${PORT} (${BACKEND ? `live proxy -> ${BACKEND}` : "standalone replay demo"})`);
  });
}
