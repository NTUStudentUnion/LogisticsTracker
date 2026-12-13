import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vitest/config";
// With the extension: Vite's native config loader (the planned default) cannot resolve it without.
import { isOAuthProbe } from "./src/lib/oauthProbes.ts";

// The SPA and the API share one origin (the browser only ever talks to the SPA's host), so the dev
// server proxies the API paths. `changeOrigin` stays off so Django sees the browser's own Host and
// Origin, which its CSRF check compares.
const api = process.env.API_PROXY_TARGET ?? "http://localhost:8000";

// The Profile page offers the dev server's address for the MCP endpoint (`/api/mcp` is proxied above).
// An assistant that is refused there probes for OAuth, and Vite's single-page-app fallback would answer
// each probe with index.html and a 200. This server does no OAuth, so answer them as Caddy and Django do:
// a bare 404, for every method. Registered before Vite's own middleware, so it comes first.
function noOAuthProbes(): Plugin {
  return {
    name: "no-oauth-probes",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (!isOAuthProbe(req.url ?? "")) return next();
        res.statusCode = 404;
        res.setHeader("Content-Length", "0");
        res.end();
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), noOAuthProbes()],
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
