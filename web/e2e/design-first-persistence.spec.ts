import {mkdirSync, mkdtempSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {expect, test} from "@playwright/test";

const FAKE_API = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const CHARACTER_ID = "char_combat_review_e2e";
const SCREENSHOT_DIR = process.env.COMBAT_E2E_SCREENSHOT_DIR
  ?? mkdtempSync(join(tmpdir(), "game-ai-agent-design-first-"));

function fakeApi(path: string): string {
  return `${FAKE_API}${path}`;
}

async function showDrafts(page: import("@playwright/test").Page) {
  const open = page.getByRole("button", {name: "切换角色或草稿"});
  await expect(page.getByTestId("combat-module-overview").or(page.getByTestId("design-first-review")).first()).toBeVisible();
  if (await open.isVisible()) await open.click();
  await expect(page.getByTestId("authoring-draft-list")).toBeVisible();
}

async function createBlankDraft(
  page: import("@playwright/test").Page,
  request: import("@playwright/test").APIRequestContext,
  characterId: string,
): Promise<{draftId: string; revision: number}> {
  await page.goto(`/skills?character_id=${characterId}&view=overview&from=studio`);
  await showDrafts(page);
  await expect(page.getByTestId("authoring-draft-list")).toBeVisible({timeout: 30_000});
  await page.getByRole("button", {name: "新建空白草稿"}).click();
  await expect(page.getByTestId("authoring-draft-list").getByRole("listitem")).toHaveCount(1);
  const response = await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${characterId}`));
  expect(response.ok()).toBeTruthy();
  const payload = await response.json() as {drafts: Array<{draft_id: string; revision: number}>};
  expect(payload.drafts).toHaveLength(1);
  const draft = payload.drafts[0];
  await page.goto(`/skills?character_id=${characterId}&draft_id=${draft.draft_id}&view=overview&from=studio`);
  await expect(page.getByTestId("combat-module-overview")).toBeVisible();
  await expect(page.getByTestId("authoring-draft-list").locator('[role="listitem"][data-selected="true"]')).toHaveCount(1);
  return {draftId: draft.draft_id, revision: draft.revision};
}

async function deleteDraft(
  request: import("@playwright/test").APIRequestContext,
  draftId: string,
  revision: number,
): Promise<void> {
  const response = await request.delete(fakeApi(`/api/combat-designer/authoring-drafts/${draftId}`), {
    data: {expected_revision: revision},
  });
  expect(response.status(), await response.text()).toBe(200);
}

test("Design-first saves, reopens and continues editing the current Draft plan", async ({page, request, browser}) => {
  test.setTimeout(240_000);
  mkdirSync(SCREENSHOT_DIR, {recursive: true});
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto(`/skills?character_id=${CHARACTER_ID}&view=overview&from=studio`);

  await showDrafts(page);
  await expect(page.getByTestId("authoring-draft-list")).toBeVisible({timeout: 30_000});
  await page.getByRole("button", {name: "新建空白草稿"}).click();
  await expect(page.getByTestId("authoring-draft-list").getByRole("listitem")).toHaveCount(1);
  const draftListResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${CHARACTER_ID}`));
  expect(draftListResponse.ok()).toBeTruthy();
  const draftList = await draftListResponse.json() as {
    drafts: Array<{draft_id: string; revision: number}>;
  };
  expect(draftList.drafts).toHaveLength(1);
  const sourceDraft = draftList.drafts[0];
  let currentRevision = sourceDraft.revision;
  let draftDeleted = false;
  let runId = "";

  try {
    await page.goto(`/skills?character_id=${CHARACTER_ID}&draft_id=${sourceDraft.draft_id}&view=generation&from=studio`);
    await expect(page.getByTestId("authoring-draft-list").locator('[role="listitem"][data-selected="true"]')).toHaveCount(1);
    await page.getByRole("tab", {name: "AI 创作"}).click();
    await page.getByLabel("Design-first 创作要求").fill("新建草稿后直接生成，Run 必须绑定这份当前作品。 ");
    await page.getByTestId("plan-only-options").locator("summary").click();
    const briefSaveRequestPromise = page.waitForRequest((browserRequest) =>
      browserRequest.method() === "PUT"
      && new URL(browserRequest.url()).pathname === `/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`,
    );
    const briefSaveResponsePromise = page.waitForResponse((response) =>
      response.request().method() === "PUT"
      && new URL(response.url()).pathname === `/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`,
    );
    await page.getByTestId("design-first-start").getByRole("button", {name: "保存创作要求"}).click();
    const briefSaveRequest = await briefSaveRequestPromise;
    const briefSaveResponse = await briefSaveResponsePromise;
    expect(briefSaveResponse.status(), await briefSaveResponse.text()).toBe(200);
    const briefSaveBody = briefSaveRequest.postDataJSON() as {expected_revision: number};
    expect(briefSaveBody.expected_revision).toBe(sourceDraft.revision);
    const savedBriefDraft = await briefSaveResponse.json() as {draft_id: string; character_id: string; revision: number};
    expect(savedBriefDraft.draft_id).toBe(sourceDraft.draft_id);
    expect(savedBriefDraft.character_id).toBe(CHARACTER_ID);
    expect(savedBriefDraft.revision).toBe(sourceDraft.revision + 1);
    await expect(page.getByTestId("authoring-draft-list").getByRole("listitem")).toContainText(`修订 ${savedBriefDraft.revision}`);
    currentRevision = savedBriefDraft.revision;

    await page.getByLabel("交付范围").selectOption("SKILLS_ONLY");
    const generationRequestPromise = page.waitForRequest((browserRequest) =>
      browserRequest.method() === "POST"
      && new URL(browserRequest.url()).pathname === "/api/combat-designer/ai/generation-runs",
    );
    const generationResponsePromise = page.waitForResponse((response) =>
      response.request().method() === "POST"
      && new URL(response.url()).pathname === "/api/combat-designer/ai/generation-runs",
    );
    page.once("dialog", async (dialog) => dialog.accept());
    await page.getByTestId("design-first-generate").click();
    const generationRequest = await generationRequestPromise;
    const generationResponse = await generationResponsePromise;
    const requestBody = generationRequest.postDataJSON() as Record<string, unknown>;
    expect(generationResponse.status()).toBe(202);
    const startedRun = await generationResponse.json() as {run_id: string; deliverable_scope: string};
    expect(startedRun.deliverable_scope).toBe("SKILLS_ONLY");
    runId = startedRun.run_id;

    // WHY: This generates immediately from the revision returned by the Brief save,
    // without refreshing the page to rebuild the selected Draft snapshot.
    expect(requestBody.authoring_draft_id).toBe(sourceDraft.draft_id);
    expect(requestBody.authoring_draft_revision).toBe(savedBriefDraft.revision);
    expect(requestBody.deliverable_scope).toBe("SKILLS_ONLY");
    await expect(page.getByRole("button", {name: "保存到当前草稿"})).toBeEnabled();

    await expect(page.getByTestId("design-first-review")).toBeVisible({timeout: 120_000});
    await page.screenshot({path: `${SCREENSHOT_DIR}\\10-pending-current-draft.png`, fullPage: true});
    await page.getByRole("button", {name: "编辑源码"}).click();
    const originalMarkdown = await page.getByTestId("design-first-markdown").inputValue();
    expect(originalMarkdown).toContain("## 一、核心玩法");
    expect(originalMarkdown).toContain("基础循环不依赖命座即可独立循环");
    const editedMarkdown = `${originalMarkdown}\n\n### 策划人工修改\n\n保留这条已审核的战术取舍。\n`;
    await page.getByTestId("design-first-markdown").fill(editedMarkdown);
    await page.getByRole("button", {name: "保存到当前草稿"}).click();
    await expect(page.getByText("策划方案已确认并保存到 Authoring Draft", {exact: false})).toBeVisible();

    const firstSaveResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`));
    expect(firstSaveResponse.ok()).toBeTruthy();
    const firstSave = await firstSaveResponse.json() as {
      revision: number;
      run_id: string;
      linked_generation_run: {run_id: string} | null;
      draft: {creative_brief: string; design_first_plan: {source_run_id: string; original_markdown: string; reviewed_markdown: string; engineering_status: string; draft_revision: number}; design_first_plan_history: unknown[]};
    };
    expect(firstSave.revision).toBe(currentRevision + 1);
    currentRevision = firstSave.revision;
    expect(firstSave.linked_generation_run?.run_id).toBe(runId);
    expect(firstSave.draft.creative_brief).not.toContain(originalMarkdown);
    expect(firstSave.draft.design_first_plan.source_run_id).toBe(runId);
    expect(firstSave.draft.design_first_plan.original_markdown).toBe(originalMarkdown);
    expect(firstSave.draft.design_first_plan.reviewed_markdown).toBe(editedMarkdown);
    expect(firstSave.draft.design_first_plan.engineering_status).toBe("NOT_ENGINEERED");
    expect(firstSave.draft.design_first_plan.draft_revision).toBe(firstSave.revision);
    expect(firstSave.draft.design_first_plan_history).toHaveLength(0);

    await page.goto("/skills?character_id=" + CHARACTER_ID + "&draft_id=" + sourceDraft.draft_id + "&view=skill_editor&from=studio");
    await expect(page.getByRole("region", {name: "可编辑创作草稿"})).toBeVisible();
    await page.getByRole("tab", {name: "成长与命座"}).click();
    await expect(page.getByRole("button", {name: "手动初始化 C1–C6 模板"})).toBeVisible();
    await expect(page.getByRole("button", {name: "AI 生成六命座"})).toBeVisible();
    await expect(page.getByRole("button", {name: "设计数值", exact: true})).toBeVisible();
    await page.getByRole("button", {name: "手动初始化 C1–C6 模板"}).click();
    await page.locator(".combat-constellation-selector").getByRole("button", {name: /C3/}).click();
    await expect(page.getByLabel("C3命座效果")).toHaveValue(/普通攻击、E 技能和 Q 技能/);
    await expect(page.getByLabel("C3命座效果")).toHaveAttribute("readonly", "");
    const templateSaved = page.waitForResponse((response) =>
      response.request().method() === "PUT" && new URL(response.url()).pathname ===
        "/api/combat-designer/ai/generation-runs/" + runId + "/authoring-draft",
    );
    await page.getByRole("button", {name: "保存创作草稿", exact: true}).click();
    const templateResponse = await templateSaved;
    expect(templateResponse.status(), await templateResponse.text()).toBe(200);
    const template = await templateResponse.json();
    expect(template.draft_id).toBe(sourceDraft.draft_id);
    expect(template.revision).toBe(currentRevision + 1);
    expect(template.draft.numeric.constellations).toHaveLength(6);
    currentRevision = template.revision;

    await page.goto(`/skills?character_id=${CHARACTER_ID}&draft_id=${sourceDraft.draft_id}&view=overview&from=studio`);
    await expect(page.getByTestId("saved-design-first-plan-preview")).toContainText("保留这条已审核的战术取舍");
    await page.screenshot({path: `${SCREENSHOT_DIR}\\11-saved-plan-reopened.png`, fullPage: true});
    await page.getByRole("button", {name: "继续编辑策划方案"}).click();
    const continuedMarkdown = `${editedMarkdown}\n### 二次编辑\n\n保存后刷新仍可继续。\n`;
    await page.getByTestId("saved-design-first-plan-editor").fill(continuedMarkdown);
    const planUpdateResponsePromise = page.waitForResponse((response) =>
      response.request().method() === "PUT"
      && new URL(response.url()).pathname === `/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`,
    );
    await expect(page.getByRole("button", {name: "保存策划方案"})).toBeEnabled();
    await page.getByRole("button", {name: "保存策划方案"}).click();
    const planUpdateResponse = await planUpdateResponsePromise;
    expect(planUpdateResponse.status(), await planUpdateResponse.text()).toBe(200);
    await page.goto(`/skills?character_id=${CHARACTER_ID}&draft_id=${sourceDraft.draft_id}&view=overview&from=studio`);
    await expect(page.getByTestId("saved-design-first-plan-preview")).toContainText("保存后刷新仍可继续", {timeout: 15_000});
    await page.screenshot({path: `${SCREENSHOT_DIR}\\11-saved-plan-edited-again.png`, fullPage: true});
    const secondSaveResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`));
    const secondSave = await secondSaveResponse.json() as {
      revision: number;
      draft: {
        design_first_plan: {original_markdown: string; reviewed_markdown: string; draft_revision: number; saved_at: string};
        design_first_plan_history: Array<{source_run_id: string; original_markdown: string; reviewed_markdown: string; draft_revision: number}>;
      };
    };
    expect(secondSave.revision).toBe(currentRevision + 1);
    currentRevision = secondSave.revision;
    expect(secondSave.draft.design_first_plan.original_markdown).toBe(originalMarkdown);
    expect(secondSave.draft.design_first_plan.reviewed_markdown).toBe(continuedMarkdown);
    expect(secondSave.draft.design_first_plan.draft_revision).toBe(secondSave.revision);
    expect(secondSave.draft.design_first_plan_history).toHaveLength(1);
    expect(secondSave.draft.design_first_plan_history[0]).toMatchObject({
      source_run_id: runId,
      original_markdown: originalMarkdown,
      reviewed_markdown: editedMarkdown,
      draft_revision: firstSave.revision,
    });

    await page.getByRole("button", {name: "继续编辑策划方案"}).click();
    const thirdMarkdown = `${continuedMarkdown}\n### 三次编辑\n\n明确资源失效时间。\n`;
    await page.getByTestId("saved-design-first-plan-editor").fill(thirdMarkdown);
    const thirdSaveResponsePromise = page.waitForResponse((response) =>
      response.request().method() === "PUT"
      && new URL(response.url()).pathname === `/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`,
    );
    await page.getByRole("button", {name: "保存策划方案"}).click();
    const thirdSaveResponse = await thirdSaveResponsePromise;
    expect(thirdSaveResponse.status(), await thirdSaveResponse.text()).toBe(200);
    const thirdSavePayload = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`))).json() as {
      revision: number;
      draft: {
        design_first_plan: {original_markdown: string; reviewed_markdown: string; draft_revision: number; saved_at: string};
        design_first_plan_history: Array<{reviewed_markdown: string; draft_revision: number}>;
      };
    };
    expect(thirdSavePayload.revision).toBe(currentRevision + 1);
    currentRevision = thirdSavePayload.revision;
    expect(thirdSavePayload.draft.design_first_plan.reviewed_markdown).toBe(thirdMarkdown);
    expect(thirdSavePayload.draft.design_first_plan.draft_revision).toBe(currentRevision);
    expect(thirdSavePayload.draft.design_first_plan_history).toHaveLength(2);
    expect(thirdSavePayload.draft.design_first_plan_history.map((item) => item.reviewed_markdown)).toEqual([
      editedMarkdown,
      continuedMarkdown,
    ]);
    expect(thirdSavePayload.draft.design_first_plan_history.map((item) => item.draft_revision)).toEqual([
      firstSave.revision,
      secondSave.revision,
    ]);

    const noOpSave = await request.put(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`), {
      data: {expected_revision: currentRevision, draft: thirdSavePayload.draft},
    });
    expect(noOpSave.status(), await noOpSave.text()).toBe(200);
    const noOpSaved = await noOpSave.json() as {
      revision: number;
      draft: {design_first_plan: {draft_revision: number; saved_at: string}; design_first_plan_history: unknown[]};
    };
    expect(noOpSaved.revision).toBe(currentRevision + 1);
    expect(noOpSaved.draft.design_first_plan.draft_revision).toBe(currentRevision);
    expect(noOpSaved.draft.design_first_plan.saved_at).toBe(thirdSavePayload.draft.design_first_plan.saved_at);
    expect(noOpSaved.draft.design_first_plan_history).toHaveLength(2);
    const staleWrite = await request.put(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`), {
      data: {expected_revision: currentRevision, draft: noOpSaved.draft},
    });
    expect(staleWrite.status()).toBe(409);
    currentRevision = noOpSaved.revision;

    await page.close();
    const reopenedCurrentDraft = await browser.newPage();
    await reopenedCurrentDraft.setViewportSize({width: 1440, height: 900});
    await reopenedCurrentDraft.goto(`/skills?character_id=${CHARACTER_ID}&draft_id=${sourceDraft.draft_id}&view=overview&from=studio`);
    await expect(reopenedCurrentDraft.getByTestId("saved-design-first-plan-preview")).toContainText("明确资源失效时间", {timeout: 15_000});

    const copyResponse = await request.post(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}/copy`), {
      data: {expected_revision: currentRevision, display_name: "策划版本隔离副本"},
    });
    expect(copyResponse.status(), await copyResponse.text()).toBe(201);
    const copiedPlan = await copyResponse.json() as {
      draft_id: string;
      revision: number;
      draft: {design_first_plan: {draft_revision: number; reviewed_markdown: string}; design_first_plan_history: unknown[]};
    };
    expect(copiedPlan.revision).toBe(1);
    expect(copiedPlan.draft.design_first_plan.draft_revision).toBe(1);
    expect(copiedPlan.draft.design_first_plan.reviewed_markdown).toBe(thirdMarkdown);
    expect(copiedPlan.draft.design_first_plan_history).toHaveLength(2);

    await reopenedCurrentDraft.goto(`/skills?character_id=${CHARACTER_ID}&draft_id=${copiedPlan.draft_id}&view=overview&from=studio`);
    await expect(reopenedCurrentDraft.getByTestId("saved-design-first-plan-preview")).toContainText("明确资源失效时间");
    await reopenedCurrentDraft.getByRole("button", {name: "继续编辑策划方案"}).click();
    const copiedEditMarkdown = `${thirdMarkdown}\n### 副本专属内容\n`;
    await reopenedCurrentDraft.getByTestId("saved-design-first-plan-editor").fill(copiedEditMarkdown);
    const copiedEditResponsePromise = reopenedCurrentDraft.waitForResponse((response) =>
      response.request().method() === "PUT"
      && new URL(response.url()).pathname === `/api/combat-designer/authoring-drafts/${copiedPlan.draft_id}`,
    );
    await reopenedCurrentDraft.getByRole("button", {name: "保存策划方案"}).click();
    expect((await copiedEditResponsePromise).status()).toBe(200);
    const originalAfterCopy = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draft_id}`))).json() as {
      draft: {design_first_plan: {reviewed_markdown: string}; design_first_plan_history: unknown[]};
    };
    const copyAfterEdit = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${copiedPlan.draft_id}`))).json() as {
      draft: {design_first_plan: {reviewed_markdown: string}; design_first_plan_history: unknown[]};
    };
    expect(originalAfterCopy.draft.design_first_plan.reviewed_markdown).toBe(thirdMarkdown);
    expect(originalAfterCopy.draft.design_first_plan_history).toHaveLength(2);
    expect(copyAfterEdit.draft.design_first_plan.reviewed_markdown).toBe(copiedEditMarkdown);
    expect(copyAfterEdit.draft.design_first_plan_history).toHaveLength(3);
    await reopenedCurrentDraft.close();

    const providerCallsResponse = await request.get(fakeApi("/__test__/provider-calls"));
    const providerCalls = await providerCallsResponse.json() as {calls: number};
    const formalDraftList = await (await request.get(fakeApi("/api/combat-designer/drafts"))).json() as {
      authoring_drafts: Array<{draft_id: string; revision: number; character_id: string}>;
    };
    for (const draft of formalDraftList.authoring_drafts.filter((item) => item.character_id === CHARACTER_ID)) {
      await deleteDraft(request, draft.draft_id, draft.revision);
    }
    draftDeleted = true;
    const reopened = await browser.newPage();
    await reopened.goto(`/skills?character_id=${CHARACTER_ID}&view=review&from=studio`);
    const historyPicker = reopened.getByLabel("选择历史策划方案");
    await expect(historyPicker).toBeVisible();
    await historyPicker.selectOption(runId);
    await expect(reopened.getByTestId("design-first-review")).toContainText("策划方案已确认");
    await expect(reopened.getByTestId("design-first-review")).toContainText("Fake Provider 策划方案");
    await reopened.screenshot({path: `${SCREENSHOT_DIR}\\12-deleted-draft-history-restored.png`, fullPage: true});
    const callsAfterHistoryRead = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};
    expect(callsAfterHistoryRead.calls).toBe(providerCalls.calls);
    const retainedRunResponse = await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`));
    expect(retainedRunResponse.status()).toBe(200);
    const retainedRun = await retainedRunResponse.json() as {skill_proposal: {body: string}};
    expect(retainedRun.skill_proposal.body).toBe(originalMarkdown);
    await reopened.close();
  } finally {
    if (!draftDeleted) {
      const currentDraftList = await (await request.get(fakeApi("/api/combat-designer/drafts"))).json() as {
        authoring_drafts: Array<{draft_id: string; revision: number; character_id: string}>;
      };
      for (const draft of currentDraftList.authoring_drafts.filter((item) => item.character_id === CHARACTER_ID)) {
        await deleteDraft(request, draft.draft_id, draft.revision);
      }
    }
  }
});

test("a changed source Draft revision blocks overwrite and leaves save-as-new available", async ({page, request}) => {
  test.setTimeout(180_000);
  mkdirSync(SCREENSHOT_DIR, {recursive: true});
  await page.setViewportSize({width: 1440, height: 900});
  const sourceDraft = await createBlankDraft(page, request, CHARACTER_ID);
  try {
    await page.getByRole("tab", {name: "AI 创作"}).click();
    await page.getByLabel("Design-first 创作要求").fill("保留生成时的来源修订；外部改动后不能覆盖。");
    await page.getByTestId("plan-only-options").locator("summary").click();
    // Hold the first read so a second click cannot create an independent model request.
    let finishRead!: () => void;
    const releaseRead = new Promise<void>((resolve) => { finishRead = resolve; });
    const draftPath = `**/api/combat-designer/authoring-drafts/${sourceDraft.draftId}`;
    await page.route(draftPath, async (route) => {
      await releaseRead;
      await route.continue();
    }, {times: 1});

    const generationRequestPromise = page.waitForRequest((browserRequest) =>
      browserRequest.method() === "POST"
      && new URL(browserRequest.url()).pathname === "/api/combat-designer/ai/generation-runs",
    );
    const generationResponsePromise = page.waitForResponse((response) =>
      response.request().method() === "POST"
      && new URL(response.url()).pathname === "/api/combat-designer/ai/generation-runs",
    );
    page.once("dialog", async (dialog) => dialog.accept());
    const readingDraft = page.waitForRequest(draftPath);
    await page.getByTestId("design-first-generate").click();
    await readingDraft;
    try {
      await expect(page.getByTestId("design-first-generate")).toBeDisabled();
    } finally {
      finishRead();
    }
    const generationRequest = await generationRequestPromise;
    const generationResponse = await generationResponsePromise;
    const requestBody = generationRequest.postDataJSON() as Record<string, unknown>;
    expect(requestBody.authoring_draft_id).toBe(sourceDraft.draftId);
    expect(requestBody.authoring_draft_revision).toBe(sourceDraft.revision);
    const runId = (await generationResponse.json() as {run_id: string}).run_id;
    await expect(page.getByTestId("design-first-review")).toContainText("策划方案待审核", {timeout: 120_000});

    const changed = await request.patch(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draftId}/name`), {
      data: {expected_revision: sourceDraft.revision, display_name: "生成后并发改名"},
    });
    expect(changed.status(), await changed.text()).toBe(200);
    const changedRecord = await changed.json() as {revision: number};
    await page.reload();
    await expect(page.getByTestId("design-first-review")).toContainText("策划方案待审核", {timeout: 20_000});
    const conflictNotice = page.getByTestId("design-first-draft-binding-conflict");
    await expect(conflictNotice).toContainText("保存到当前草稿");
    await expect(conflictNotice).toContainText("另存为新草稿");
    const conflictBox = await conflictNotice.boundingBox();
    expect(conflictBox).not.toBeNull();
    expect(conflictBox!.y).toBeLessThan(720);
    await page.screenshot({path: `${SCREENSHOT_DIR}\\11b-draft-revision-conflict-reload.png`, fullPage: true});
    await expect(page.getByRole("button", {name: "保存到当前草稿"})).toBeDisabled();
    await expect(page.getByRole("button", {name: "另存为新草稿"})).toBeEnabled();
    await page.screenshot({path: `${SCREENSHOT_DIR}\\11b-draft-revision-conflict.png`, fullPage: true});
    const providerCallsBeforeSaveAsNew = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};

    await page.getByRole("button", {name: "另存为新草稿"}).click();
    await expect(page.getByTestId("design-first-review")).toContainText("策划方案已确认");
    const originalResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${sourceDraft.draftId}`));
    const original = await originalResponse.json() as {revision: number; draft: {display_name: string; design_first_plan?: unknown}};
    expect(original.revision).toBe(changedRecord.revision);
    expect(original.draft.display_name).toBe("生成后并发改名");
    expect(original.draft.design_first_plan).toBeNull();

    const draftsResponse = await request.get(fakeApi("/api/combat-designer/drafts"));
    const drafts = await draftsResponse.json() as {authoring_drafts: Array<{draft_id: string; revision: number; character_id: string; design_content_status: string}>};
    const savedCopy = drafts.authoring_drafts.find((draft) =>
      draft.character_id === CHARACTER_ID && draft.draft_id !== sourceDraft.draftId && draft.design_content_status === "PLAN_SAVED");
    expect(savedCopy).toBeDefined();
    await expect.poll(() => new URL(page.url()).searchParams.get("draft_id")).toBe(savedCopy!.draft_id);
    expect(new URL(page.url()).searchParams.get("run_id")).toBe(runId);
    const copyResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${savedCopy!.draft_id}`));
    const copy = await copyResponse.json() as {draft: {design_first_plan: {source_run_id: string}}};
    expect(copy.draft.design_first_plan.source_run_id).toBe(runId);
    const providerCallsAfterSaveAsNew = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};
    expect(providerCallsAfterSaveAsNew.calls).toBe(providerCallsBeforeSaveAsNew.calls);

    await showDrafts(page);
    await expect(page.getByTestId("authoring-draft-list").locator('[data-selected="true"]')).toContainText("策划方案已保存");
    page.once("dialog", async (dialog) => dialog.accept());
    await page.getByRole("button", {name: "新建空白草稿"}).click();
    await expect(page.getByTestId("authoring-draft-list").getByRole("listitem")).toHaveCount(3);
    await page.reload();
    await expect(page.getByTestId("combat-module-review-status")).toContainText("尚未开始设计", {timeout: 20_000});
    await expect(page.getByTestId("design-first-review")).toHaveCount(0);
    await page.screenshot({path: `${SCREENSHOT_DIR}\\11c-new-blank-does-not-inherit-history.png`, fullPage: true});
  } finally {
    const finalList = await (await request.get(fakeApi("/api/combat-designer/drafts"))).json() as {
      authoring_drafts: Array<{draft_id: string; revision: number; character_id: string}>;
    };
    for (const draft of finalList.authoring_drafts.filter((item) => item.character_id === CHARACTER_ID)) {
      await deleteDraft(request, draft.draft_id, draft.revision);
    }
  }
});

