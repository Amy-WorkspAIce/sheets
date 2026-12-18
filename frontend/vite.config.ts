import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const backend = process.env.AMY_BACKEND_URL ?? "http://localhost:8510";

export default defineConfig({
  plugins: [react()],
    server: {
    proxy: {
      "/api": backend,
      "/health": backend,
      "/mcp": backend,
    },
  },
});
