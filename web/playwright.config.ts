import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";

const port = 8799;
const token = "e2e-token";

export default defineConfig({
  testDir: "e2e",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    launchOptions: process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {},
  },
  webServer: {
    command: "npm run build && uv run lumen",
    cwd: ".",
    url: `http://127.0.0.1:${port}/?token=${token}`,
    reuseExistingServer: false,
    env: {
      LUMEN_DATA_DIR: mkdtempSync(join(tmpdir(), "lumen-e2e-data-")),
      LUMEN_PORT: String(port), LUMEN_TOKEN: token, LUMEN_NO_BROWSER: "1",
    },
  },
});
