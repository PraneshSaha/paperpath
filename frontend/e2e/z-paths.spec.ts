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
  const created = page.waitForResponse((r) => r.request().method() === "POST" && new URL(r.url()).pathname === "/api/paths");
  await page.getByRole("button", { name: "Build path" }).click();
  const { id: pathId } = (await (await created).json()) as { id: string };
  const log = page.getByRole("region", { name: "Build log" });
  await expect(log.locator('[data-step="done"][data-status="ok"]')).toBeVisible({ timeout: 45_000 });
  const getPath = async () => (await page.request.get(`/api/paths/${pathId}`, { headers: { "x-paperpath-token": t } })).json();
  await expect.poll(async () => (await getPath()).status).toBe("draft");

  // every step ran and succeeded, shown in build order, and the log mirrors what the server stored
  const built = (await getPath()) as {
    status: string;
    topic: { core_query?: string };
    steps: { step: string; idx: number; status: string; detail: string }[];
    nodes: { title: string }[];
  };
  expect(built.status).toBe("draft");
  const order = ["intent", "web", "seeds", "expand", "score", "select", "concepts", "order", "pedagogy", "impl", "done"];
  expect([...built.steps].sort((a, b) => a.idx - b.idx).map((s) => s.step)).toEqual(order);
  expect(built.steps.every((s) => s.status === "ok")).toBe(true);
  expect(await log.locator("[data-step]").evaluateAll((els) => els.map((e) => [e.getAttribute("data-step"), e.getAttribute("data-status")]))).toEqual(
    order.map((s) => [s, "ok"]),
  );
  for (const s of built.steps.filter((x) => x.detail)) {
    await expect(log.locator(`[data-step="${s.step}"] .det`)).toHaveText(s.detail);
  }
  // the topic was understood (intent), the fake web search recommended 4 papers, 3 of which resolved
  expect(built.topic.core_query).toBeTruthy();
  const detail = (step: string) => built.steps.find((s) => s.step === step)!.detail;
  expect(detail("web").split("\n").filter((l) => l.startsWith("· "))).toHaveLength(4);
  expect(detail("seeds")).toMatch(/\b3 of 4\b/);

  await page.getByRole("button", { name: "Review draft path" }).click();
  await expect(page).toHaveURL(new RegExp(`/paths/${pathId}(\\?|$)`));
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

  // the removal is persisted, not just hidden
  const afterRemove = (await getPath()) as {
    nodes: { title: string }[];
    why_not: { title: string }[];
  };
  expect(afterRemove.nodes.map((x) => x.title)).not.toContain(title);
  expect(afterRemove.nodes).toHaveLength(built.nodes.length - 1);
  expect(afterRemove.why_not.map((x) => x.title)).toContain(title);

  await page.getByRole("button", { name: "Finalise path" }).click();
  await expect(page.getByText(/^Draft\./)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Continue reading" })).toBeVisible();
  await expect
    .poll(async () => (await getPath()).status).toBe("active");

  await page.goto("/paths");
  await expect(page.locator("[data-path]")).toHaveCount(1);
  await expect(page.locator("[data-path] .mini-spine b")).not.toHaveCount(0);
});
