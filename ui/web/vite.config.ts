import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The build goes straight into the Python package, which serves it from `rewind ui`.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    outDir: "../../src/rewind/ui/static",
    emptyOutDir: true,
  },
  server: {
    // For `npm run dev` while `rewind ui --no-open` runs on the default port.
    proxy: { "/api": "http://127.0.0.1:7777" },
  },
  test: {
    environment: "jsdom",
    globals: true,
  },
});
