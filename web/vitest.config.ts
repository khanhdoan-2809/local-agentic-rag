import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    projects: [
      "chat",
      "admin",
      { test: { name: "shared", include: ["shared/**/*.test.ts"] } },
    ],
  },
});
