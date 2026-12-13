import { expect, test } from "@playwright/test";

test("opening the token URL shows ok", async ({ page }) => {
  await page.goto("/?token=e2e-token");
  await expect(page.getByTestId("health")).toHaveText("ok");
});

test("API without a token is refused", async ({ request }) => {
  const r = await request.get("/api/health");
  expect(r.status()).toBe(401);
});
