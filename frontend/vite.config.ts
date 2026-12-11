import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Served by the API under /ui in production; in development, API paths are proxied to uvicorn.
const api = "http://127.0.0.1:8000";
const paths = ["/health", "/models", "/datasets", "/runs", "/outputs", "/hypotheses", "/fhir", "/fhir-resources"];

export default defineConfig({
  base: "/ui/",
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5173, proxy: Object.fromEntries(paths.map((p) => [p, api])) },
});
