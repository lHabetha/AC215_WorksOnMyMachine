// Browser end-to-end test of the Earthgrep web app (MS2 integration, docs/ms2/integration.md).
//   npm install playwright   (in a scratch folder outside the repo; then copy or point node at this file)
//   node scripts/e2e_browser.mjs BASE_URL OUT_DIR MODE QUERY...
//   MODE=seq: one browser session, queries one after another, screenshots of every stage
//   MODE=par: one browser context per query, all at once, screenshots of the results only
//   CHROMIUM=/path/to/chrome   use this browser instead of Playwright's own download
// Signs in with EG_EMAIL (or ~/.config/earthgrep/app-email) and the password in ~/.config/earthgrep/app-password,
// which is never printed.
// Each query waits for job status done|failed (from the API polls the page makes), not for the preliminary results.
import { chromium } from "playwright";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const [base, out, mode, ...queries] = process.argv.slice(2);
const EXE = process.env.CHROMIUM || undefined;
const cfg = (f) => fs.readFileSync(path.join(os.homedir(), ".config/earthgrep", f), "utf8").trim();
const email = process.env.EG_EMAIL || cfg("app-email");
const password = cfg("app-password");
fs.mkdirSync(out, { recursive: true });
const t0 = Date.now();
const log = (...a) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1)}s]`, ...a);

async function shot(page, name) {
  const f = path.join(out, `${name}.png`);
  await page.screenshot({ path: f });
  log("screenshot", f, Math.round(fs.statSync(f).size / 1024), "KB");
}

async function signIn(page, shots) {
  await page.goto(base + "/", { waitUntil: "networkidle" });
  const pw = page.locator('input[type="password"]');
  await pw.waitFor({ timeout: 20000 });
  if (shots) await shot(page, "02-password");
  await page.locator('input[type="email"]').fill(email);
  await pw.fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL(/\/app/, { timeout: 20000 });
  await page.getByPlaceholder("Search the planet").waitFor({ timeout: 20000 });
  log("signed in");
}

async function runQuery(page, q, tag, shots) {
  // Every poll returns only the events after ?after=N: collect them by seq; the job ends at status done|failed.
  const state = { job_id: null, status: null, events: new Map() };
  page.on("response", async (r) => {
    const u = r.url();
    if (/\/api\/v1\/jobs(\/[^/?]+)?$/.test(new URL(u).pathname) && r.request().method() !== "OPTIONS") {
      try {
        const j = await r.json();
        if (!j || !j.job_id) return;
        if (state.job_id && j.job_id !== state.job_id) return;
        state.job_id = j.job_id;
        state.status = j.status;
        for (const e of j.events || []) state.events.set(e.seq, e);
      } catch {}
    }
  });
  const box = page.getByPlaceholder("Search the planet");
  await box.fill(q);
  const start = Date.now();
  await box.press("Enter");
  log(tag, "submitted:", q);
  if (shots) {
    await page.locator(".progress").waitFor({ timeout: 30000 }).catch(() => {});
    await page.waitForTimeout(8000);
    await shot(page, `03-running-${tag}`);
  }
  let firstResults = null;
  while (!["done", "failed"].includes(state.status)) {
    if (Date.now() - start > 11 * 60 * 1000) break;
    if (firstResults === null && [...state.events.values()].some((e) => e.type === "results"))
      firstResults = Math.round((Date.now() - start) / 1000);
    await page.waitForTimeout(1000);
  }
  const secs = (Date.now() - start) / 1000;
  await page.locator("h1.summary-title, .problem").first().waitFor({ timeout: 30000 }).catch(() => {});
  const problem = await page.locator(".problem").count();
  const title = problem ? await page.locator(".problem-title").first().innerText() : await page.locator("h1.summary-title").innerText();
  const places = await page.locator('section[aria-label="Places found"] .item').count();
  const rejected = await page.locator('section[aria-label="Places found"] .item.is-rejected').count();
  await page.waitForTimeout(3000); // let the map draw the markers
  const last = state;
  const ev = [...state.events.values()].sort((a, b) => a.seq - b.seq);
  const kinds = {};
  for (const e of ev) kinds[e.type] = (kinds[e.type] || 0) + 1;
  const checks = ev.filter((e) => e.type === "check").map((e) => e.data.status);
  const cnt = (s) => checks.filter((c) => c === s).length;
  const row = {
    tag,
    query: q,
    job_id: last.job_id,
    status: last.status,
    browser_s: Math.round(secs),
    first_results_s: firstResults,
    progress_steps_shown: await page.locator("ol.steps li").count(),
    title,
    places,
    rejected_in_list: rejected,
    events: kinds,
    checks: checks.length,
    confirmed: cnt("confirmed"),
    rejected: cnt("rejected"),
    uncertain: cnt("uncertain"),
  };
  log(tag, "done", JSON.stringify(row));
  if (shots || mode === "par") await shot(page, `04-results-${tag}`);
  if (shots && places > 0) {
    await page.locator('section[aria-label="Places found"] .item').first().click();
    await page.waitForTimeout(4000);
    const imgs = await page.locator("img").evaluateAll((els) =>
      els.filter((e) => e.src.includes("/chips/") && e.complete && e.naturalWidth > 0).length,
    );
    row.chip_images_loaded = imgs;
    log(tag, "site details: chip images loaded =", imgs);
    await shot(page, `05-site-${tag}`);
  }
  return row;
}

const browser = await chromium.launch({ executablePath: EXE, headless: true });
const rows = [];
try {
  if (mode === "seq") {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await ctx.newPage();
    await signIn(page, true);
    for (const [i, q] of queries.entries()) {
      if (i > 0) {
        await page.goto(base + "/app", { waitUntil: "networkidle" });
        await page.getByPlaceholder("Search the planet").waitFor();
      }
      rows.push(await runQuery(page, q, `q${i + 1}`, true));
    }
  } else {
    const runs = queries.map(async (q, i) => {
      const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await ctx.newPage();
      await signIn(page, false);
      return runQuery(page, q, `p${i + 1}`, false);
    });
    for (const r of await Promise.allSettled(runs)) rows.push(r.status === "fulfilled" ? r.value : { error: String(r.reason) });
  }
} finally {
  await browser.close();
}
fs.writeFileSync(path.join(out, `rows-${mode}.json`), JSON.stringify(rows, null, 2));
log("wrote", path.join(out, `rows-${mode}.json`));
