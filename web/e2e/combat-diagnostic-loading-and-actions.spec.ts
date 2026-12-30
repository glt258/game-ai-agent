import {mkdirSync, writeFileSync} from "node:fs";
import {resolve} from "node:path";
import {expect, test} from "@playwright/test";

const api = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";
const evidenceDir = process.env.COMBAT_DESIGNER_EVIDENCE_DIR
  ?? "D:/workreport/game-ai-agent--9d9b69fa/COMBAT_DESIGNER_DIAGNOSTIC_LOADING_AND_ACTION_FIX/evidence";

test("r26 C5 deep link shows a validation loading state and a direct group action", async ({page, request}) => {
  test.setTimeout(120_000);
  await page.setViewportSize({width: 1280, height: 900});
  mkdirSync(evidenceDir, {recursive: true});

  const draftUrl = `${api}/api/combat-designer/authoring-drafts/${draftId}`;
  const originalResponse = await request.get(draftUrl);
  expect(originalResponse.status()).toBe(200);
  const original = await originalResponse.json();
  expect(original.revision).toBe(26);

  // Invalidate only the isolated clone's C5 source so the existing Draft
  // validator produces the same source-mismatch issue Hermes measured.
  const changedDraft = structuredClone(original.draft);
  changedDraft.numeric.constellations[4].effect += " 隔离加载验收：C5 来源文本已变化。";
  const changedResponse = await request.put(draftUrl, {
    data: {expected_revision: original.revision, draft: changedDraft},
  });
  expect(changedResponse.status()).toBe(200);
  const changed = await changedResponse.json();
  expect(changed.revision).toBe(27);
  writeFileSync(resolve(evidenceDir, "c5-draft-validation-issues.json"), JSON.stringify({
    revision: changed.revision,
    issues: changed.validation.issues.map((issue: Record<string, unknown>) => ({
      rule_code: issue.rule_code,
      field_path: issue.field_path,
      source_path: issue.source_path,
      authoring_id: issue.authoring_id,
      target_id: issue.target_id,
      decision_constellation_id: issue.decision_constellation_id,
    })),
  }, null, 2), "utf8");
  const providerCallsBefore = (await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json()).calls;

  let releaseHeldRead!: () => void;
  const heldRead = new Promise<void>((resolveRead) => { releaseHeldRead = resolveRead; });
  let signalReadStarted!: () => void;
  const readStarted = new Promise<void>((resolveStarted) => { signalReadStarted = resolveStarted; });
  let hasHeldRead = false;
  const draftReadPattern = `**/api/combat-designer/authoring-drafts/${draftId}`;
  await page.route(draftReadPattern, async (route) => {
    if (!hasHeldRead && route.request().method() === "GET") {
      hasHeldRead = true;
      signalReadStarted();
      await heldRead;
    }
    await route.continue();
  });

  try {
    await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=repair&skill=sk-q&focus=numeric.constellations.C5.effect&from=studio`);
    await readStarted;

    const problemView = page.getByTestId("combat-problem-view");
    await expect(problemView).toBeVisible({timeout: 10_000});
    await page.screenshot({path: resolve(evidenceDir, "c5-validation-first-frame-1280.png"), fullPage: true});
    await expect(page.getByTestId("combat-problem-loading")).toBeVisible({timeout: 1_500});
    await expect(problemView.getByTestId("combat-problem-category")).toHaveCount(0);
    await expect(problemView.locator('[aria-current="page"]')).toHaveCount(0);
    expect(new URL(page.url()).searchParams.get("focus")).toBe("numeric.constellations.C5.effect");
    await page.screenshot({path: resolve(evidenceDir, "c5-validation-loading-1280.png"), fullPage: true});

    releaseHeldRead();
    await expect.poll(async () =>
      problemView.getByTestId("combat-current-draft-problem-group")
        .filter({hasText: "五命Q每层采样额外提升"}).count(),
    {timeout: 30_000}).toBe(1);

    const c5Problem = problemView.getByTestId("combat-current-draft-problem-group")
      .filter({hasText: "五命Q每层采样额外提升"});
    await expect(problemView.getByTestId("combat-problem-category")).toHaveCount(12);
    await expect(c5Problem).toContainText("来源指纹与当前机制文本不一致");
    await expect(c5Problem.locator("details[open]")).toHaveCount(0);
    const c5Action = c5Problem.getByRole("button", {name: "查看 C5 机制来源"});
    await expect(c5Action).toBeVisible();
    const action1280 = await c5Action.boundingBox();
    expect(action1280).not.toBeNull();
    expect(action1280!.y).toBeGreaterThanOrEqual(0);
    expect(action1280!.y + action1280!.height).toBeLessThanOrEqual(900);
    const contentFitsBeforePager = async () => {
      const [contentBox, pagerBox] = await Promise.all([
        problemView.getByTestId("combat-problem-detail-content").boundingBox(),
        problemView.getByTestId("combat-problem-pager").boundingBox(),
      ]);
      return Boolean(contentBox && pagerBox
        && contentBox.y + contentBox.height <= pagerBox.y + 0.5);
    };
    await expect.poll(contentFitsBeforePager).toBe(true);
    await expect(problemView.locator('[aria-current="page"]')).toContainText("C5");
    await page.screenshot({path: resolve(evidenceDir, "c5-validation-ready-1280.png"), fullPage: true});

    await page.setViewportSize({width: 1440, height: 1000});
    await expect(c5Action).toBeVisible();
    const action1440 = await c5Action.boundingBox();
    expect(action1440).not.toBeNull();
    expect(action1440!.y + action1440!.height).toBeLessThanOrEqual(1000);
    await expect.poll(contentFitsBeforePager).toBe(true);
    await page.screenshot({path: resolve(evidenceDir, "c5-validation-ready-1440.png"), fullPage: true});
    await page.setViewportSize({width: 1280, height: 900});

    await page.reload();
    await expect.poll(() =>
      problemView.getByTestId("combat-current-draft-problem-group")
        .filter({hasText: "五命Q每层采样额外提升"}).count(),
    {timeout: 30_000}).toBe(1);
    await expect(problemView.locator('[aria-current="page"]')).toContainText("C5");
    await expect(problemView.getByTestId("combat-current-draft-problem-group")
      .filter({hasText: "五命Q每层采样额外提升"})
      .getByRole("button", {name: "查看 C5 机制来源"})).toBeVisible();
    await page.getByTestId("combat-current-draft-problem-group")
      .filter({hasText: "五命Q每层采样额外提升"})
      .getByRole("button", {name: "查看 C5 机制来源"}).click();
    await expect(page).toHaveURL(/view=review/);
    await expect(page).toHaveURL(/focus=numeric\.constellations\.C5\.effect/);
    await page.goBack();
    await expect(page).toHaveURL(/view=repair/);
    await expect(page.getByTestId("combat-current-draft-problem-group")
      .filter({hasText: "五命Q每层采样额外提升"})).toHaveCount(1);
    await page.goForward();
    await expect(page).toHaveURL(/view=review/);
    await expect(page).toHaveURL(/focus=numeric\.constellations\.C5\.effect/);

    const after = await (await request.get(draftUrl)).json();
    expect(after.revision).toBe(changed.revision);
    expect(after.draft).toEqual(changed.draft);
    expect((await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json()).calls)
      .toBe(providerCallsBefore);
  } finally {
    releaseHeldRead();
    await page.unroute(draftReadPattern);
  }
});

test("failed Draft validation shows a retry action and recovers on the same deep link", async ({page, request}) => {
  test.setTimeout(90_000);
  const draftUrl = `${api}/api/combat-designer/authoring-drafts/${draftId}`;
  const before = await (await request.get(draftUrl)).json();
  const providerCallsBefore = (await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json()).calls;
  let draftReadCount = 0;
  let allowSuccessfulRead = false;
  await page.route(`**/api/combat-designer/authoring-drafts/${draftId}`, async (route) => {
    if (route.request().method() === "GET") {
      draftReadCount += 1;
      if (!allowSuccessfulRead) {
        await route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({detail: "isolated transient read failure"}),
        });
        return;
      }
    }
    await route.continue();
  });

  const retryFocusPath = "numeric.values.resource_sample_stack_cap";
  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=repair&focus=${encodeURIComponent(retryFocusPath)}&from=studio`);
  const error = page.getByTestId("combat-problem-load-error");
  await expect(error).toBeVisible({timeout: 30_000});
  await expect(error.getByRole("button", {name: "重试读取当前 Draft"})).toBeEnabled();
  await expect(page.getByTestId("combat-problem-loading")).toHaveCount(0);
  await expect(page.getByTestId("combat-problem-category")).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get("focus")).toBe(retryFocusPath);

  const readsBeforeRetry = draftReadCount;
  allowSuccessfulRead = true;
  await error.getByRole("button", {name: "重试读取当前 Draft"}).click();
  await expect.poll(() => draftReadCount, {timeout: 10_000}).toBeGreaterThan(readsBeforeRetry);
  await expect.poll(async () => page.getByTestId("combat-problem-category").count(), {timeout: 30_000}).toBeGreaterThan(0);
  await expect(page.getByTestId("combat-problem-load-error")).toHaveCount(0);
  await expect(page.locator('[aria-current="page"]')).toContainText("采样容量上限");
  expect(draftReadCount).toBeGreaterThan(readsBeforeRetry);
  const after = await (await request.get(draftUrl)).json();
  expect(after.revision).toBe(before.revision);
  expect(after.draft).toEqual(before.draft);
  expect((await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json()).calls)
    .toBe(providerCallsBefore);
});

