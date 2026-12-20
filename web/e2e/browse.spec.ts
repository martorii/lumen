import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test } from "@playwright/test";

test("add a root, open a subfolder, see its files and a preview", async ({ page }) => {
  const root = mkdtempSync(join(tmpdir(), "lumen-fixture-"));
  mkdirSync(join(root, "invoices"));
  writeFileSync(join(root, "readme.txt"), "top level");
  writeFileSync(join(root, "invoices", "rent.txt"), "rent for March");

  await page.goto("/?token=e2e-token");
  await page.getByLabel("Folder path").fill(root);
  await page.getByRole("button", { name: "Add folder" }).click();

  const roots = page.getByRole("list", { name: "Roots" });
  await roots.getByRole("button").first().click();

  const files = page.getByRole("list", { name: "Files" });
  await expect(files.getByRole("button", { name: "invoices/" })).toBeVisible();
  await files.getByRole("button", { name: "invoices/" }).click();
  await expect(files.getByRole("button", { name: "rent.txt" })).toBeVisible();
  await expect(files.getByRole("button", { name: "readme.txt" })).toHaveCount(0);

  await files.getByRole("button", { name: "rent.txt" }).click();
  await expect(page.getByTestId("preview")).toHaveText("rent for March");
});

test("a path outside the added roots shows an error", async ({ page }) => {
  await page.goto("/?token=e2e-token");
  await page.getByLabel("Folder path").fill("/definitely/not/a/folder");
  await page.getByRole("button", { name: "Add folder" }).click();
  await expect(page.getByRole("alert")).toContainText("not a folder");
});

test("opening a root runs a rescan and reports how it ended", async ({ page }) => {
  const root = mkdtempSync(join(tmpdir(), "lumen-index-"));
  writeFileSync(join(root, "note.txt"), "words to index");

  await page.goto("/?token=e2e-token");
  await page.getByLabel("Folder path").fill(root);
  await page.getByRole("button", { name: "Add folder" }).click();
  const name = root.split("/").pop() as string; // earlier tests left their roots in this server
  await page.getByRole("list", { name: "Roots" }).getByRole("button", { name, exact: true }).click();

  // With LM Studio running the index completes; without it the failure is explained.
  // Either way browsing keeps working.
  await expect(
    page.getByText(/Index up to date|Indexing failed/).first(),
  ).toBeVisible({ timeout: 30_000 });
  await expect(
    page.getByRole("list", { name: "Files" }).getByRole("button", { name: "note.txt" }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: `Rescan ${name}` })).toBeEnabled();
});
