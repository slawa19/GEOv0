// Builds `geo-village` in standalone interactive demo mode (`VITE_STANDALONE_DEMO=1`, relative `./` asset base)
// and deploys it over SSH using settings from local `.env` (never logging `.env` contents).
// Also installs a tiny `.htaccess` + `api/demo/recordings/index.php` helper on LiteSpeed/Apache hosts so any new
// `<scenario>.json` uploaded later into `data/recordings/` appears in the scenario selector automatically.

import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(fileURLToPath(new URL("..", import.meta.url)));
const envPath = join(ROOT, ".env");
if (!existsSync(envPath)) {
  console.error("Missing .env file in geo-village/");
  process.exit(1);
}

const envVars = {};
for (const raw of readFileSync(envPath, "utf8").split(/\r?\n/)) {
  const line = raw.trim();
  if (!line || line.startsWith("#")) continue;
  const eq = line.indexOf("=");
  if (eq < 0) continue;
  envVars[line.slice(0, eq).trim()] = line.slice(eq + 1).trim();
}

// Parse SSH command line from `.env` (`ssh=ssh -i "%USERPROFILE%\.ssh\id_ed25519" -p 22 user@example.com`)
const sshSpec = (envVars.ssh || "").replace(/%USERPROFILE%/gi, homedir());
const portMatch = /-p\s+(\d+)/.exec(sshSpec);
const keyMatch = /-i\s+"?([^"\s]+)"?/.exec(sshSpec);
const targetMatch = /([^\s"]+@[A-Za-z0-9._-]+)\s*$/.exec(sshSpec);
const webRoot = envVars.web_root;
const domain = envVars.domain || "";

if (!targetMatch || !webRoot) {
  console.error(".env must define `ssh=... user@host` and `web_root=...`");
  process.exit(1);
}

const sshTarget = targetMatch[1];
const sshArgsBase = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"];
if (portMatch) sshArgsBase.push("-p", portMatch[1]);
if (keyMatch) sshArgsBase.push("-i", keyMatch[1]);

console.log("1/3 Building standalone demo bundle (VITE_STANDALONE_DEMO=1)...");
execFileSync(process.execPath, [join(ROOT, "node_modules/typescript/bin/tsc"), "--noEmit"], { cwd: ROOT, stdio: "inherit" });
execFileSync(process.execPath, [join(ROOT, "node_modules/vite/bin/vite.js"), "build", "--base=./"], {
  cwd: ROOT,
  stdio: "inherit",
  env: { ...process.env, VITE_STANDALONE_DEMO: "1" },
});

// Add LiteSpeed/Apache `.htaccess` and auto-discovery `api/demo/recordings/index.php` into `dist/`
const distDir = join(ROOT, "dist");
writeFileSync(
  join(distDir, ".htaccess"),
  [
    "DirectoryIndex index.html index.php",
    "<IfModule mod_Mime.c>",
    "  AddType application/json .json",
    "  AddType font/ttf .ttf",
    "</IfModule>",
    "<IfModule mod_expires.c>",
    "  ExpiresActive On",
    '  ExpiresByType text/html "access plus 0 seconds"',
    '  ExpiresByType application/json "access plus 60 seconds"',
    "</IfModule>",
    "",
  ].join("\n"),
  "utf8",
);

const phpApiDir = join(distDir, "api", "demo", "recordings");
mkdirSync(phpApiDir, { recursive: true });
writeFileSync(
  join(phpApiDir, "index.php"),
  `<?php
header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-cache');
$dir = dirname(__DIR__, 3) . '/data/recordings';
$items = [];
if (is_dir($dir)) {
  foreach (scandir($dir) as $f) {
    if (substr($f, -5) !== '.json' || $f === 'index.json') continue;
    $id = substr($f, 0, -5);
    $raw = @file_get_contents($dir . '/' . $f);
    $json = $raw ? @json_decode($raw, true) : null;
    $name = isset($json['scenario']['name']) ? $json['scenario']['name'] : $id;
    $items[] = ['scenario_id' => $id, 'name' => $name];
  }
}
echo json_encode(['mode' => 'replay', 'items' => $items], JSON_UNESCAPED_UNICODE);
`,
  "utf8",
);

// Also copy `server.mjs` + `package.json` into a subfolder or alongside if Node.js hosting is used later
console.log(`2/3 Uploading dist/ to ${webRoot} via SSH tar stream...`);
const tarLocal = join(ROOT, "dist-deploy.tar.gz");
rmSync(tarLocal, { force: true });
try {
  execFileSync("tar", ["-czf", tarLocal, "-C", distDir, "."], { stdio: "inherit" });
  const tarBytes = readFileSync(tarLocal);
  const remoteCmd = `mkdir -p ${webRoot} && rm -f ${webRoot}/default.php && rm -rf ${webRoot}/assets && tar -xzf - -C ${webRoot}`;
  const res = spawnSync("ssh", [...sshArgsBase, sshTarget, remoteCmd], {
    input: tarBytes,
    stdio: ["pipe", "inherit", "inherit"],
  });
  if (res.status !== 0) {
    throw new Error(`SSH upload exited with status ${res.status}`);
  }
} finally {
  rmSync(tarLocal, { force: true });
}

console.log(`3/3 Deployed successfully${domain ? `: https://${domain}/` : "!"}`);
