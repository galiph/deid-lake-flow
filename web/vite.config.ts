import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// dev: `bun run dev` on 5173 with the API proxied to the FastAPI server; prod: `bun run build` -> dist/, served by FastAPI.
// The code is written against React's API and types (@types/react); it runs on Preact (preact/compat): a bundle a third
// of the size, and dist/ is kept in git, so a machine runs the app without Node.
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { react: "preact/compat", "react-dom/client": "preact/compat/client", "react-dom": "preact/compat",
    "react/jsx-runtime": "preact/jsx-runtime" } },
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8765" } },
  build: { outDir: "dist", emptyOutDir: true },
});
