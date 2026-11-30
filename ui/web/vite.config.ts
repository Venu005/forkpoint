import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The build goes straight into the Python package, which serves it from `forkpoint ui`.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    outDir: "../../src/forkpoint/ui/static",
    emptyOutDir: true,
  },
  server: {
    // For `npm run dev` while `forkpoint ui --no-open` runs on the default port.
    proxy: { "/api": "http://127.0.0.1:7777" },
  },
  test: {
    environment: "jsdom",
    globals: true,
  },
});
