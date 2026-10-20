// Vite config. Mocks (MSW) are on in `npm run dev` and off in `npm run dev:real` and every build, unless
// VITE_USE_MOCKS says otherwise; with them off the mock code is not even in the bundle. `dev:real` proxies /api to
// EARTHGREP_DEV_BACKEND (read here, in Node, never shipped to the browser: docs/ms2/frontend-contract.md 6.2).
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const require = createRequire(import.meta.url);

// MSW's service worker, served by the dev server only: it is never copied into dist/.
function mockWorker(): Plugin {
  return {
    name: "msw-worker",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use("/mockServiceWorker.js", (_req, res) => {
        res.setHeader("Content-Type", "text/javascript");
        res.end(readFileSync(require.resolve("msw/mockServiceWorker.js")));
      });
    },
  };
}

export default defineConfig(({ command, mode }) => {
  const mocks = process.env.VITE_USE_MOCKS ?? (command === "serve" && mode !== "real" ? "true" : "false");
  const backend = process.env.EARTHGREP_DEV_BACKEND;
  return {
    plugins: [react(), tailwindcss(), mockWorker()],
    define: { "import.meta.env.VITE_USE_MOCKS": JSON.stringify(mocks) },
    server: {
      port: 5173,
      proxy: backend
        ? { "/api": { target: backend, changeOrigin: true, secure: true, cookieDomainRewrite: "localhost" } }
        : undefined,
    },
    // MapLibre alone is ~1 MB minified; it loads with the app screen only (src/App.tsx), never on "/" or "/try".
    build: { sourcemap: true, chunkSizeWarningLimit: 1300 },
  };
});
