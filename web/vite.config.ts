import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const backend = `http://127.0.0.1:${process.env.LUMEN_PORT ?? "8765"}`;

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": backend } },
  test: { environment: "jsdom", globals: true, setupFiles: ["src/setup.ts"], include: ["src/**/*.test.{ts,tsx}"] },
});
