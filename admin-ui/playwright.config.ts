import { defineConfig } from "@playwright/test";

const PORTAL = "http://localhost:4173";
const API = "http://localhost:8011";
// CI installs the packages without a virtual environment.
const python = process.env.CI ? "python" : "uv run --no-sync python";

export default defineConfig({
  testDir: "e2e",
  workers: 1, // the tests share one database
  forbidOnly: Boolean(process.env.CI),
  reporter: "list",
  use: {
    baseURL: PORTAL,
    channel: "chrome", // the installed browser: nothing to download
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: `${python} admin-ui/e2e/server.py`,
      cwd: "..",
      timeout: 120_000,
      url: `${API}/ready`,
      gracefulShutdown: { signal: "SIGINT", timeout: 5000 },
    },
    {
      command: "npm run build && npx vite preview --strictPort",
      url: PORTAL,
      reuseExistingServer: true, // e.g. the image, to try its Caddyfile
      env: { ADMIN_API_URL: API, ADMIN_ORIGIN: PORTAL },
    },
  ],
});