test("an empty Draft is shown as not started, without default validation findings", async ({page, request}) => {
  mkdirSync(SCREENSHOT_DIR, {recursive: true});
  await page.setViewportSize({width: 1440, height: 900});
  const sourceDraft = await createBlankDraft(page, request, CHARACTER_ID);
  try {
    await page.getByRole("tab", {name: "方案审核"}).click();
    const reviewStatus = page.getByTestId("combat-module-review-status");
    await expect(reviewStatus).not.toContainText("校验问题");
    await expect(reviewStatus).toContainText("尚未开始设计");
    await page.screenshot({path: `${SCREENSHOT_DIR}\\13-empty-draft-review.png`, fullPage: true});
  } finally {
    await deleteDraft(request, sourceDraft.draftId, sourceDraft.revision);
  }
});

test("a blank Authoring Draft does not present the published Canon skill as its content", async ({page, request}) => {
  const sourceDraft = await createBlankDraft(page, request, CHARACTER_ID);
  try {
    const overview = page.getByTestId("combat-module-overview");
    await expect(overview).toBeVisible();
    await expect(overview).not.toContainText("拾音轻斩");
    await expect(overview).toContainText("待设计");
  } finally {
    await deleteDraft(request, sourceDraft.draftId, sourceDraft.revision);
  }
});

