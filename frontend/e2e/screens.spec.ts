import { expect, test } from "@playwright/test";
import { apiClient, screenTests, type Screen } from "@amy-workspaice/suite/testing";

const call = apiClient(process.env.AMY_URL ?? "http://127.0.0.1:8510");

const SCREENS: Screen[] = [
  { name: "workbooks", path: "/" },
  { name: "trash", path: "/trash" },
  { name: "settings", path: "/settings" },
];

screenTests(test, expect, SCREENS);

test("a workbook opens cleanly and fits the screen", async ({ page }, info) => {
  const list = (await call("GET", "/api/workbooks")) as { id: string; title: string }[];
  const wb = list.find((w) => w.title.startsWith("Trip budget"));
  if (!wb) throw new Error("the seed's workbook is missing");
  await page.goto("/#amy-key=test-key");
  await page.goto(`/w/${wb.id}`);
  await expect(page.locator(".grid-cell", { hasText: "Tokyo" })).toBeVisible();
  await page.screenshot({ path: `e2e/screens/${info.project.name}/workbook.png`, fullPage: true });
});
