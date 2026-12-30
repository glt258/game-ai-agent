import {existsSync, mkdirSync, mkdtempSync, readFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {expect, test, type Page} from "@playwright/test";

const FAKE_API = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const RAW_REPLAY_PATH = process.env.V6_DESIGN_FIRST_RAW_REPLAY;
const CHARACTER_ID = "char_office_006";
const SOURCE_RUN_ID = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
const RUN_ID = "ffffffffffffffffffffffffffffffff";
const SCREENSHOT_DIR = process.env.COMBAT_E2E_SCREENSHOT_DIR
  ?? mkdtempSync(join(tmpdir(), "game-ai-agent-combat-design-first-"));

async function capture(page: Page, filename: string) {
  mkdirSync(SCREENSHOT_DIR, {recursive: true});
  await page.screenshot({path: join(SCREENSHOT_DIR, filename)});
}

function fakeApi(path: string): string {
  return `${FAKE_API}${path}`;
}

test.skip(!RAW_REPLAY_PATH || !existsSync(RAW_REPLAY_PATH), "Set V6_DESIGN_FIRST_RAW_REPLAY to run the optional historical replay case.");

test("Studio Design-first displays, edits and reviews the exact saved Markdown", async ({page, request}) => {
  test.setTimeout(120_000);
  const originalMarkdown = readFileSync(RAW_REPLAY_PATH!, "utf8");
  const brief = "离线回放 Draft：用于检查 Design-first 展示和显式审核。";
  const createdResponse = await request.post(fakeApi("/api/combat-designer/authoring-drafts"), {
    data: {character_id: CHARACTER_ID, creative_brief: brief},
  });
  expect(createdResponse.ok()).toBeTruthy();
  const created = await createdResponse.json() as {draft_id: string; revision: number};
  const draftUrl = fakeApi(`/api/combat-designer/authoring-drafts/${created.draft_id}`);
  const initialDraft = await (await request.get(draftUrl)).json() as Record<string, unknown>;
  const initialDraftBody = initialDraft.draft as Record<string, unknown>;

  const characterResponse = await request.get(fakeApi(`/api/combat-designer/characters/${CHARACTER_ID}`));
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json() as {source_fingerprint: string};
  const settingsResponse = await request.get(fakeApi("/api/combat-designer/provider-budget"));
  expect(settingsResponse.ok()).toBeTruthy();
  const settings = await settingsResponse.json() as {provider: string; model: string};

  const sourceRun: Record<string, unknown> = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 6,
    revision: 1,
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "design_first",
    workflow_mode: "product_workbench_vnext",
    input_authoring_draft: {draft_id: created.draft_id, revision: created.revision},
    authoring_bridge: null,
    run_id: SOURCE_RUN_ID,
    character_id: CHARACTER_ID,
    brief,
    source_fingerprint: character.source_fingerprint,
    provider: settings.provider,
    model: settings.model,
    status: "FAILED",
    current_stage: "skill_mechanics",
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "FAILED"},
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2", thesis: "被复用的 Stage A"},
    skill_proposal: null,
    numeric_proposal: null,
    integrated_numeric_design: null,
    final_kit: null,
    generation_base_kit: null,
    error: null,
    audits: [],
    provider_transport_budget: {used: 2, limit: 6, blocked: 0, retries: 0, legacy_detail_complete: true},
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 2,
    manual_resume_call_limit: 0,
    created_at: "2026-11-24T00:00:00+00:00",
    updated_at: "2026-11-24T00:00:00+00:00",
  };

  let completedRun: Record<string, unknown> = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 6,
    revision: 1,
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "design_first",
    workflow_mode: "product_workbench_vnext",
    input_authoring_draft: {draft_id: created.draft_id, revision: created.revision},
    authoring_bridge: null,
    run_id: RUN_ID,
    character_id: CHARACTER_ID,
    brief,
    source_fingerprint: character.source_fingerprint,
    provider: settings.provider,
    model: settings.model,
    status: "SUCCEEDED",
    current_stage: "human_review",
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: "SUCCEEDED",
      human_review: "REVIEW_REQUIRED",
      numeric_constellations: "NOT_STARTED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2", thesis: "离线回放用核心玩法"},
    skill_proposal: {
      format: "text/markdown",
      body: originalMarkdown,
      design_status: "PENDING_REVIEW",
      engineering_status: "NOT_ENGINEERED",
      runtime_validation: "NOT_RUN",
      source_stage_a_run_id: RUN_ID,
    },
    numeric_proposal: null,
    integrated_numeric_design: null,
    final_kit: null,
    generation_base_kit: null,
    error: null,
    audits: [],
    provider_transport_budget: {used: 1, limit: 6, blocked: 0, retries: 0, legacy_detail_complete: true},
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 1,
    manual_resume_call_limit: 0,
    created_at: "2026-11-24T00:00:00+00:00",
    updated_at: "2026-11-24T00:00:00+00:00",
  };
  let reviewRequestBody: Record<string, unknown> | null = null;

  await page.route("**/api/combat-designer/ai/generation-runs", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const body = route.request().postDataJSON() as Record<string, unknown>;
    expect(body.generation_mode).toBe("design_first");
    expect(body.generation_contract).toBe("combat_designer_v6_unified");
    expect(body.authoring_draft_id).toBe(created.draft_id);
    expect(body.reuse_core_from_run_id).toBe(SOURCE_RUN_ID);
    await route.fulfill({status: 202, json: completedRun});
  });
  await page.route("**/api/combat-designer/ai/generation-runs/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/history") && route.request().method() === "GET") {
      await route.fulfill({json: {
        schema_version: "combat-design-first-history/1.0", character_id: CHARACTER_ID,
        runs: [{run_id: SOURCE_RUN_ID, created_at: sourceRun.created_at, status: "FAILED", brief,
          core_summary: "被复用的 Stage A", stage_a_ready: true, source_fingerprint: character.source_fingerprint,
          provider: settings.provider, model: settings.model, source_draft_id: created.draft_id,
          source_draft_revision: created.revision}],
      }});
      return;
    }
    if (url.pathname.endsWith(`/${RUN_ID}/design-first-review`)
      && route.request().method() === "POST") {
      reviewRequestBody = route.request().postDataJSON() as Record<string, unknown>;
      const reviewBody = String(reviewRequestBody.markdown);
      const draft = structuredClone(initialDraft);
      const draftContent = draft.draft as Record<string, unknown>;
      draftContent.design_first_plan = {
        schema_version: "combat_design_first_saved_plan_v1", source_run_id: RUN_ID,
        source_fingerprint: character.source_fingerprint, original_markdown: originalMarkdown,
        reviewed_markdown: reviewBody, saved_at: "2026-11-24T00:00:00+00:00",
        engineering_status: "NOT_ENGINEERED", draft_revision: 2,
      };
      draft.revision = 2;
      const proposal = completedRun.skill_proposal as Record<string, unknown>;
      completedRun = {
        ...completedRun,
        revision: 2,
        stage_status: {...completedRun.stage_status as Record<string, unknown>, human_review: "CONFIRMED"},
        skill_proposal: {
          ...proposal,
          design_status: "CONFIRMED",
          engineering_status: "NOT_ENGINEERED",
          reviewed_markdown: reviewBody,
        },
      };
      await route.fulfill({json: {generation_run: completedRun, authoring_draft: draft}});
      return;
    }
    if (url.pathname.endsWith(`/${SOURCE_RUN_ID}`) && route.request().method() === "GET") {
      await route.fulfill({json: sourceRun});
      return;
    }
    if (url.pathname.endsWith(`/${RUN_ID}`) && route.request().method() === "GET") {
      await route.fulfill({json: completedRun});
      return;
    }
    await route.continue();
  });

  const writes: string[] = [];
  page.on("request", (browserRequest) => {
    const url = new URL(browserRequest.url());
    if (browserRequest.method() !== "GET" && url.pathname.startsWith("/api/combat-designer/")) {
      writes.push(`${browserRequest.method()} ${url.pathname}`);
    }
  });

  await page.goto(`/skills?character_id=${CHARACTER_ID}&draft_id=${created.draft_id}&view=generation&from=studio&intent=redesign_skills`);
  await expect(page.getByTestId("skill-redesign-intent")).toBeVisible({timeout: 30000});
  await page.getByTestId("plan-only-options").locator("summary").click();
  await expect(page.getByTestId("design-first-generate")).toBeEnabled({timeout: 30000});
  expect(writes).toEqual([]);
  await page.getByLabel("选择历史核心玩法").selectOption(SOURCE_RUN_ID);
  const draftBeforeGeneration = await (await request.get(draftUrl)).json() as Record<string, unknown>;
  expect(draftBeforeGeneration.revision).toBe(created.revision);

  let confirmationText = "";
  page.on("dialog", async (dialog) => {
    confirmationText = dialog.message();
    await dialog.accept();
  });
  const designRunRequest = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"),
    {timeout: 8000},
  );
  await page.getByTestId("design-first-generate").click();
  try {
    await designRunRequest;
  } catch (error) {
    const failure = await page.locator(".combat-feedback-error").allTextContents();
    throw new Error(`No Design-first POST was sent. UI feedback: ${failure.join(" ") || "none"}`, {cause: error});
  }
  expect(confirmationText).toContain("最多 1 次 Provider 请求");

  await expect(page.getByTestId("design-first-review")).toBeVisible({timeout: 30000});
  await page.getByRole("button", {name: "编辑源码"}).click();
  const editor = page.getByTestId("design-first-markdown");
  await expect(editor).toHaveValue(originalMarkdown, {timeout: 30000});
  const rejectionFeedback = page.getByTestId("design-first-rejection-feedback");
  await expect(rejectionFeedback).toBeVisible();
  await rejectionFeedback.fill("本方案的人物表达和命名需要调整。");
  await expect(page.getByTestId("design-first-review")).toContainText("不代表 Runtime 已验证");
  expect(writes).toEqual(["POST /api/combat-designer/ai/generation-runs"]);

  const draftBeforeAcceptance = await (await request.get(draftUrl)).json() as Record<string, unknown>;
  expect(draftBeforeAcceptance.revision).toBe(created.revision);
  expect((draftBeforeAcceptance.draft as Record<string, unknown>).creative_brief).toBe(brief);

  const editedMarkdown = `${originalMarkdown}\n\n## 策划人工修订\n\n保留这条编辑内容。\n`;
  await editor.fill(editedMarkdown);
  const reviewRequest = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith(`/api/combat-designer/ai/generation-runs/${RUN_ID}/design-first-review`),
  );
  await page.getByRole("button", {name: "保存到当前草稿"}).click();
  await reviewRequest;

  expect(reviewRequestBody).toMatchObject({
    action: "accept",
    draft_id: created.draft_id,
    expected_revision: created.revision,
    markdown: editedMarkdown,
  });
  expect(reviewRequestBody).not.toHaveProperty("feedback");
  await expect(page.getByTestId("design-first-review")).toContainText("策划方案已确认");
  await expect(page.getByTestId("design-first-review")).toContainText("未编译或验证 Runtime");
  expect(writes).toEqual([
    "POST /api/combat-designer/ai/generation-runs",
    `POST /api/combat-designer/ai/generation-runs/${RUN_ID}/design-first-review`,
  ]);
  expect(writes.some((entry) => entry.includes("/authoring-drafts") || entry.includes("/compile"))).toBe(false);
});
