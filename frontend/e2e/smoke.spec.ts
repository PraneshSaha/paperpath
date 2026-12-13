import { expect, test } from "@playwright/test";

test("shell loads with the mock's navigation and a live event stream", async ({ page }) => {
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Main" });
  for (const item of ["Today", "Paths", "Library", "Review", "Preferences"]) {
    await expect(nav.getByRole("link", { name: item })).toBeVisible();
  }
  await expect(nav.getByRole("link", { name: "New path" })).toBeVisible();
  await expect(page.getByTestId("streak-card")).toBeVisible(); // Today is real from M4 on
  await expect(nav.getByText("live")).toBeVisible({ timeout: 10_000 });
  await expect(nav.getByText("No AI provider yet")).toBeVisible();
});

test("add a fake provider, test it, route a role to it", async ({ page }) => {
  await page.goto("/preferences");
  await expect(page).toHaveURL(/\/preferences\/providers$/);
  await expect(page.getByText("No AI provider yet").first()).toBeVisible();

  await page.getByRole("button", { name: "+ Add provider" }).click();
  const form = page.getByRole("form", { name: "Add provider" });
  await form.getByLabel("Kind", { exact: true }).selectOption("api");
  await form.getByLabel("Provider", { exact: true }).selectOption("test");
  await form.getByLabel("Name", { exact: true }).fill("Fake");
  await form.getByLabel("Model", { exact: true }).fill("fake-1");
  await form.getByRole("button", { name: "Add provider" }).click();

  const card = page.getByTestId("provider-Fake");
  await expect(card).toBeVisible();
  await expect(card.getByText("default")).toBeVisible(); // first provider becomes the default
  await card.getByRole("button", { name: "Test" }).click();
  await expect(card.getByText(/✓ connected/)).toBeVisible({ timeout: 20_000 });

  // the nav badge now shows the default provider
  await expect(page.getByRole("navigation", { name: "Main" }).getByText("Fake · fake-1")).toBeVisible();

  await page.getByRole("link", { name: "Agent roles" }).click();
  const quiz = page.getByLabel("Quiz generation");
  await quiz.selectOption({ label: "Fake · fake-1" });
  await expect(page.getByText("Routing saved")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Quiz generation")).toHaveValue(await quiz.inputValue());
});

test("data sources and agents tabs render from the API", async ({ page }) => {
  await page.goto("/preferences/data-sources");
  await expect(page.getByText("not set · keyless")).toBeVisible();
  await page.getByRole("textbox", { name: "Email" }).fill("reader@example.org");
  await page.getByRole("button", { name: "Save email" }).click();
  await expect(page.getByRole("heading", { name: "OpenAlex contact email" }).locator("..").getByText("set", { exact: true })).toBeVisible();
  // persisted on the server, and shown again after a reload
  const tok = (await page.locator('meta[name="paperpath-token"]').getAttribute("content")) ?? "";
  const ds = await (await page.request.get("/api/settings/data-sources", { headers: { "x-paperpath-token": tok } })).json();
  expect(ds.openalex_email).toBe("reader@example.org");
  await page.reload();
  await expect(page.getByRole("textbox", { name: "Email" })).toHaveValue("reader@example.org");

  await page.goto("/preferences/agents");
  await page.getByRole("button", { name: /probe_tools/ }).click();
  await expect(page.getByText("Rendered prompt (fixture: default)")).toBeVisible();
  await expect(page.locator("pre").first()).toContainText("GridPool");
});

test("spike B viewer renders and warns when no S2 key is set (no network calls)", async ({ page }) => {
  // any request to Semantic Scholar from the page fails the test; so does starting a job on load
  const s2: string[] = [];
  await page.route(/semanticscholar\.org/, (r) => {
    s2.push(r.request().url());
    return r.abort();
  });
  const posts: string[] = [];
  page.on("request", (r) => {
    if (r.method() !== "GET" && new URL(r.url()).pathname.startsWith("/api/")) posts.push(r.url());
  });
  await page.goto("/paths/spike");
  await expect(page.getByRole("heading", { name: /Spike B/ })).toBeVisible();
  const tok = (await page.locator('meta[name="paperpath-token"]').getAttribute("content")) ?? "";
  const ds = await (await page.request.get("/api/settings/data-sources", { headers: { "x-paperpath-token": tok } })).json();
  expect(ds.s2_key_masked).toBeNull();
  // the warning the user must see when no key is set
  await expect(page.getByText(/No Semantic Scholar key is set/)).toBeVisible();
  expect(s2).toEqual([]);
  expect(posts).toEqual([]);
});
