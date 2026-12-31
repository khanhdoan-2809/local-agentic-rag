import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The admin API accepts logins only from ADMIN_ORIGIN, which locally is the
// portal's container. Vite has its own port and speaks in its name.
const proxy = {
  "/api": {
    target: process.env.ADMIN_API_URL ?? "http://localhost:8001",
    headers: { origin: process.env.ADMIN_ORIGIN ?? "http://localhost:8080" },
  },
};

// The browser tests run the built portal under the policy of the real server.
const policy = readFileSync(new URL("./Caddyfile", import.meta.url), "utf-8").match(
  /Content-Security-Policy "(.+)"/,
)![1]!;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: { proxy },
  preview: { proxy, headers: { "Content-Security-Policy": policy } },
  // Inlined files would be data: URLs, which that policy forbids.
  build: { assetsInlineLimit: 0 },
  test: { include: ["src/**/*.test.ts"] },
});
