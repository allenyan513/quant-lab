import { fileURLToPath, URL } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `python -m qf web --dev` starts this (`pnpm dev`) next to the api: pages on :5173, /api sent to the
// api's port (QF_API_PORT, set by qf; 8000 when run by hand). `pnpm build` writes dist/, which
// `python -m qf web` serves itself - and rebuilds first when web/src/ is newer (qf/api/frontend.py).
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: { host: "127.0.0.1", port: 5173, proxy: { "/api": `http://127.0.0.1:${process.env.QF_API_PORT ?? 8000}` } },
  // One local user, no network in between: a single ~190 kB (gzip) bundle is fine.
  build: { chunkSizeWarningLimit: 1000 },
});
