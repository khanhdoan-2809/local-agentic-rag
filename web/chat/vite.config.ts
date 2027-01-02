import { defineApp } from "../vite.app.ts";

export default defineApp("chat", {
  url: "http://localhost:8000",
  origin: "http://localhost:8501",
});
