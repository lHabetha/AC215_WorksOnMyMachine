// CP2 browser check of /app2 on the laptop stack (`KEEP=1 make e2e-v2` or `make up-v2`), not the mock: signs in as the
// laptop's first admin, sends one message, waits for the final message and prints what the page shows (scope line,
// changed note, process panel tools and chips, results tiers, map) plus console and HTTP errors, with screenshots.
//   npm install playwright   (in a scratch folder outside the repo; run this file from there, as scripts/e2e_browser.mjs)
//   node e2e_app2.mjs [BASE_URL=http://localhost:3000] [OUT_DIR=out] [TEXT]
import { chromium } from "playwright";
const base = process.argv[2] || "http://localhost:3000";
const out = process.argv[3] || "out";
const text = process.argv[4] || "golf courses in Middlesex County, Massachusetts";
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await ctx.newPage();
const errors = [];
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
const bad = [];
page.on("response", (r) => r.status() >= 400 && bad.push(`${r.status()} ${r.url()}`));
const r = await ctx.request.post(base + "/api/v1/session", {
  headers: { "X-Earthgrep-Client": "web/1" },
  data: { email: "dev@earthgrep.local", password: process.env.EG_PASSWORD || "dev-laptop-only" },
});
console.log("login", r.status());
await page.goto(base + "/app2");
await page.waitForSelector("textarea", { timeout: 20000 });
await page.fill("textarea", text);
await page.keyboard.press("Enter");
await page.waitForSelector(".final-foot, .final", { timeout: 60000 });
await page.waitForTimeout(3000);
await page.screenshot({ path: `${out}/cp2-desk.png` });
const q = async (sel) => page.$$eval(sel, (els) => els.map((e) => e.textContent.trim().slice(0, 160)));
const report = {
  scope_line: await q(".scope-line"),
  changed: await q(".final-changed"),
  final: await q(".final"),
  process_line: await q(".process-line"),
  tools: await q(".tool-name"),
  chips: (await page.$$(".chips img")).length,
  chip_imgs_loaded: await page.$$eval(".chips img", (els) => els.filter((e) => e.complete && e.naturalWidth > 0).length),
  tiers: await q(".results-body .tier"),
  map_canvas: (await page.$$(".map-canvas canvas, .maplibregl-canvas")).length,
  map_failed: await q(".map-failed"),
};
const pl = await page.$(".process-line");
if (pl) { await pl.click(); await page.waitForTimeout(800); }
report.tools_open = await q(".tool-name");
report.chips_open = (await page.$$(".chips img")).length;
report.chip_imgs_loaded_open = await page.$$eval(".chips img", (els) => els.filter((e) => e.complete && e.naturalWidth > 0).length);
await page.screenshot({ path: `${out}/cp2-desk-process.png` });
await page.setViewportSize({ width: 390, height: 844 });
await page.waitForTimeout(800);
await page.screenshot({ path: `${out}/cp2-phone.png` });
report.console_errors = errors.slice(0, 10);
report.http_errors = bad.slice(0, 15);
console.log(JSON.stringify(report, null, 1));
await browser.close();
