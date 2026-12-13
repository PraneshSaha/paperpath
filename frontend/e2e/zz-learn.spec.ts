// Named zz-… so it runs after z-paths, whose finalised path it uses: quiz → unlock → review → Today (M4).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

const PDFS = join(process.env.PAPERPATH_E2E_HOME!, "pdfs");

async function token(page: Page): Promise<string> {
  return page.locator('meta[name="paperpath-token"]').getAttribute("content").then((t) => t ?? "");
}

test("learn: quiz on the open paper unlocks the next one; misses become review cards; Today adds it up", async ({ page }) => {
  await page.goto("/");
  const h = { "x-paperpath-token": await token(page) };
  const paths = await (await page.request.get("/api/paths", { headers: h })).json();
  const pathId: string = (Array.isArray(paths) ? paths : paths.items).find((p: { status: string }) => p.status === "active").id;
  const path = await (await page.request.get(`/api/paths/${pathId}`, { headers: h })).json();
  const spine = path.nodes.filter((n: { spine: boolean }) => n.spine).sort((a: { order: number }, b: { order: number }) => a.order - b.order);
  const first = spine[0];
  expect(first.status).not.toBe("locked");
  const locked = spine.find((n: { status: string }) => n.status === "locked");
  // a locked spine paper opens once every spine paper before it has a completed quiz
  const othersOpen = spine.filter((n: { order: number; status: string; id: string }) => n.order < locked.order && n.id !== first.id).length;

  // attach a PDF to the open paper (the synthetic world has none), then read it
  const up = await page.request.post(`/api/library/papers/${first.paper_id}/upload`, {
    headers: h,
    multipart: { files: { name: "gridpool.pdf", mimeType: "application/pdf", buffer: readFileSync(join(PDFS, "gridpool.pdf")) } },
  });
  expect(up.status()).toBe(201);
  await expect
    .poll(async () => (await (await page.request.get(`/api/library/papers/${first.paper_id}`, { headers: h })).json()).file?.parse_status, { timeout: 30_000 })
    .toBe("parsed");
  await page.goto(`/read/${first.paper_id}?node=${first.id}`);
  await expect(page.getByRole("navigation", { name: "Paper steps" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("reader-quiz")).toBeVisible();

  // writing the quiz on demand from the quiz page
  await page.getByTestId("reader-quiz").click();
  await expect(page).toHaveURL(new RegExp(`/papers/${first.id}/quiz`));
  const write = page.getByRole("button", { name: "Write the quiz now" });
  const qs = page.getByTestId("question");
  await expect(write.or(qs.first())).toBeVisible();
  if (await write.isVisible()) await write.click();
  await expect(qs).toHaveCount(6, { timeout: 30_000 });

  // pick the first option everywhere, leave one short answer blank, write "no idea" in another
  for (const q of await qs.filter({ has: page.locator("label.opt") }).all()) await q.locator("label.opt").first().click();
  await page.getByLabel("Answer to question 4").fill("GridPool shares one feature map across regions and pools each region into a fixed grid.");
  await page.getByLabel("Answer to question 5").fill("no idea");
  await page.getByRole("button", { name: "Submit answers" }).click();
  const result = page.getByTestId("quiz-result");
  await expect(result).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("feedback")).toHaveCount(6);
  const quiz = await (await page.request.get(`/api/quiz/node/${first.id}`, { headers: h })).json();
  expect(quiz.status).toBe("submitted");
  expect(quiz.score).not.toBeNull();
  // the result names the next spine paper the server reports, whichever way its lock went
  expect(quiz.next).not.toBeNull();
  await expect(result).toContainText(quiz.next.title);
  // a "Next" link to that paper appears exactly when the server says it is open
  const nextLink = result.locator(`a[href*="/read/${quiz.next.paper_id}"]`);
  await expect(nextLink).toHaveCount(quiz.next.status === "locked" ? 0 : 1);

  const after = await (await page.request.get(`/api/paths/${pathId}`, { headers: h })).json();
  expect(["done", "needs_review"]).toContain(after.nodes.find((n: { id: string }) => n.id === first.id).status);
  const st = after.nodes.find((n: { id: string }) => n.id === locked.id).status;
  if (othersOpen === 0) expect(st).not.toBe("locked");
  else expect(st).toBe("locked"); // the other stage-1 papers' quizzes are still to do
  expect(quiz.cards_added).toBeGreaterThan(0); // the blank and "no idea" answers at least

  // review: the badge and the queue both show the server's due count, which the quiz's cards make up
  const dueCount = async () => (await (await page.request.get("/api/review/count", { headers: h })).json()).due as number;
  const due0 = await dueCount();
  expect(due0).toBe(quiz.cards_added);
  await expect(page.getByTestId("nav-review-count")).toHaveText(String(due0));
  await page.getByRole("link", { name: /Review/ }).click();
  await expect(page.getByTestId("due-count")).toContainText(new RegExp(`^${due0}\\b`));
  await page.getByRole("button", { name: "Check answer" }).click();
  await expect(page.getByTestId("card-back")).toBeVisible();
  await expect(page.locator(".rate button.sugg")).toHaveAttribute("data-rating", "again");
  await page.locator('.rate button[data-rating="good"]').click();
  // rating takes exactly one card off the server's queue, and the page follows
  await expect.poll(dueCount).toBe(due0 - 1);
  if (due0 > 1) await expect(page.getByTestId("due-count")).toContainText(new RegExp(`^${due0 - 1}\\b`));
  if (due0 > 1) await expect(page.getByTestId("nav-review-count")).toHaveText(String(due0 - 1));
  else await expect(page.getByTestId("nav-review-count")).toHaveCount(0); // the badge hides at zero

  // Today: quiz points, reviews, the path card and the goal explanation, all as the server has them
  await page.getByRole("link", { name: "Today" }).click();
  const today = await (await page.request.get("/api/today", { headers: h })).json();
  const pts = (kind: string) => today.legend.find((l: { kind: string }) => l.kind === kind).points;
  expect(pts("quiz")).toBeGreaterThanOrEqual(5);
  expect(pts("review")).toBe(0.5);
  await expect(page.locator('[data-testid="legend"] [data-kind="quiz"] b')).toHaveText(String(pts("quiz")));
  await expect(page.locator('[data-testid="legend"] [data-kind="review"] b')).toHaveText(String(pts("review")));
  await expect(page.getByTestId("path-card")).toContainText(path.title);
  await page.getByTestId("why-goal").locator("summary").click();
  await expect(page.getByTestId("why-goal").locator("summary")).toContainText(String(today.goal));
  await expect(page.getByTestId("why-goal")).toContainText(today.why_text);
});
