import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// dev: `bun run dev` on 5173 with the API proxied to the FastAPI server; prod: `bun run build` -> dist/, served by FastAPI
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8765" } },
  build: { outDir: "dist", emptyOutDir: true },
});
