// Named zzz-… so it runs after zz-learn, whose path and attached PDF it uses: Implement level 1 (M5).
import { expect, test, type Page } from "@playwright/test";

// the dev model's level-1 reference solution (backend/paperpath/llm/dev_fakes.py, _L1_SOL)
const SOLUTION: string = "\"\"\"Level 1: the two small pieces a region-based detector is built from.\"\"\"\nimport numpy as np\n\n\ndef iou(a, b):\n    \"\"\"Intersection over union of two boxes given as (x0, y0, x1, y1).\"\"\"\n    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))\n    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))\n    inter = ix * iy\n    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter\n    return float(inter / union) if union > 0 else 0.0\n\n\ndef smooth_l1(x, beta=1.0):\n    \"\"\"Elementwise smooth L1: 0.5 * x**2 / beta where |x| < beta, else |x| - 0.5 * beta.\"\"\"\n    x = np.asarray(x, dtype=float)\n    ax = np.abs(x)\n    return np.where(ax < beta, 0.5 * x**2 / beta, ax - 0.5 * beta)\n";

async function token(page: Page): Promise<string> {
  return page.locator('meta[name="paperpath-token"]').getAttribute("content").then((t) => t ?? "");
}

test("implement: write level 1 → confirm and install its env → edit in Monaco → tests pass → points", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/");
  const h = { "x-paperpath-token": await token(page) };
  const paths = await (await page.request.get("/api/paths", { headers: h })).json();
  const pathId: string = (Array.isArray(paths) ? paths : paths.items).find((p: { status: string }) => p.status === "active").id;
  const path = await (await page.request.get(`/api/paths/${pathId}`, { headers: h })).json();
  const first = path.nodes.filter((n: { spine: boolean }) => n.spine).sort((a: { order: number }, b: { order: number }) => a.order - b.order)[0];
  expect((await page.request.patch(`/api/paths/${pathId}/nodes/${first.id}`, { headers: h, data: { implementability: "full" } })).ok()).toBeTruthy();

  await page.goto(`/paths/${pathId}/papers/${first.id}/implement`);
  await expect(page.getByTestId("step-impl")).toHaveClass(/\bon\b/);
  await page.getByTestId("open-level-btn").click();
  await expect(page.getByTestId("env-confirm")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("pkg")).toHaveText(["numpy==2.5.5", "pytest==9.2.0"]);
  await page.getByTestId("env-install").click();
  await expect(page.getByTestId("code-editor")).toBeVisible({ timeout: 180_000 });

  // the skeleton fails
  await page.getByTestId("run-tests").click();
  await expect(page.getByTestId("run-summary")).toContainText("0 / 6 passing", { timeout: 60_000 });
  // write the answer into the editor (as a paste would), wait for the autosave, run again
  await page.evaluate((s) => (window as unknown as { __ppEditor: { setValue: (v: string) => void } }).__ppEditor.setValue(s), SOLUTION);
  await expect(page.getByTestId("save-state")).toHaveText("Saved");
  await page.getByTestId("run-tests").click();
  await expect(page.getByTestId("run-summary")).toContainText("6 / 6 passing", { timeout: 60_000 });
  await expect(page.getByTestId("lvl-1")).toHaveClass(/done/);
  // passing level 1 is worth 4 points on the server, and Today shows that number
  const today = await (await page.request.get("/api/today", { headers: h })).json();
  expect(today.legend.find((l: { kind: string }) => l.kind === "impl")?.points).toBe(4);
  await page.goto("/");
  await expect(page.locator("[data-testid=legend] [data-kind=impl] b")).toHaveText("4");
});
