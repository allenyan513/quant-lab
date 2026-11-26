import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Local development: `pnpm dev` starts port 5173 and proxies /api to the backend (QUANTLAB_API_PORT, default 8000). Open http://127.0.0.1:5173/console/
// `pnpm build` writes to quantlab/api/internal/static/, which FastAPI serves under /console (single-page app).
export default defineConfig({
  base: "/console/",
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: { "/api": `http://127.0.0.1:${process.env.QUANTLAB_API_PORT ?? 8000}` },
  },
  build: { outDir: "../quantlab/api/internal/static", emptyOutDir: true, chunkSizeWarningLimit: 1200 },
});
