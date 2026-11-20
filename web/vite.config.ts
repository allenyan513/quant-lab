import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 本地开发：`pnpm dev` 起 5173 端口，/api 代理到后端（QUANTLAB_API_PORT，默认 8000）。打开 http://127.0.0.1:5173/console/
// `pnpm build` 的产物写到 quantlab/api/internal/static/，由 FastAPI 在 /console 下托管（单页应用）。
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
