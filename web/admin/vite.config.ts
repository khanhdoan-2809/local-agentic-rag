import { defineApp } from "../vite.app.ts";

export default defineApp("admin", {
  url: "http://localhost:8001",
  origin: "http://localhost:8080",
});
