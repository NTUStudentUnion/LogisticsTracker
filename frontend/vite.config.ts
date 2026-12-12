import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// The SPA and the API share one origin (the browser only ever talks to the SPA's host), so the dev
// server proxies the API paths. `changeOrigin` stays off so Django sees the browser's own Host and
// Origin, which its CSRF check compares.
const api = process.env.API_PROXY_TARGET ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    port: 5173,
    strictPort: true,
    // Inside Docker the source is a bind mount from the host, which does not deliver file-change
    // events on Windows and macOS, so the dev compose stack turns polling on.
    watch: process.env.VITE_USE_POLLING === "true" ? { usePolling: true, interval: 300 } : undefined,
    proxy: {
      "/api": { target: api },
      "/static": { target: api },
      "/django-admin": { target: api },
    },
  },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
