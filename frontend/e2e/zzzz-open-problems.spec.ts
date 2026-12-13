// Named zzzz-… so it runs last, on the path z-paths finalised: the open-problems stage (M6).
import { execFileSync } from "node:child_process";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

async function token(page: Page): Promise<string> {
  return page.locator('meta[name="paperpath-token"]').getAttribute("content").then((t) => t ?? "");
}

test("open problems: locked → unlocked → debate → I'm done → assessment → reveal → extend", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto("/");
  const h = { "x-paperpath-token": await token(page) };
  const paths = await (await page.request.get("/api/paths", { headers: h })).json();
  const pathId: string = (Array.isArray(paths) ? paths : paths.items).find((p: { status: string }) => p.status === "active").id;

  await page.goto(`/paths/${pathId}`);
  await expect(page.getByTestId("last-stage")).toContainText("to go");
  await page.getByTestId("last-stage-link").click();
  await expect(page).toHaveURL(new RegExp(`/paths/${pathId}/open-problems$`));
  await expect(page.getByText("Opens when the spine is done")).toBeVisible();

  // finish the spine (the quizzes themselves are covered by zz-learn). Raw SQL on purpose: the API has no
  // way to set a node's status (PATCH /paths/:id/nodes/:node takes only stage and implementability); a node
  // is completed only by submitting its quiz, and writing + grading one per spine paper here would
  // re-test zz-learn and make this spec several times slower.
  const db = join(process.env.PAPERPATH_E2E_HOME!, "paperpath.db");
  execFileSync("sqlite3", [db, `UPDATE path_nodes SET status='done' WHERE path_id='${pathId}' AND is_on_spine=1`]);
  await page.reload();
  await expect(page.getByTestId("op-start")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("op-submit")).toBeDisabled();
  await page.getByTestId("op-answer").fill(
    "Small objects are still hard because downsampling throws away detail, and detectors break under domain shift when the camera changes. I'm not sure real-time detection on phones is solved.",
  );
  await page.getByTestId("op-submit").click();
  await expect(page.getByTestId("turn-opponent")).toHaveCount(1, { timeout: 30_000 });
  await expect(page.getByTestId("turn-opponent").first()).toContainText("Feature pyramid");
  await expect(page.getByTestId("op-reveal")).toHaveCount(0);

  await page.getByTestId("op-reply").fill("The finest FPN level still has a stride of 4, so tiny objects cover a pixel or two, because of that.");
  await page.getByTestId("op-send").click();
  await expect(page.getByTestId("turn-opponent")).toHaveCount(2, { timeout: 30_000 });
  await expect(page.getByTestId("turn-me")).toHaveCount(2);

  await page.getByTestId("op-done").click();
  await expect(page.getByTestId("op-assessment")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("rubric-row")).toHaveCount(5);
  await expect(page.getByText("+15 points").first()).toBeVisible();
  await expect(page.getByTestId("op-problem").first()).toBeVisible();
  expect(await page.getByTestId("op-problem").count()).toBeGreaterThanOrEqual(2);

  // a problem becomes a new path, linked back to this one
  await page.getByTestId("op-extend").first().click();
  await expect(page).toHaveURL(/\/paths\/path-[^/?#]+$/, { timeout: 30_000 });
  const newId = new URL(page.url()).pathname.split("/").pop()!;
  expect(newId).not.toBe(pathId);
  await expect(page.getByTestId("lineage")).toBeVisible({ timeout: 30_000 });
  // on the server the new path is an open-problem extension whose parent is the original, and the
  // original lists it as a child
  const child = await (await page.request.get(`/api/paths/${newId}`, { headers: h })).json();
  expect(child.parent?.id).toBe(pathId);
  expect(child.extension_kind).toBe("open_problem");
  const parent = await (await page.request.get(`/api/paths/${pathId}`, { headers: h })).json();
  expect(parent.children.map((c: { id: string }) => c.id)).toContain(newId);
  // the lineage banner links back to the original
  await expect(page.getByTestId("lineage").locator(`a[href$="/paths/${pathId}"]`)).toBeVisible();

  // the assessment's points reached Today
  const today = await (await page.request.get("/api/today", { headers: h })).json();
  expect(today.legend.find((l: { kind: string }) => l.kind === "open_problems")?.points).toBe(15);
  await page.goto("/");
  await expect(page.locator("[data-testid=legend] [data-kind=open_problems] b")).toHaveText("15");
});
