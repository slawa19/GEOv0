// Ensures `process.cwd()` uses the canonical Windows drive-letter casing (`D:\...` vs `d:\...`)
// before launching Vitest, preventing Node ESM + Vite SSR from loading two copies of `@vitest/runner`.

import { spawn } from "node:child_process";
import { realpathSync } from "node:fs";
import { resolve } from "node:path";

const canonicalCwd = realpathSync.native(process.cwd());
process.chdir(canonicalCwd);

const vitestBin = resolve(canonicalCwd, "node_modules/vitest/vitest.mjs");
const args = process.argv.slice(2);
const child = spawn(process.execPath, [vitestBin, "run", ...args], {
  cwd: canonicalCwd,
  stdio: "inherit",
});
child.on("exit", (code) => process.exit(code ?? 1));
