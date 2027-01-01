import { expect, test, type Page } from "@playwright/test";
import { apiClient, signIn } from "@amy-workspaice/suite/testing";

const fakeAi = process.env.AMY_FAKE_AI_URL ?? "";
const call = apiClient(process.env.AMY_URL ?? "http://127.0.0.1:8510");

type Asked = { path: string; body: { messages?: { content: string }[] } };

async function asked(path: string): Promise<Asked[]> {
  const r = await fetch(`${fakeAi}/fake/requests`);
  return ((await r.json()) as Asked[]).filter((x) => x.path === path);
}

async function openBudget(page: Page, keys: string[] = []) {
  const list = (await call("GET", "/api/workbooks")) as { id: string; title: string }[];
  const wb = list.find((w) => w.title.startsWith("Trip budget"));
  if (!wb) throw new Error("the seed's workbook is missing");
  await signIn(page);
  await page.goto(`/w/${wb.id}`);
  await page.locator(".grid-cell", { hasText: "Paris" }).click();
  for (const k of keys) await page.keyboard.press(k);
  await page.getByTitle("Ask AI, explain a formula, fill a column").click();
  return page.getByRole("complementary", { name: "AI" });
}

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name !== "desktop", "once is enough");
  test.skip(!fakeAi, "needs the fake AI (e2e.yml fake-ai: true)");
});

test("Ask AI answers a question about the sheet", async ({ page }) => {
  const panel = await openBudget(page);
  await panel.locator("textarea").fill("Which stop is the most expensive?");
  await panel.locator("form").getByRole("button", { name: "Ask" }).click();
  await expect(panel.locator(".ai-answer")).toHaveText(/Tokyo is the most expensive/, { timeout: 15_000 });
  const prompts = await asked("/v1/chat/completions");
  expect(prompts.some((p) => (p.body.messages ?? []).some((m) => m.content.includes("Lima")))).toBe(true);
});

test("Fill with AI shows the values first, then writes them", async ({ page }) => {
  const panel = await openBudget(page, ["ArrowRight", "Shift+ArrowDown", "Shift+ArrowDown"]);
  await expect(page.locator(".cell-name")).toHaveText("B2:B4");
  await panel.getByRole("button", { name: "Fill with AI" }).click();
  await panel.locator("textarea").fill("the country of the city");
  await panel.getByRole("button", { name: "Fill B2:B4" }).click();
  await expect(panel.locator(".ai-preview li")).toHaveCount(3, { timeout: 15_000 });
  await expect(page.locator(".grid-cell", { hasText: "Japan" })).toHaveCount(0);
  await panel.getByRole("button", { name: "Write these" }).click();
  await expect(page.locator(".grid-cell", { hasText: "Japan" })).toBeVisible();
  await expect(page.locator(".grid-cell", { hasText: "Peru" })).toBeVisible();
});
