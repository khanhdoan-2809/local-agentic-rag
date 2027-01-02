import { fileURLToPath } from "node:url";

import { defineConfig } from "@playwright/test";

const path = (relative: string) => fileURLToPath(new URL(relative, import.meta.url));
// CI installs the packages without a virtual environment.
const python = process.env.CI ? "python" : "uv run --no-sync python";

/** The built app against its real API (e2e/server.py) on a throwaway database. */
export function defineBrowserTests(name: "chat" | "admin", port: number, apiPort: number) {
  const app = `http://localhost:${port}`;
  const api = `http://localhost:${apiPort}`;

  return defineConfig({
    testDir: path(`./${name}/e2e`),
    outputDir: path(`./${name}/test-results`),
    workers: 1, // the tests share one database
    forbidOnly: Boolean(process.env.CI),
    reporter: "list",
    use: {
      baseURL: app,
      channel: "chrome", // the installed browser: nothing to download
      trace: "retain-on-failure",
    },
    webServer: [
      {
        command: `${python} web/${name}/e2e/server.py`,
        cwd: path(".."),
        timeout: 120_000,
        url: `${api}/health`,
        gracefulShutdown: { signal: "SIGINT", timeout: 5000 },
      },
      {
        command: `npm run build:${name} && npx vite preview ${name} --port ${port} --strictPort`,
        cwd: path("."),
        url: app,
        reuseExistingServer: true, // e.g. the image, to try its Caddyfile
        env: { API_URL: api, APP_ORIGIN: app },
      },
    ],
  });
}
