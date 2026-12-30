import {expect, test} from "@playwright/test";

const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";

interface FinalizationRecord {
  status: "FINALIZED";
  finalized_at: string;
  finalized_revision: number;
  source_revision: number;
  design_id: string;
  content_version: number;
  content_digest: string;
}

test("Runtime compilation remains available under advanced actions after creative finalization", async ({page}) => {
  const writes: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/") && request.method() !== "GET" && request.method() !== "OPTIONS") {
      writes.push(`${request.method()} ${url.pathname}`);
    }
  });

  await page.route(`**/api/combat-designer/authoring-drafts/${draftId}`, async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    const response = await route.fetch();
    const record = await response.json() as Record<string, unknown>;
    const revision = Number(record.revision);
    const draft = record.draft as Record<string, unknown>;
    const validation = record.validation as Record<string, unknown>;
    const finalization: FinalizationRecord = {
      status: "FINALIZED",
      finalized_at: "2026-11-06T00:00:00Z",
      finalized_revision: revision,
      source_revision: revision,
      design_id: "synthetic-finalized-design",
      content_version: 1,
      content_digest: "synthetic-content-digest",
    };
    record.creative_finalized = true;
    record.runtime_status = "NOT_COMPILED";
    record.runtime_candidate = null;
    record.runtime_gaps = [];
    draft.finalization = finalization;
    validation.status = "PASSED";
    validation.issues = [];
    await route.fulfill({response, body: JSON.stringify(record)});
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}`);
  await expect(page.locator(`[data-draft-id="${draftId}"]`)).toBeVisible({timeout: 30_000});
  await page.locator('[data-product-step="review"]').click();

  const review = page.locator(".combat-authoring-review");
  await expect(review).toBeVisible();
  await expect(review).toContainText("创作已定稿");
  await expect(review).toContainText("尚未编译或验证");
  const runtimeActions = review.locator("details.combat-runtime-advanced-actions");
  await expect(runtimeActions).toHaveCount(1);
  await expect(runtimeActions.locator(":scope > summary")).toContainText("高级操作 · Runtime 候选");
  await expect(runtimeActions.getByRole("button", {name: "编译为 Runtime 候选"})).toBeHidden();

  await runtimeActions.locator(":scope > summary").click();
  await expect(runtimeActions.getByRole("button", {name: "编译为 Runtime 候选"})).toBeVisible();
  await expect(runtimeActions).toContainText("编译、实际验证和 Canon 写回是独立步骤");
  expect(writes).toEqual([]);
});
