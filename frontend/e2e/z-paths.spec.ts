// Named z-… so it runs last: the specs share one data folder, and this one adds a default provider and a path.
import { expect, test, type Page } from "@playwright/test";

async function token(page: Page): Promise<string> {
  return page.locator('meta[name="paperpath-token"]').getAttribute("content").then((t) => t ?? "");
}

test("paths: build from a topic on the synthetic world → draft → remove a paper → finalise", async ({ page }) => {
  await page.goto("/paths/new");
  const t = await token(page);
  const providers = await (await page.request.get("/api/providers", { headers: { "x-paperpath-token": t } })).json();
  if (!providers.some((p: { name: string }) => p.name === "Fake planner")) {
    await page.request.post("/api/providers", {
      headers: { "x-paperpath-token": t },
      data: { kind: "api", provider: "test", model: "planner", name: "Fake planner" },
    });
  }
  await page.reload();

  await page.getByLabel("Topic or question").fill("R-CNN object detection");
  await page.getByRole("button", { name: "Build path" }).click();
  const log = page.getByRole("region", { name: "Build log" });
  await expect(log.locator('[data-step="done"][data-status="ok"]')).toBeVisible({ timeout: 45_000 });
  await expect(log.locator('[data-status="ok"]')).toHaveCount(11);
  await expect(log).toContainText("TopicSpec{core:");
  await expect(log).toContainText("searched 1×: OpenAlex: region-based object detection");
  await expect(log).toContainText("searched the web: 4 papers recommended");
  await expect(log).toContainText("3 of 4 papers from the web matched in OpenAlex");

  await page.getByRole("button", { name: "Review draft path" }).click();
  await expect(page).toHaveURL(/\/paths\/path-/);
  await expect(page.getByText(/^Draft\./)).toBeVisible();
  const nodes = page.locator(".graph-box g.gnode");
  const n0 = await nodes.count();
  expect(n0).toBeGreaterThan(5);

  // remove a side-branch paper through its detail card
  const branch = page.locator(".graph-box g.gnode:not(.spine)").first();
  const title = (await branch.locator("title").textContent())!;
  await branch.click();
  await expect(page.getByRole("region", { name: "Paper details" }).locator(".ptitle")).toHaveText(title);
  await page.getByRole("button", { name: "Remove from path" }).click();
  await expect(nodes).toHaveCount(n0 - 1);
  await page.locator("details summary", { hasText: "Why weren't these included?" }).click();
  await expect(page.locator("details li", { hasText: title })).toContainText("You removed it");

  await page.getByRole("button", { name: "Finalise path" }).click();
  await expect(page.getByText(/^Draft\./)).toHaveCount(0);
  await expect(page.locator("h1 + span, h1 ~ *").filter({ hasText: /^active$/ }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Continue reading" })).toBeVisible();

  await page.goto("/paths");
  await expect(page.locator("[data-path]")).toHaveCount(1);
  await expect(page.locator("[data-path] .mini-spine b")).not.toHaveCount(0);
});
