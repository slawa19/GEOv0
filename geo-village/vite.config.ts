import { defineConfig } from "vitest/config";

// Same principle as GEOv0 simulator-ui/v2: the dev server proxies /api/v1 (SSE included) to the backend,
// so the page and the API share one origin (cookie session, no CORS).
export default defineConfig({
  server: {
    host: "127.0.0.1",
    port: 5181,
    strictPort: true,
    proxy: {
      "/api/v1": {
        target: process.env.GEO_BACKEND_ORIGIN ?? "http://127.0.0.1:18000",
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
