import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const path = (relative: string) => fileURLToPath(new URL(relative, import.meta.url));

// The browser tests run the built app under the policy of the real server.
const policy = readFileSync(path("./shared/site.caddy"), "utf-8").match(
  /Content-Security-Policy "(.+)"/,
)![1]!;

/**
 * What both apps' vite.config.ts share. An API accepts page logins only from
 * `origin`, which locally is the app's container. Vite has its own port and
 * speaks in its name.
 */
export function defineApp(name: "chat" | "admin", api: { url: string; origin: string }) {
  const proxy = {
    "/api": {
      target: process.env.API_URL ?? api.url,
      headers: { origin: process.env.APP_ORIGIN ?? api.origin },
    },
  };

  return defineConfig({
    plugins: [react(), tailwindcss()],
    resolve: { alias: { "@shared": path("./shared"), "@": path(`./${name}/src`) } },
    cacheDir: path(`./node_modules/.vite/${name}`),
    server: { proxy, fs: { allow: [path(".")] } },
    preview: { proxy, headers: { "Content-Security-Policy": policy } },
    // Inlined files would be data: URLs, which that policy forbids.
    build: { assetsInlineLimit: 0, chunkSizeWarningLimit: 700 },
    test: { name, include: ["src/**/*.test.ts"] },
  });
}
