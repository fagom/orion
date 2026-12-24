import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  server: {
    port: 5180,
    proxy: { "/api": { target: process.env.ORION_API ?? "http://127.0.0.1:8100", ws: true } },
  },
  test: {
    environment: "jsdom",
    css: false,
  },
});
