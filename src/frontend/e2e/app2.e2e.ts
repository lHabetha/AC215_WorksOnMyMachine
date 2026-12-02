// The web app end to end in a real browser: sign in, ask a question, get places on the map and in the list, open
// one place, export the results. The laptop stack answers with the scripted v2 agent (infra/compose/laptop-v2.yml),
// so the same question always gives the same kind of answer; the test checks the shape, not the exact numbers.
import { expect, test, type Page } from "@playwright/test";

const PASSWORD = "e2e-password";
const SETUP_PASSWORD = process.env.EG_SETUP_PASSWORD ?? "dev"; // the laptop stack's shared password

/** Makes a new account and signs in with it. On a fresh stack the app first asks for the first admin account, made
 * with the shared password; after that, anyone can sign up (the laptop stack skips email verification). */
async function signUp(page: Page): Promise<string> {
  const email = `e2e-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`;
  await page.goto("/app2");
  const create = page.getByRole("button", { name: "Create account" });
  const signUpLink = page.getByRole("button", { name: "Create an account" });
  await expect(create.or(signUpLink)).toBeVisible();
  if (await page.locator("input[autocomplete=name]").isVisible()) {
    await page.locator("input[type=password]").first().fill(SETUP_PASSWORD);
    await page.locator("input[autocomplete=name]").fill("E2E");
    await page.locator("input[autocomplete=username]").fill(email);
    await page.locator("input[autocomplete=new-password]").fill(PASSWORD);
  } else {
    await signUpLink.click();
    await page.locator("input[autocomplete=username]").fill(email);
    await page.locator("input[autocomplete=new-password]").nth(0).fill(PASSWORD);
    await page.locator("input[autocomplete=new-password]").nth(1).fill(PASSWORD);
  }
  await create.click();
  await expect(page.getByLabel("Message")).toBeVisible();
  return email;
}

async function ask(page: Page, text: string): Promise<void> {
  await page.getByRole("button", { name: "New chat" }).click();
  await page.getByLabel("Message").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
}

test("a question gives places on the map and in the list", async ({ page }) => {
  await signUp(page);
  // the empty state: example questions to start with
  await expect(page.getByRole("button", { name: "Golf courses in Massachusetts" })).toBeVisible();

  await ask(page, "golf courses in Middlesex County, Massachusetts");
  await expect(page.getByText("golf courses in Middlesex County, Massachusetts").first()).toBeVisible();

  // the answer: a summary card with the check results, and the results pane
  const card = page.getByText(/\d+ likely matches of \d+ places/);
  await expect(card).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/^Results \d+$/)).toBeVisible();
  await expect(page.getByText(/Searched Middlesex County, MA/)).toBeVisible();
  await expect(page.getByRole("button", { name: "CSV" }).first()).toBeVisible();

  // the map drew the places (MapLibre renders into a canvas)
  await expect(page.locator("canvas.maplibregl-canvas")).toBeVisible();

  // open one place from the result list: its photo and verdict
  await page
    .getByText(/^#\d+$/)
    .first()
    .click();
  await expect(page.getByText(/verdict/i).first()).toBeVisible();

  // the chat is in the chat list after a reload
  await page.reload();
  await page.getByRole("button", { name: "Chats" }).click();
  await expect(page.getByText("golf courses in Middlesex County, Massachusetts").first()).toBeVisible();
});

test("a wrong password shows an error and no app", async ({ page }) => {
  const email = await signUp(page);
  await page.context().clearCookies();
  await page.goto("/app2");
  await page.locator("input[autocomplete=username]").fill(email);
  await page.locator("input[autocomplete=current-password]").fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page
      .getByRole("alert")
      .or(page.getByText(/wrong|incorrect|not match/i))
      .first(),
  ).toBeVisible();
  await expect(page.getByLabel("Message")).toHaveCount(0);
});
