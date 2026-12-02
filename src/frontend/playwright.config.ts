// Browser end-to-end tests (MS4): the real web app on the laptop stack, `make up-v2` (API with the scripted v2 agent,
// fake search and fake photo checks). scripts/e2e_web.sh (`make e2e-web`) starts the stack, runs these tests and stops it.
// The files end in .e2e.ts so that Vitest (`npm test`) does not pick them up.
import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  testMatch: "*.e2e.ts",
  timeout: 120_000,
  retries: 0,
  workers: 1, // one stack, one first-admin account: the tests share it
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: {
    baseURL: process.env.EARTHGREP_APP_URL ?? "http://localhost:3000",
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
});
