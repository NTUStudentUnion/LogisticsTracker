import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import type { ServerResponse } from "node:http";
import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vitest/config";
// With the extension: Vite's native config loader (the planned default) cannot resolve it without.
import { isOAuthProbe, oauthDocumentPath } from "./src/lib/oauthProbes.ts";

// The SPA and the API share one origin (the browser only ever talks to the SPA's host), so the dev
// server proxies the API paths. `changeOrigin` stays off so Django sees the browser's own Host and
// Origin, which its CSRF check compares.
const api = process.env.API_PROXY_TARGET ?? "http://localhost:8000";

// The Profile page offers the dev server's address for the MCP endpoint (`/api/mcp` is proxied above).
// An assistant that is refused there reads the two OAuth discovery documents (Django serves them, so they
// are proxied too) and may probe other places for OAuth; Vite's single-page-app fallback would answer each
// probe with index.html and a 200. So answer them as Django does (`apps/core/spa.py`): a bare 404, for every method.
// Registered before Vite's own middleware, so it comes first.
function oauthPaths(): Plugin {
  const notFound = (res: ServerResponse) => {
    res.statusCode = 404;
    res.setHeader("Content-Length", "0");
    res.end();
  };
  return {
    name: "oauth-paths",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const url = req.url ?? "";
        const document = oauthDocumentPath(url);
        if (document !== null) {
          // Django's router is case-sensitive: only the exact spelling reaches it. Hand the proxy the
          // decoded path (Django decodes too), and keep the query.
          if (document !== document.toLowerCase()) return notFound(res);
          const query = url.includes("?") ? url.slice(url.indexOf("?")) : "";
          req.url = document + query;
          return next();
        }
        if (!isOAuthProbe(url)) return next();
        notFound(res);
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), oauthPaths()],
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
      // The OAuth discovery documents (RFC 9728 and RFC 8414), which an assistant reads after a 401.
      "/.well-known/oauth-protected-resource": { target: api },
      "/.well-known/oauth-authorization-server": { target: api },
    },
  },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