test("a late Draft response cannot replace the role selected while it was loading", async ({page}) => {
  test.setTimeout(90_000);
  let releaseHeldRead!: () => void;
  const heldRead = new Promise<void>((resolveRead) => { releaseHeldRead = resolveRead; });
  let signalReadStarted!: () => void;
  const readStarted = new Promise<void>((resolveStarted) => { signalReadStarted = resolveStarted; });
  let hasHeldRead = false;
  const draftReadPattern = `**/api/combat-designer/authoring-drafts/${draftId}`;
  await page.route(draftReadPattern, async (route) => {
    if (!hasHeldRead && route.request().method() === "GET") {
      hasHeldRead = true;
      signalReadStarted();
      await heldRead;
    }
    await route.continue();
  });

  try {
    await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=repair&skill=sk-q&focus=numeric.constellations.C5.effect`);
    await readStarted;
    const characterPicker = page.getByRole("combobox", {name: "选择世界观角色"});
    await expect(characterPicker).toBeVisible();
    await expect.poll(async () => characterPicker.locator("option").count()).toBeGreaterThan(1);
    const roleOptions = await characterPicker.locator("option").evaluateAll((options) => options
      .map((option) => ({value: (option as HTMLOptionElement).value, text: option.textContent ?? ""}))
      .filter((option) => option.value && option.value !== "char_office_006"));
    expect(roleOptions.length).toBeGreaterThan(0);
    const nextCharacterId = roleOptions[0].value;

    await characterPicker.selectOption(nextCharacterId);
    await expect(page.getByTestId("combat-selected-character")).toHaveAttribute("data-character-id", nextCharacterId, {timeout: 30_000});
    expect(new URL(page.url()).searchParams.get("character_id")).toBe(nextCharacterId);
    const selectedRoleDraftId = new URL(page.url()).searchParams.get("draft_id");
    expect(selectedRoleDraftId).not.toBe(draftId);

    releaseHeldRead();
    await expect(page.getByTestId("combat-selected-character")).toHaveAttribute("data-character-id", nextCharacterId);
    expect(new URL(page.url()).searchParams.get("draft_id")).toBe(selectedRoleDraftId);
    await expect(page.getByTestId("combat-problem-category")).toHaveCount(0);
  } finally {
    releaseHeldRead();
    await page.unroute(draftReadPattern);
  }
});

test("a late response for one Draft cannot replace a newer Draft selection", async ({page, request}) => {
  test.setTimeout(90_000);
  const draftList = await (await request.get(`${api}/api/combat-designer/authoring-drafts`, {
    params: {character_id: characterId},
  })).json();
  const nextDraft = (draftList.drafts as Array<{draft_id: string; revision: number}>)
    .find((record) => record.draft_id !== draftId);
  expect(nextDraft).toBeTruthy();

  let releaseHeldRead!: () => void;
  const heldRead = new Promise<void>((resolveRead) => { releaseHeldRead = resolveRead; });
  let signalReadStarted!: () => void;
  const readStarted = new Promise<void>((resolveStarted) => { signalReadStarted = resolveStarted; });
  let hasHeldRead = false;
  const staleDraftPattern = `**/api/combat-designer/authoring-drafts/${draftId}`;
  await page.route(staleDraftPattern, async (route) => {
    if (!hasHeldRead && route.request().method() === "GET") {
      hasHeldRead = true;
      signalReadStarted();
      await heldRead;
    }
    await route.continue();
  });

  try {
    await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=repair`);
    await readStarted;
    const savedDraftPicker = page.getByRole("combobox", {name: "打开已保存的战斗设计草稿"});
    await expect(savedDraftPicker).toBeVisible();
    const nextDraftOption = `authoring:${nextDraft!.draft_id}`;
    await expect(savedDraftPicker.locator(`option[value="${nextDraftOption}"]`)).toHaveCount(1, {timeout: 30_000});

    await savedDraftPicker.selectOption(nextDraftOption);
    await expect.poll(() => new URL(page.url()).searchParams.get("draft_id"), {timeout: 10_000})
      .toBe(nextDraft!.draft_id);
    await expect(page.getByTestId("combat-character-context"))
      .toContainText(`revision ${nextDraft!.revision}`, {timeout: 30_000});

    releaseHeldRead();
    await expect(page.getByTestId("combat-character-context"))
      .toContainText(`revision ${nextDraft!.revision}`);
    expect(new URL(page.url()).searchParams.get("draft_id")).toBe(nextDraft!.draft_id);
    await expect(page.getByTestId("combat-problem-view")).toBeVisible();
  } finally {
    releaseHeldRead();
    await page.unroute(staleDraftPattern);
  }
});