test("published Canon skills are labeled as read-only references when no Draft is selected", async ({page}) => {
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto(`/skills?character_id=${CHARACTER_ID}&view=overview&from=studio`);
  const overview = page.getByTestId("combat-module-overview");
  await expect(overview).toBeVisible({timeout: 30_000});
  await expect(overview).toContainText("已发布技能参考");
  await expect(overview).toContainText("已发布技能（Canon）· 只读参考");
  await expect(overview).toContainText("新建 Authoring Draft 不会自动继承");
});

test("pending and rejected Design-first plans are findable after closing Studio without another Provider call", async ({page, browser, request}) => {
  test.setTimeout(240_000);
  mkdirSync(SCREENSHOT_DIR, {recursive: true});
  const characterId = "char_combat_history_review_e2e";
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto(`/skills?character_id=${characterId}&view=generation&from=studio`);
  await page.getByRole("tab", {name: "AI 创作"}).click();
  await page.getByLabel("Design-first 创作要求").fill("用于验证待审核历史恢复的隔离方案。");
  await page.getByTestId("plan-only-options").locator("summary").click();

  const generationRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && new URL(browserRequest.url()).pathname === "/api/combat-designer/ai/generation-runs",
  );
  const generationResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/ai/generation-runs",
  );
  page.once("dialog", async (dialog) => dialog.accept());
  await page.getByTestId("design-first-generate").click();
  const generationRequest = await generationRequestPromise;
  const generationResponse = await generationResponsePromise;
  const requestBody = generationRequest.postDataJSON() as Record<string, unknown>;
  expect(requestBody.authoring_draft_id).toBeUndefined();
  expect(requestBody.authoring_draft_revision).toBeUndefined();
  const runId = (await generationResponse.json() as {run_id: string}).run_id;

  await expect(page.getByTestId("design-first-review")).toContainText("策划方案待审核", {timeout: 120_000});
  await page.screenshot({path: `${SCREENSHOT_DIR}\\14-pending-plan-before-close.png`, fullPage: true});
  const providerCallsBeforeRestore = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};

  const directRunPage = await browser.newPage();
  await directRunPage.setViewportSize({width: 1440, height: 900});
  await directRunPage.goto(`/skills?character_id=${characterId}&view=review&from=studio&run_id=${runId}`);
  await expect(directRunPage.getByTestId("design-first-review")).toContainText("策划方案待审核");
  await directRunPage.screenshot({path: `${SCREENSHOT_DIR}\\14b-pending-plan-direct-run-url.png`, fullPage: true});
  await directRunPage.close();

  await page.reload();
  await expect(page.getByTestId("design-first-review")).toContainText("策划方案待审核");
  await page.close();

  const reopened = await browser.newPage();
  await reopened.setViewportSize({width: 1440, height: 900});
  await reopened.goto(`/skills?character_id=${characterId}&view=review&from=studio`);
  await expect(reopened.getByTestId("design-first-review")).toContainText("策划方案待审核", {timeout: 20_000});
  await expect(reopened.getByTestId("design-first-review")).toContainText("Fake Provider 策划方案");
  const providerCallsAfterUniqueRestore = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};
  expect(providerCallsAfterUniqueRestore.calls).toBe(providerCallsBeforeRestore.calls);
  await reopened.screenshot({path: `${SCREENSHOT_DIR}\\15-unique-pending-plan-auto-restored.png`, fullPage: true});
  await showDrafts(reopened);
  await reopened.getByLabel("选择世界观角色").selectOption("char_combat_finalization_fixture");
  await expect(reopened.getByTestId("combat-selected-character")).toHaveAttribute("data-character-id", "char_combat_finalization_fixture");
  await reopened.getByLabel("选择世界观角色").selectOption(characterId);
  await expect(reopened.getByTestId("design-first-review")).toContainText("策划方案待审核", {timeout: 20_000});
  const providerCallsAfterRoleReturn = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};
  expect(providerCallsAfterRoleReturn.calls).toBe(providerCallsBeforeRestore.calls);
  await reopened.close();

  const secondStart = await request.post(fakeApi("/api/combat-designer/ai/generation-runs"), {
    data: {
      character_id: characterId,
      brief: "同一角色的第二份待审核策划，用于验证多方案必须由用户选择。",
      scope: ["all"],
      workflow_mode: "product_workbench_vnext",
      generation_contract: "combat_designer_v6_unified",
      generation_mode: "design_first",
    },
  });
  expect(secondStart.status(), await secondStart.text()).toBe(202);
  const secondRunId = (await secondStart.json() as {run_id: string}).run_id;
  await expect.poll(async () => {
    const response = await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${secondRunId}`));
    if (!response.ok()) return "MISSING";
    return (await response.json() as {status: string}).status;
  }, {timeout: 120_000}).toBe("SUCCEEDED");
  const providerCallsAfterTwoRuns = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};

  const multiplePendingPage = await browser.newPage();
  await multiplePendingPage.setViewportSize({width: 1440, height: 900});
  await multiplePendingPage.goto(`/skills?character_id=${characterId}&view=review&from=studio`);
  await expect(multiplePendingPage.getByTestId("pending-design-first-review-status")).toContainText("2 份策划方案待审核", {timeout: 20_000});
  await expect(multiplePendingPage.getByTestId("design-first-review")).toHaveCount(0);
  const multiplePicker = multiplePendingPage.getByLabel("选择历史策划方案");
  await expect(multiplePicker.locator("option")).toHaveCount(3);
  await multiplePicker.selectOption(runId);
  await expect(multiplePendingPage.getByTestId("design-first-review")).toContainText("策划方案待审核");
  await multiplePendingPage.getByRole("button", {name: "编辑源码"}).click();
  const editingPlan = multiplePendingPage.getByTestId("design-first-markdown");
  const original = await editingPlan.inputValue();
  await editingPlan.fill(`${original}\n历史切换前未保存的修改`);
  await multiplePicker.selectOption(secondRunId);
  await multiplePendingPage.getByTestId("unsaved-work-dialog").getByRole("button", {name: "取消"}).click();
  await expect(editingPlan).toHaveValue(/历史切换前未保存的修改/);
  await expect(multiplePicker).toHaveValue(runId);
  await editingPlan.fill(original);
  await multiplePendingPage.getByLabel("拒绝策划方案的反馈").fill("原方案人物表达偏离角色，需要从战斗判断体现性格。");
  await multiplePendingPage.getByRole("button", {name: "拒绝方案"}).click();
  await expect(multiplePendingPage.getByTestId("design-first-rejection-feedback-readonly")).toContainText("原方案人物表达偏离角色");
  // A legacy cache left by another tab cannot overwrite the server's reviewed text.
  await multiplePendingPage.evaluate((id) => {
    localStorage.setItem(`combat-designer-design-first-edit:${id}`, "其他标签页的旧改稿");
  }, runId);
  await multiplePendingPage.reload();
  await expect(multiplePendingPage.getByTestId("design-first-review")).toContainText("策划方案已拒绝");
  await expect(multiplePendingPage.getByTestId("design-first-review")).toContainText("Fake Provider 策划方案");
  await expect(multiplePendingPage.getByTestId("design-first-review")).not.toContainText("其他标签页的旧改稿");
  const providerCallsAfterReject = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};
  expect(providerCallsAfterReject.calls).toBe(providerCallsAfterTwoRuns.calls);
  await multiplePendingPage.close();

  const historyPage = await browser.newPage();
  await historyPage.setViewportSize({width: 1440, height: 900});
  await historyPage.goto(`/skills?character_id=${characterId}&view=review&from=studio`);
  await historyPage.getByRole("tab", {name: "方案审核"}).click();
  await expect(historyPage.locator(".combat-designer-shell")).toHaveAttribute("data-module-view", "review");
  const historyPicker = historyPage.getByLabel("选择历史策划方案");
  await expect(historyPicker).toHaveValue(secondRunId, {timeout: 20_000});
  await expect(historyPage.getByTestId("design-first-review")).toContainText("策划方案待审核");
  await historyPicker.selectOption(runId);
  await expect(historyPage.getByTestId("design-first-review")).toContainText("策划方案已拒绝");
  await expect(historyPage.getByTestId("design-first-review")).toContainText("Fake Provider 策划方案");
  await expect(historyPage.getByTestId("design-first-rejection-feedback-readonly")).toContainText("原方案人物表达偏离角色");
  await historyPage.screenshot({path: `${SCREENSHOT_DIR}\\16-rejected-plan-and-feedback-restored.png`, fullPage: true});

  const noFeedbackStart = await request.post(fakeApi("/api/combat-designer/ai/generation-runs"), {
    data: {
      character_id: characterId,
      brief: "无拒绝理由的历史策划。",
      scope: ["all"],
      workflow_mode: "product_workbench_vnext",
      generation_contract: "combat_designer_v6_unified",
      generation_mode: "design_first",
    },
  });
  expect(noFeedbackStart.status(), await noFeedbackStart.text()).toBe(202);
  const noFeedbackRunId = (await noFeedbackStart.json() as {run_id: string}).run_id;
  await expect.poll(async () => {
    const response = await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${noFeedbackRunId}`));
    if (!response.ok()) return "MISSING";
    return (await response.json() as {status: string}).status;
  }, {timeout: 120_000}).toBe("SUCCEEDED");
  const rejectWithoutReason = await request.post(fakeApi(`/api/combat-designer/ai/generation-runs/${noFeedbackRunId}/design-first-review`), {
    data: {action: "reject"},
  });
  expect(rejectWithoutReason.status(), await rejectWithoutReason.text()).toBe(200);
  await historyPage.goto(`/skills?character_id=${characterId}&view=review&from=studio`);
  await historyPage.getByLabel("选择历史策划方案").selectOption(noFeedbackRunId);
  await expect(historyPage.getByTestId("design-first-rejection-feedback-readonly")).toContainText("未填写拒绝反馈");
  const providerCallsAfterHistoryReads = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};
  expect(providerCallsAfterHistoryReads.calls).toBeGreaterThan(providerCallsAfterReject.calls);
  await historyPage.close();

  const wrongRolePage = await browser.newPage();
  await wrongRolePage.goto(`/skills?character_id=char_combat_review_e2e&view=review&from=studio&run_id=${runId}`);
  await expect(wrongRolePage.getByRole("alert").filter({hasText: "链接指定的历史方案属于其他角色"})).toBeVisible();
  await expect(wrongRolePage.getByTestId("design-first-review")).toHaveCount(0);
  await wrongRolePage.close();

  // Without a selected Draft, the leave dialog must offer an explicit and working save-as-new path.
  const unsavedPage = await browser.newPage();
  await unsavedPage.goto(`/skills?character_id=${characterId}&view=review&from=studio&run_id=${secondRunId}`);
  await unsavedPage.getByRole("button", {name: "编辑源码"}).click();
  const pendingText = unsavedPage.getByTestId("design-first-markdown");
  const modified = `${await pendingText.inputValue()}\n离开前保留这段手动调整。`;
  await pendingText.fill(modified);
  await unsavedPage.getByRole("tab", {name: "AI 创作"}).click();
  const dialog = unsavedPage.getByTestId("unsaved-work-dialog");
  const savedResponse = unsavedPage.waitForResponse("**/design-first-review");
  await dialog.getByRole("button", {name: "另存为新草稿并继续"}).click();
  const saved = (await (await savedResponse).json()).authoring_draft;
  expect(saved.draft.design_first_plan.reviewed_markdown).toBe(modified);
  await expect(dialog).toBeHidden();
  await expect(unsavedPage.getByTestId("design-first-start")).toBeVisible();
  expect(new URL(unsavedPage.url()).searchParams.get("draft_id")).toBe(saved.draft_id);
  await unsavedPage.close();
  await deleteDraft(request, saved.draft_id, saved.revision);
});

