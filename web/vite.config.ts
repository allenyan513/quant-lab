import { fileURLToPath, URL } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `pnpm dev` serves the pages on :5173 and sends /api to `python -m qf web --dev` on :8000.
// `pnpm build` writes dist/, which `python -m qf web` serves itself.
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: { host: "127.0.0.1", port: 5173, proxy: { "/api": "http://127.0.0.1:8000" } },
  // One local user, no network in between: a single ~190 kB (gzip) bundle is fine.
  build: { chunkSizeWarningLimit: 1000 },
});
