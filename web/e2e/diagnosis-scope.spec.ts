import {expect, test, type APIRequestContext, type Page} from "@playwright/test";

const api = "http://127.0.0.1:18501";

async function openDraftDiagnostics(page: Page, request: APIRequestContext, confirmedPlan = true) {
  // The draft belongs to its saved design. The more recent failed V6 task
  // opens the drawer but cannot grant permission to repair that draft.
  const fixture = await (await request.get(api + "/__test__/mechanic-recovery/fixture")).json();
  const draftPath = "/api/combat-designer/authoring-drafts/" + fixture.draft_id;
  const runs = "/api/combat-designer/ai/generation-runs";
  const draft = await (await request.get(api + draftPath)).json();
  const source = draft.linked_generation_run;
  const run = {
    ...source, run_id: confirmedPlan ? "diagnosis-failed-runtime" : source.run_id,
    pipeline_version: 6, generation_contract: "combat_designer_v6_unified", generation_mode: "runtime",
    workflow_mode: "product_workbench_vnext", max_provider_calls: 6, manual_resume_call_limit: 1,
    status: "FAILED", persisted_status: "FAILED", effective_status: "FAILED",
    current_stage: "numeric_constellations", stage_status: {skill_mechanics: "SUCCEEDED", numeric_constellations: "FAILED"},
    input_authoring_draft: {draft_id: draft.draft_id, revision: draft.revision},
    error: {code: "COMBAT_SKILLKIT_NUMERIC_IR_INVALID", stage: "numeric_constellations",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID", message: "历史数值校验失败。", details: {}},
    failure_summary: null, resume_available: false,
  };
  if (confirmedPlan) {
    Object.assign(source, {
      pipeline_version: 6, generation_contract: "combat_designer_v6_unified", generation_mode: "design_first",
      workflow_mode: "product_workbench_vnext", current_stage: "human_review",
      max_provider_calls: 1, manual_resume_call_limit: 0,
      status: "SUCCEEDED", persisted_status: "SUCCEEDED", effective_status: "SUCCEEDED",
      stage_status: {skill_mechanics: "SUCCEEDED", human_review: "CONFIRMED"},
      audits: [{stage: "design_first_review", outcome: "CONFIRMED", draft_id: draft.draft_id}],
      skill_proposal: {design_status: "CONFIRMED", engineering_status: "NOT_ENGINEERED", reviewed_markdown: "合成草稿"},
      input_authoring_draft: {draft_id: draft.draft_id, revision: draft.revision},
      failure_summary: null, error: null, resume_available: false,
    });
    draft.draft.design_first_plan = {
      schema_version: "combat_design_first_saved_plan_v1", source_run_id: source.run_id, source_fingerprint: source.source_fingerprint,
      draft_revision: draft.revision, engineering_status: "NOT_ENGINEERED", saved_at: draft.updated_at,
      original_markdown: "合成草稿", reviewed_markdown: "合成草稿",
    };
  } else {
    // A runtime-only draft never acquired a confirmed design-first source.
    draft.linked_generation_run = run;
  }
  const slots = ["basic_attack", "passive", "e", "q", "support", "r"];
  const fields = [
    ...slots.map(slot => "skills." + slot), "core_concept", "numeric.values", "numeric.growth",
    ...Array.from({length: 6}, (_, index) => `numeric.constellations[${index}]`),
  ];
  draft.validation.issues = fields.map(field_path => ({field_path, rule_code: "FIELD_REQUIRED", message: "该项内容尚未填写。"}));
  draft.draft.skills = {};
  draft.draft.core_concept = null;
  draft.missing_slots = slots;
  draft.completion_plan.missing_skill_slots = slots;
  draft.completion_plan.missing_core_concept = true;
  draft.mechanic_recovery_sources = [];
  const writes: Array<{path: string; body: unknown}> = [];
  const fillPath = draftPath + "/fill-from-ai";
  await page.route("**/api/settings/llm", route => route.fulfill({json: {
    schema_version: "web-llm-provider-settings/0.1", configuration_source: "user_settings",
    configuration_status: "ready", provider: run.provider, model: run.model,
    base_url: api, api_key_configured: true, api_key_masked: "••••••••",
    credential_source: "user_settings", providers: [], error_code: null,
  }}));
  await page.route("**/api/combat-designer/**", route => {
    const call = route.request();
    const path = new URL(call.url()).pathname;
    if (call.method() !== "GET") {
      writes.push({path, body: call.postDataJSON()});
      if (path === fillPath && call.method() === "POST") {
        return route.fulfill({json: {draft, status: "UNCHANGED", filled: [], skipped: ["沙盒中没有可直接填入的记录。"]}});
      }
      return route.abort();
    }
    const sourcePath = runs + "/" + source.run_id;
    if (path === draftPath || path === sourcePath + "/authoring-draft") return route.fulfill({json: draft});
    if (path === sourcePath) return route.fulfill({json: draft.linked_generation_run});
    if (path === sourcePath + "/authoring-draft/review-repair") return route.fulfill({json: null});
    if (path === runs + "/latest" || path === runs + "/" + run.run_id) return route.fulfill({json: run});
    return route.continue();
  });
  await page.goto("/skills?" + new URLSearchParams({
    character_id: fixture.character_id, draft_id: draft.draft_id, run_id: run.run_id,
    view: "repair", focus: "skills.basic_attack",
  }));
  const center = page.getByTestId("combat-diagnosis-center");
  await expect(center.getByRole("button", {name: /当前待处理\s*15/})).toBeVisible({timeout: 30_000});
  await expect(center).not.toContainText("疑似生成数据结构不匹配");
  await expect(center).not.toContainText("AI 生成此技能的修复建议");
  return {center, writes, fillPath, revision: draft.revision};
}

for (const current of [true, false]) {
  test(`the drawer submits ${current ? "only Q without a design source" : "all issues"} directly using saved results`, async ({page, request}) => {
    test.setTimeout(90_000);
    const {center, writes, fillPath, revision} = await openDraftDiagnostics(page, request, !current);
    await center.getByRole("button", {name: /Q 技能.*未填写/}).click();
    const toolbar = center.getByTestId("draft-ai-fill");
    await expect(toolbar).toContainText("Q 技能");
    await expect(toolbar).toContainText("0 次模型调用");
    await toolbar.getByRole("button", {name: current ? "AI 一键修复当前问题" : "AI 一键修复全部可修项"}).click();
    await expect(toolbar.getByRole("status")).toContainText("沙盒中没有可直接填入的记录。");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page.getByTestId("problem-more-repair")).not.toHaveAttribute("open", "");
    expect(writes).toEqual([{path: fillPath, body: {
      expected_revision: revision, scope: current ? "current" : "all", confirmed_fill: true,
      ...(current ? {issue_scope: {field_path: "skills.q", rule_code: "FIELD_REQUIRED"}} : {}),
    }}]);
  });
}

