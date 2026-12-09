import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

const PDFS = join(process.env.PAPERPATH_E2E_HOME!, "pdfs");

async function token(page: Page): Promise<string> {
  return page.locator('meta[name="paperpath-token"]').getAttribute("content").then((t) => t ?? "");
}

test("library: empty state, import a PDF, highlight in the reader, and it survives a reload", async ({ page }) => {
  await page.goto("/library");
  // keep the run offline and fast: no embedding model download
  const t = await token(page);
  const s = await (await page.request.get("/api/settings/reader", { headers: { "x-paperpath-token": t } })).json();
  await page.request.put("/api/settings/reader", { headers: { "x-paperpath-token": t }, data: { ...s, embedding_backend: "off" } });

  await expect(page.getByRole("heading", { name: "Your library is empty" })).toBeVisible();
  await page.locator('input[type="file"][accept]').first().setInputFiles(join(PDFS, "gridpool.pdf"));
  await expect(page.getByText(/Added 1 paper/)).toBeVisible();

  const row = page.getByRole("list", { name: "Papers" }).getByRole("listitem").first();
  await expect(row.getByText(/GridPool: Shared-Feature Region Pooling/)).toBeVisible({ timeout: 60_000 });
  await row.getByRole("link", { name: "Read" }).click({ timeout: 60_000 });

  await expect(page).toHaveURL(/\/read\/\d+$/);
  const span = page.locator(".textLayer span", { hasText: /^Region-based detectors/ }).first();
  await expect(span).toBeVisible({ timeout: 20_000 });
  const box = (await span.boundingBox())!;
  await page.mouse.move(box.x + 1, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height / 2, { steps: 5 });
  await page.mouse.up();

  const menu = page.getByRole("dialog", { name: "Selection" });
  await expect(menu).toBeVisible();
  await expect(menu.getByRole("menuitem", { name: /Explain/ })).toBeDisabled();
  await menu.getByRole("menuitem", { name: /Highlight/ }).click();

  const notes = page.getByRole("list", { name: "Annotations" });
  await expect(notes.getByText(/Region-based/)).toBeVisible();
  await expect(page.locator(".pp-hl")).toHaveCount(1);

  await page.reload();
  await expect(page.locator(".pp-hl")).toHaveCount(1, { timeout: 20_000 });
  await expect(page.getByRole("list", { name: "Annotations" }).getByText(/Region-based/)).toBeVisible();
});

test("ask: Explain streams an answer, Continue in thread keeps it, and the thread survives a reload", async ({ page }) => {
  await page.goto("/library");
  const t = await token(page);
  const h = { "x-paperpath-token": t };
  const prov = await (await page.request.post("/api/providers", { headers: h, data: { kind: "api", provider: "test", model: "tutor", name: "E2E tutor" } })).json();
  try {
    const row = page.getByRole("list", { name: "Papers" }).getByRole("listitem").first();
    await row.getByRole("link", { name: "Read" }).click();
    const span = page.locator(".textLayer span", { hasText: /^GridPool divides every region/ }).first();
    await span.scrollIntoViewIfNeeded({ timeout: 20_000 });
    const box = (await span.boundingBox())!;
    await page.mouse.move(box.x + 1, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height / 2, { steps: 5 });
    await page.mouse.up();

    const menu = page.getByRole("dialog", { name: "Selection" });
    await menu.getByRole("menuitem", { name: /Explain/ }).click();
    const pop = page.getByRole("dialog", { name: "Explanation" });
    await expect(pop.getByText(/Dev answer 1/)).toBeVisible({ timeout: 20_000 });
    await expect(pop.locator(".katex").first()).toBeVisible(); // math renders
    await expect(pop.locator('[data-ref-kind="section"]').first()).toBeVisible(); // a "read this" chip
    await expect(pop.getByText(/Answered by tutor/)).toBeVisible();
    await pop.getByRole("button", { name: "Continue in thread" }).click();

    const conv = page.getByLabel("Conversation");
    await expect(conv.locator('[data-role="assistant"]')).toHaveCount(1);
    await expect(page.locator(".pp-thread")).toHaveCount(1); // the pin in the margin, not a highlight
    await page.getByRole("textbox", { name: "Question" }).fill("And why 7 by 7?");
    await page.keyboard.press("Enter");
    await expect(conv.locator('[data-role="assistant"]')).toHaveCount(2, { timeout: 20_000 });
    await expect(conv.getByText(/Dev answer 2/)).toBeVisible();

    await page.reload();
    await expect(page.locator(".pp-thread")).toHaveCount(1, { timeout: 20_000 });
    await page.locator(".pp-thread").click();
    await expect(page.getByLabel("Conversation").locator('[data-role="user"]')).toHaveCount(2);
    await expect(page.getByLabel("Conversation").locator('[data-role="user"]').nth(1)).toHaveText("And why 7 by 7?");
  } finally {
    await page.request.delete(`/api/providers/${prov.id}`, { headers: h }); // leave no provider for the smoke spec
  }
});
