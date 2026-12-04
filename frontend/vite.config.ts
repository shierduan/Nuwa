import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

// 构建产物直接输出到 FastAPI 静态目录；dev 模式代理 API 到后端 9119
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": path.resolve(__dirname, "src") },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:9119", changeOrigin: true },
    },
  },
  build: {
    outDir: path.resolve(__dirname, "../nuwa_server/static/dist"),
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
  },
});
