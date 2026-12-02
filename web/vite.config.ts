import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Local development: `pnpm dev` starts port 5173 and proxies /api to the backend (QUANTLAB_API_PORT, default 8000).
// Open http://127.0.0.1:5173/ (homepage) or /dashboard/. One build, two apps (src/main.tsx): the public site at the root, the dashboard under /dashboard.
// `pnpm build` writes to quantlab/api/internal/static/, which FastAPI serves locally (quantlab/api/internal/__init__.py).
export default defineConfig({
  base: "/",
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: { "/api": `http://127.0.0.1:${process.env.QUANTLAB_API_PORT ?? 8000}` },
    // the docs pages read ../docs/*.md (src/docs/content.ts), outside web/
    fs: { allow: [".", "../docs"] },
  },
  build: { outDir: "../quantlab/api/internal/static", emptyOutDir: true, chunkSizeWarningLimit: 1200 },
});