test("a no-Draft Design-first plan can be saved as a new Draft and reopened after switching works", async ({page, browser, request}) => {
  test.setTimeout(240_000);
  mkdirSync(SCREENSHOT_DIR, {recursive: true});
  const characterId = "char_combat_no_draft_e2e";
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto(`/skills?character_id=${characterId}&view=generation&from=studio`);
  await page.getByRole("tab", {name: "AI 创作"}).click();
  await page.getByLabel("Design-first 创作要求").fill("不建草稿直接生成；确认后另存为独立策划方案。");
  await page.getByTestId("plan-only-options").locator("summary").click();
  const generationRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && new URL(browserRequest.url()).pathname === "/api/combat-designer/ai/generation-runs",
  );
  const generationResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/ai/generation-runs",
  );
  page.once("dialog", async (dialog) => dialog.accept());
  await page.getByTestId("design-first-generate").click();
  const generationRequest = await generationRequestPromise;
  const generationResponse = await generationResponsePromise;
  const requestBody = generationRequest.postDataJSON() as Record<string, unknown>;
  expect(requestBody.authoring_draft_id).toBeUndefined();
  expect(requestBody.authoring_draft_revision).toBeUndefined();
  const runId = (await generationResponse.json() as {run_id: string}).run_id;

  await expect(page.getByTestId("design-first-review")).toContainText("策划方案待审核", {timeout: 120_000});
  await page.reload();
  await expect(page.getByTestId("design-first-review")).toContainText("策划方案待审核");
  const callsBeforeSave = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};

  const proposal = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  const reviewRequest = page.waitForRequest("**/design-first-review");
  await page.getByRole("button", {name: "另存为新草稿"}).click();
  expect((await reviewRequest).postDataJSON().expected_run_revision).toBe(proposal.revision);
  await expect(page.getByTestId("design-first-review")).toContainText("策划方案已确认");
  const listResponse = await request.get(fakeApi("/api/combat-designer/drafts"));
  expect(listResponse.ok()).toBeTruthy();
  const list = await listResponse.json() as {authoring_drafts: Array<{draft_id: string; revision: number; character_id: string; design_content_status: string}>};
  const savedPlanDraft = list.authoring_drafts.find((draft) => draft.character_id === characterId && draft.design_content_status === "PLAN_SAVED");
  expect(savedPlanDraft).toBeDefined();
  if (!savedPlanDraft) throw new Error("Fake Studio did not list the saved Design-first Draft.");
  // The browser must select the returned Draft itself, before a direct link can mask a stale selection.
  await expect.poll(() => new URL(page.url()).searchParams.get("draft_id")).toBe(savedPlanDraft.draft_id);
  expect(new URL(page.url()).searchParams.get("run_id")).toBe(runId);
  const persistedPlanResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${savedPlanDraft!.draft_id}`));
  expect(persistedPlanResponse.ok()).toBeTruthy();
  const persistedPlanDraft = await persistedPlanResponse.json() as {draft: {design_first_plan: {source_run_id: string; original_markdown: string; reviewed_markdown: string}}};
  expect(persistedPlanDraft.draft.design_first_plan.source_run_id).toBe(runId);
  expect(persistedPlanDraft.draft.design_first_plan.original_markdown).toBe(persistedPlanDraft.draft.design_first_plan.reviewed_markdown);
  expect(persistedPlanDraft.draft.design_first_plan.original_markdown).toContain("Fake Provider 策划方案");

  await page.goto(`/skills?character_id=${characterId}&draft_id=${savedPlanDraft.draft_id}&view=overview&from=studio`);
  await expect(page.getByTestId("saved-design-first-plan-preview")).toContainText("Fake Provider 策划方案");
  await page.screenshot({path: `${SCREENSHOT_DIR}\\16-no-draft-plan-saved.png`, fullPage: true});
  await showDrafts(page);
  page.once("dialog", async (dialog) => dialog.accept());
  await page.getByRole("button", {name: "新建空白草稿"}).click();
  await expect(page.getByTestId("authoring-draft-list").getByRole("listitem")).toHaveCount(2);
  const savedPlanItem = page.getByTestId("authoring-draft-list").getByRole("listitem").filter({hasText: "策划方案已保存"});
  await savedPlanItem.getByRole("button").click();
  await expect(page.getByTestId("combat-module-overview")).toContainText("Fake Provider 策划方案");
  await expect(page.getByTestId("combat-module-overview")).toContainText("结构化技能尚未录入");
  const callsAfterDraftSwitch = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};
  expect(callsAfterDraftSwitch.calls).toBe(callsBeforeSave.calls);

  await page.close();
  const reopened = await browser.newPage();
  await reopened.goto(`/skills?character_id=${characterId}&draft_id=${savedPlanDraft.draft_id}&view=overview&from=studio`);
  await expect(reopened.getByTestId("authoring-draft-list").locator('[role="listitem"][data-selected="true"]')).toHaveCount(1, {timeout: 15_000});
  await expect(reopened.getByTestId("saved-design-first-plan-preview")).toBeVisible({timeout: 15_000});
  await expect(reopened.getByTestId("saved-design-first-plan-preview")).toContainText("Fake Provider 策划方案");
  await reopened.screenshot({path: `${SCREENSHOT_DIR}\\17-no-draft-plan-after-reentry.png`, fullPage: true});
  const callsAfterReentry = await (await request.get(fakeApi("/__test__/provider-calls"))).json() as {calls: number};
  expect(callsAfterReentry.calls).toBe(callsBeforeSave.calls);
  await reopened.close();

  const finalListResponse = await request.get(fakeApi("/api/combat-designer/drafts"));
  const finalList = await finalListResponse.json() as {authoring_drafts: Array<{draft_id: string; revision: number; character_id: string}>};
  for (const draft of finalList.authoring_drafts.filter((item) => item.character_id === characterId)) {
    await deleteDraft(request, draft.draft_id, draft.revision);
  }
});
