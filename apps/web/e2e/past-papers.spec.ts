import path from "node:path";

import { expect, test } from "./base";

import { uniqueCode } from "./env";
import { startWorker, stopWorker } from "./worker";

test.afterEach(stopWorker);

test("upload a past paper with year and sitting, leave out a page, and it's kept", async ({
  page,
  request,
}, testInfo) => {
  const module = await (
    await request.post("/api/modules", {
      data: { code: uniqueCode("PAP101", testInfo), name: "Past papers e2e" },
    })
  ).json();
  await page.goto(`/modules/${module.id}?tab=materials`);

  // The synthetic 3-page lecture PDF stands in for a paper (never course material).
  await page
    .getByLabel("Files to upload")
    .setInputFiles(path.resolve(import.meta.dirname, "../../api/tests/fixtures/lecture.pdf"));
  const staged = page.getByRole("listitem", { name: "lecture.pdf" });
  await staged.getByLabel("Kind").selectOption("past_paper");
  await staged.getByLabel("Year").fill("2017");
  await staged.getByLabel("Sitting").selectOption("test_1");
  await page.getByRole("button", { name: "Upload 1 file" }).click();

  const row = page.getByRole("listitem", { name: "lecture" });
  await expect(row.getByText("Test 1 · 2017")).toBeVisible();

  // Extraction gives the page count the page list needs.
  startWorker();
  test.setTimeout(180_000);
  await expect(row).toContainText("3 pages", { timeout: 150_000 });

  await row.getByRole("button", { name: "Actions for lecture" }).click();
  await page.getByRole("menuitem", { name: "Paper details" }).click();
  const dialog = page.getByRole("dialog", { name: "Paper details" });
  await expect(dialog.getByLabel("Year")).toHaveValue("2017");
  await dialog.getByRole("checkbox", { name: "Leave out page 2" }).check();
  await expect(dialog.getByText("1 page left out")).toBeVisible();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toBeHidden();
  await expect(row.getByText("1 page left out")).toBeVisible();

  await page.reload();
  const reloaded = page.getByRole("listitem", { name: "lecture" });
  await expect(reloaded.getByText("Test 1 · 2017")).toBeVisible();
  await reloaded.getByRole("button", { name: "Actions for lecture" }).click();
  await page.getByRole("menuitem", { name: "Paper details" }).click();
  const again = page.getByRole("dialog", { name: "Paper details" });
  await expect(again.getByRole("checkbox", { name: "Leave out page 2" })).toBeChecked();
  await expect(again.getByRole("checkbox", { name: "Leave out page 1" })).not.toBeChecked();

  const paper = await (await request.get(`/api/materials/${await materialId()}/paper`)).json();
  expect(paper).toMatchObject({ year: 2017, sitting: "test_1", excluded_pages: [2] });

  async function materialId(): Promise<string> {
    const [material] = await (await request.get(`/api/modules/${module.id}/materials`)).json();
    return material.id;
  }
});
