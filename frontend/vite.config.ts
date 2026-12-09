import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

const BACKEND = `http://127.0.0.1:${process.env.PAPERPATH_PORT ?? "7878"}`;

/** Dev only: the backend (PAPERPATH_DEV=1) writes its launch token to an owner-only file; inject it like the backend does. */
function devToken(): Plugin {
  return {
    name: "paperpath-dev-token",
    apply: "serve",
    transformIndexHtml(html) {
      const home = process.env.PAPERPATH_HOME ?? join(homedir(), ".paperpath");
      let token = "";
      try {
        token = readFileSync(join(home, "dev-token"), "utf8").trim();
      } catch {
        console.warn("[paperpath] no dev-token yet: start the backend with PAPERPATH_DEV=1 first");
      }
      return html.replace("<head>", `<head><meta name="paperpath-token" content="${token}">`);
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), devToken()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: { "/api": { target: BACKEND, changeOrigin: false } },
  },
  build: { outDir: "dist", emptyOutDir: true },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
