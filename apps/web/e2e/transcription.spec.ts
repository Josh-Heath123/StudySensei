import path from "node:path";

import { expect, test } from "./base";

import { uniqueCode } from "./env";
import { startWorker, stopWorker } from "./worker";

test.afterEach(stopWorker);

/**
 * Transcribing a past paper's scanned page, against the real stack except the AI: upload,
 * extraction, Paper details, the thumbnails and the viewer are real; page.route answers the
 * transcription calls (start, progress) and adds the page's transcription, so no page is sent
 * anywhere and nothing fake lives in the app.
 */

const READ = "Question 2\na) Name two quality attributes a layer can cost. (4)";

test("set year and sitting, transcribe the scanned page, and read it in the viewer", async ({
  page,
  request,
}, testInfo) => {
  const module = await (
    await request.post("/api/modules", {
      data: { code: uniqueCode("TRN101", testInfo), name: "Transcription e2e" },
    })
  ).json();
  await page.goto(`/modules/${module.id}?tab=materials`);

  // A synthetic 2-page paper (never course material): page 2 is an image only.
  await page
    .getByLabel("Files to upload")
    .setInputFiles(path.resolve(import.meta.dirname, "../../api/tests/fixtures/paper.pdf"));
  const staged = page.getByRole("listitem", { name: "paper.pdf" });
  await staged.getByLabel("Kind").selectOption("past_paper");
  await staged.getByLabel("Year").fill("2016");
  await staged.getByLabel("Sitting").selectOption("test_1");
  await page.getByRole("button", { name: "Upload 1 file" }).click();

  const row = page.getByRole("listitem", { name: "paper" });
  startWorker();
  test.setTimeout(180_000);
  await expect(row).toContainText("2 pages", { timeout: 150_000 });

  // The AI's part, stubbed: starting queues nothing, and the progress and result are fixed.
  let started = false;
  let polls = 0;
  await page.route("**/api/materials/*/transcription", async (route) => {
    if (route.request().method() === "POST") {
      started = true;
      await route.fulfill({
        json: { pages_needed: [2], pages_done: [], blocked: null, status: "queued", error: null },
      });
      return;
    }
    if (!started) return route.fallback();
    polls += 1;
    const done = polls > 1;
    await route.fulfill({
      json: {
        pages_needed: done ? [] : [2],
        pages_done: done ? [2] : [],
        blocked: done ? "nothing_to_do" : null,
        status: done ? "idle" : "running",
        error: null,
      },
    });
  });
  await page.route("**/api/materials/*/pages/2", async (route) => {
    const real = await route.fetch();
    const body = await real.json();
    await route.fulfill({
      response: real,
      json: { ...body, transcription: started ? READ : null },
    });
  });

  await row.getByRole("button", { name: "Actions for paper" }).click();
  await page.getByRole("menuitem", { name: "Paper details" }).click();
  const dialog = page.getByRole("dialog", { name: "Paper details" });
  // The real rule: page 2 has no text layer, and year and sitting are set.
  await expect(
    dialog.getByText("1 page has no readable text. Transcribe it with AI to use this paper."),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Transcribe 1 page…" }).click();

  const confirm = page.getByRole("dialog", { name: "Transcribe 1 page?" });
  await expect(confirm.getByRole("img", { name: "Page 2" })).toBeVisible();
  await expect(confirm).toContainText("sent as images to Google Gemini");
  await confirm.getByRole("button", { name: "Transcribe 1 page" }).click();
  await expect(confirm).toBeHidden();
  expect(started).toBe(true);

  await expect(dialog.getByText("1 page transcribed by AI.")).toBeVisible({ timeout: 15_000 });
  await dialog.getByRole("button", { name: "Cancel" }).click();

  await row.getByRole("button", { name: "View paper" }).click();
  const viewer = page.getByRole("dialog", { name: "paper" });
  await viewer.getByRole("button", { name: /Page 2/ }).click();
  const read = viewer.getByRole("region", { name: "Transcribed by AI" });
  await expect(read).toContainText("Name two quality attributes a layer can cost. (4)");
});