test("a local fill conflict keeps its cause and never starts a paid fallback", async ({page, request}) => {
  test.setTimeout(90_000);
  const {center, writes, fillPath} = await openDraftDiagnostics(page, request);
  const reason = "角色来源已变化，未使用旧的 AI 记录。";
  await page.route("**" + fillPath, route => {
    writes.push({path: fillPath, body: route.request().postDataJSON()});
    return route.fulfill({status: 409, json: {error: {
      code: "CONFLICT", message: reason, stage: "authoring", retryable: false, details: {}, audit: null,
    }}});
  });
  const toolbar = center.getByTestId("draft-ai-fill");
  const fill = toolbar.getByRole("button", {name: "AI 一键修复全部可修项"});
  await fill.click();
  await expect(toolbar.getByRole("alert")).toContainText(reason);
  await expect(fill).toBeEnabled();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(writes.map(call => call.path)).toEqual([fillPath]);
});

test("draft diagnostics open the selected skill and batch scopes without sending a request", async ({page, request}) => {
  test.setTimeout(90_000);
  const {center, writes} = await openDraftDiagnostics(page, request);
  await center.getByRole("button", {name: /Q 技能.*未填写/}).click();
  const details = center.getByLabel("当前问题详情");
  await expect(details).toContainText("当前草稿校验");
  await expect(details).not.toContainText("生成提案诊断");
  await details.getByRole("button", {name: "查看其他修复方式（可能计费）"}).click();
  await expect(center).not.toBeVisible();
  const panel = page.getByTestId("combat-problem-view");
  const single = panel.getByRole("button", {name: "AI 修复当前问题"});
  await expect(single).toBeFocused();
  await expect(panel.getByTestId("combat-current-draft-problem-group")).toContainText("Q 技能");
  await expect(page.getByText(/已发起用户授权的局部修复请求/)).toHaveCount(0);
  const dialog = page.getByRole("dialog", {name: "确认修复范围"});
  await expect(dialog).not.toBeVisible();
  await single.click();
  await expect(dialog).toContainText("Q 技能");
  await expect(dialog).not.toContainText("R 技能");
  await expect(dialog).toContainText("仅当前问题");
  await expect(dialog).toContainText("最多 1 次模型调用");
  await expect(dialog).toContainText("不生成其他技能、核心玩法或数值");
  await expect(dialog).not.toContainText(/关联数值|完整待审候选|全部可修项|最多 6 次/);
  await dialog.getByRole("button", {name: "取消"}).click();
  await panel.getByRole("button", {name: "AI 修复全部可修项"}).click();
  await expect(dialog).toContainText("Q 技能");
  await expect(dialog).toContainText("R 技能");
  await dialog.getByRole("button", {name: "取消"}).click();
  expect(writes).toEqual([]);
});

test("an unconfirmed source never expands a single missing skill into a full generation", async ({page, request}) => {
  test.setTimeout(90_000);
  const {center, writes} = await openDraftDiagnostics(page, request, false);
  await center.getByRole("button", {name: /Q 技能.*未填写/}).click();
  await center.getByRole("button", {name: "查看其他修复方式（可能计费）"}).click();
  await expect(center).not.toBeVisible();
  const panel = page.getByTestId("combat-problem-view");
  await expect(panel.getByTestId("combat-current-draft-problem-group")).toContainText("Q 技能");
  await expect(panel).toContainText("这份草稿没有绑定已确认的策划来源，无法安全提交单项修复。");
  await expect(panel.getByRole("button", {name: "AI 修复全部可修项"})).toBeEnabled();
  await expect(panel.getByRole("button", {name: "AI 修复当前问题"})).toBeDisabled();
  await expect(page.getByRole("dialog", {name: "确认修复范围"})).not.toBeVisible();
  expect(writes).toEqual([]);
});

test("manual diagnosis navigation targets the selected R skill without a model request", async ({page, request}) => {
  test.setTimeout(90_000);
  const {center, writes} = await openDraftDiagnostics(page, request);
  await center.getByRole("button", {name: /R 技能.*未填写/}).click();
  await center.getByRole("button", {name: "定位到问题"}).click();
  await expect(center).not.toBeVisible();
  await expect(page).toHaveURL(url => url.searchParams.get("view") === "skill_editor"
    && url.searchParams.get("skill") === "sk-r" && url.searchParams.get("focus") === "skills.r");
  await expect(page.getByRole("textbox", {name: "R创作名称", exact: true})).toBeVisible();
  expect(writes).toEqual([]);
});
