import {expect, test, type APIRequestContext, type Locator, type Page} from "@playwright/test";

import type {CombatAuthoringReviewRepairPreview, CombatDesignerFailureSummary, CombatDesignerGenerationRun} from "../lib/api/combat-designer-types";

const api = "http://127.0.0.1:18501";
const generationPath = "/api/combat-designer/ai/generation-runs";
const firstIssue = {field_path: "skills.basic_attack", rule_code: "TYPED_MECHANIC_SOURCE_MISSING", message: "普攻缺少结构化机制来源。"};
const otherIssue = {field_path: "skills.passive", rule_code: "TYPED_MECHANIC_SOURCE_MISSING", message: "被动缺少结构化机制来源。"};

type Scenario = "saved" | "pending" | "candidate" | "missingCore" | "offlineReplay" | "legacy";

function failedNumericRun(source: CombatDesignerGenerationRun, draftId: string, revision: number) {
  const id = "offline-failed-numeric";
  const stage = "numeric_constellations";
  const code = "COMBAT_SKILLKIT_NUMERIC_IR_INVALID";
  const reason = "STAGE_RESPONSE_SCHEMA_INVALID";
  const usage = {calls: 3, transport_attempts: 3, transport_retries: 0, input_tokens: 15, output_tokens: 6, total_tokens: 21, usage_complete: true};
  const summary: CombatDesignerFailureSummary = {
    schema_version: "combat-generation-failure-summary/1", status: "FAILED", category: "OUTPUT_SCHEMA_INVALID",
    title: "成长数据未通过校验", stage, stage_label: "数值及命座", reason: "可从已有锚点恢复成长表。",
    progress_text: "已保留原始响应。", affected_fields: [],
    repair: {status: "NOT_ATTEMPTED", attempts: 0, remaining_issues: [], text: "尚未修复。"},
    impact: {
      candidate_status: "SKILL_CANDIDATE_AVAILABLE", draft_write_status: "NOT_WRITTEN", draft_id: draftId,
      draft_revision: revision, canon_write_status: "NOT_PUBLISHED", last_successful_stage: "skill_mechanics",
      last_successful_stage_label: "技能机制", not_started_stages: [], text: "草稿未修改。",
    },
    next_action: {kind: "OFFLINE_REPLAY", provider_call_may_occur: false, text: "复用已有结果"},
    provider_usage: usage, copy_text: "成长数据未通过校验",
    diagnostics: {
      run_id: id, provider: source.provider, model: source.model, stage, error_code: code, reason_code: reason,
      response_contract: null, provider_http_status: 200, provider_call_status: "RESPONSE_RECEIVED",
      diagnostic_reference: null, field_errors: [], repair_field_errors: [], status_evidence: {},
      provider_usage: usage, artifact_status: "AVAILABLE",
    },
  };
  return {
    ...source, run_id: id, generation_mode: "runtime", max_provider_calls: 6, manual_resume_call_limit: 1,
    status: "FAILED", effective_status: "FAILED", persisted_status: "FAILED", current_stage: stage,
    input_authoring_draft: {draft_id: draftId, revision}, audits: [], skill_proposal: null,
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED", numeric_constellations: "FAILED"},
    failure_summary: summary, error: {code, stage, reason_code: reason, message: summary.reason, details: {
      integrated_replay_ready: true, integrated_replay_growth_count: 7, integrated_replay_restored_count: 12,
    }},
  };
}

async function expandMoreRepair(panel: Locator) {
  const more = panel.getByTestId("problem-more-repair");
  const toggle = more.locator("summary").first();
  await expect(toggle).toContainText("更多修复方式");
  if (!(await more.evaluate(node => (node as HTMLDetailsElement).open))) await toggle.click();
  await expect(more).toHaveJSProperty("open", true);
}

async function openRepairPage(
  page: Page,
  request: APIRequestContext,
  scenario: Scenario = "saved",
  fill?: "FILLED" | "UNCHANGED",
) {
  // Use the project's synthetic role. Only the browser sees the design-first
  // association and preview. No test writes to the shared draft or a provider.
  const fixture = await (await request.get(api + "/__test__/mechanic-recovery/fixture")).json();
  const draftPath = "/api/combat-designer/authoring-drafts/" + fixture.draft_id;
  const fillPath = draftPath + "/fill-from-ai";
  const runPath = generationPath + "/" + fixture.run_id;
  const repairPath = runPath + "/authoring-draft/review-repair";
  const original = await (await request.get(api + draftPath)).json();
  const draft = structuredClone(original);
  const run = Object.assign(draft.linked_generation_run, {
    pipeline_version: 6, generation_contract: "combat_designer_v6_unified", generation_mode: "design_first",
    workflow_mode: "product_workbench_vnext", current_stage: "human_review",
    max_provider_calls: 1, manual_resume_call_limit: 0,
    status: "SUCCEEDED", effective_status: "SUCCEEDED", persisted_status: "SUCCEEDED",
    stage_status: {skill_mechanics: "SUCCEEDED", human_review: "CONFIRMED"},
    audits: [{stage: "design_first_review", outcome: "CONFIRMED", draft_id: draft.draft_id}],
    skill_proposal: {design_status: "CONFIRMED", engineering_status: "NOT_ENGINEERED", reviewed_markdown: "合成草稿"},
    input_authoring_draft: {draft_id: draft.draft_id, revision: draft.revision},
    failure_summary: null, error: null, resume_available: false,
  });
  draft.draft.design_first_plan = {
    schema_version: "combat_design_first_saved_plan_v1", source_run_id: run.run_id, source_fingerprint: run.source_fingerprint,
    draft_revision: draft.revision, engineering_status: "NOT_ENGINEERED", saved_at: draft.updated_at,
    original_markdown: "合成草稿", reviewed_markdown: "合成草稿",
  };
  draft.validation.issues = [firstIssue, otherIssue];
  draft.mechanic_recovery_sources = draft.mechanic_recovery_sources.filter(
    (source: {source_id: string}) => draft.validation.issues.some(
      (issue: {field_path: string}) => issue.field_path === source.source_id,
    ),
  );
  draft.completion_plan.needs_constellations = false;
  draft.completion_plan.needs_numeric = false;
  draft.completion_plan.needs_numeric_values = false;
  if (scenario === "missingCore") {
    draft.draft.core_concept = null;
    draft.draft.skills = {};
    draft.completion_plan.missing_core_concept = true;
    draft.missing_slots = ["basic_attack", "passive", "e", "q", "support"];
    draft.completion_plan.missing_skill_slots = draft.missing_slots;
    draft.mechanic_recovery_sources = [];
    draft.validation.issues = [
      {field_path: "skills.basic_attack", rule_code: "FIELD_REQUIRED", message: "普通攻击尚未设计。"},
      {field_path: "core_concept", rule_code: "FIELD_REQUIRED", message: "核心玩法尚未保存。"},
    ];
  }
  const ready: CombatAuthoringReviewRepairPreview = {
    schema_version: "combat-authoring-review-repair/1.0", repair_id: "offline-repair",
    draft_id: draft.draft_id, expected_revision: draft.revision, status: "READY", max_steps: 8,
    steps: [], remaining_issues: draft.validation.issues, runtime_gaps: [],
    unchanged: {skills: 6, values: 0, constellations: 0}, can_apply: false, stop_reason: null,
  };
  const completed: CombatAuthoringReviewRepairPreview = {
    ...ready, status: "COMPLETED", can_apply: true, remaining_issues: [],
    steps: [{status: "SUCCEEDED", kind: "mechanics", summary: "结构化机制修复", changes: ["普通攻击动作已补齐"]}],
  };
  const stepPath = repairPath + "/" + ready.repair_id + "/step";
  // The failed task and the current draft share an identity, but the later
  // draft must never be overwritten by a replay of the older numeric stage.
  const failed = scenario === "offlineReplay" ? failedNumericRun(run, draft.draft_id, draft.revision - 1) : null;
  const replayPath = failed ? generationPath + "/" + failed.run_id + "/replay-stage" : null;
  let preview: CombatAuthoringReviewRepairPreview | null = scenario === "pending" ? completed : null;
  const candidateId = "offline-pending-v6";
  const candidate = scenario === "candidate" ? {
    ...run, run_id: candidateId, generation_mode: "runtime", max_provider_calls: 6, manual_resume_call_limit: 1,
    stage_status: {skill_mechanics: "SUCCEEDED"}, audits: [], skill_proposal: {skills: draft.draft.skills},
    final_kit: (await (await request.get(api + "/api/combat-designer/characters/" + fixture.character_id)).json()).kit,
  } : null;
  const writes: Array<{path: string; body: Record<string, unknown>}> = [];
  let finishFill!: () => void;
  const pendingFill = new Promise<void>(resolve => {finishFill = resolve;});
  let concurrentProposal = false;
  await page.route("**/api/settings/llm", route => route.fulfill({json: fill ? {
    schema_version: "web-llm-provider-settings/0.1", configuration_source: "unconfigured",
    configuration_status: "needs_configuration", provider: null, model: null,
    base_url: null, api_key_configured: false, api_key_masked: null,
    credential_source: "missing", error_code: null, providers: [],
  } : {
    schema_version: "web-llm-provider-settings/0.1", configuration_source: "user_settings",
    configuration_status: "ready", provider: run.provider, model: run.model,
    base_url: api, api_key_configured: true, api_key_masked: "••••••••",
    credential_source: "user_settings", error_code: null, providers: [],
  }}));
  await page.route("**/api/combat-designer/**", async route => {
    const call = route.request();
    const path = new URL(call.url()).pathname;
    if (call.method() === "GET") {
      if (path === draftPath || path === runPath + "/authoring-draft") {
        return route.fulfill({json: concurrentProposal ? {...draft, finalization_blockers: [{
          rule_code: "PROPOSAL_REVIEW_REQUIRED", field_path: "review.pending_proposals",
          step: "skills", proposal_kind: "skill", compatibility_status: "CURRENT", message: "已有技能提案。",
        }]} : draft});
      }
      if (path === runPath) return route.fulfill({json: run});
      if (failed && path === generationPath + "/" + failed.run_id) return route.fulfill({json: failed});
      if (path === generationPath + "/" + candidateId) return route.fulfill({json: candidate});
      if (path === generationPath + "/latest") {
        // Candidate discovery is scoped to runtime generations. The confirmed
        // design plan remains available via the linked Draft source.
        const candidateLookup = new URL(call.url()).searchParams.has("generation_contract");
        return route.fulfill({json: failed ?? (candidateLookup ? candidate : run)});
      }
      if (path === repairPath) return route.fulfill({json: preview});
      return route.continue();
    }
    writes.push({path, body: call.postDataJSON()});
    if (call.method() !== "POST") return route.abort();
    if (fill && path === fillPath) {
      // Hold the response while a second click is attempted. All changes are
      // local to this page's mocked Draft, including subsequent GET requests.
      await pendingFill;
      if (fill === "FILLED") {
        draft.revision = original.revision + 1;
        draft.validation.revision = draft.revision;
        draft.validation.issues = [otherIssue];
        draft.mechanic_recovery_sources = draft.mechanic_recovery_sources.filter(
          (source: {source_id: string}) => source.source_id === otherIssue.field_path,
        );
      }
      return route.fulfill({json: {
        draft, status: fill,
        filled: fill === "FILLED" ? ["从已有候选补齐普通攻击"] : [],
        skipped: fill === "UNCHANGED" || call.postDataJSON().scope === "all"
          ? ["被动缺少可复用的来源"] : [],
      }});
    }
    // Stop at the request boundary. This test needs neither a model nor a
    // persisted candidate to distinguish a scoped bridge from a full Run.
    if (path === generationPath || path === replayPath) return route.fulfill({status: 409, json: {
      error: {code: "CONFLICT", message: "隔离校验已拦截提交，未运行模型。", retryable: false},
    }});
    if (path === repairPath) {
      preview = scenario === "legacy" ? ready : {...ready, issue_scope: call.postDataJSON().issue_scope};
    } else if (path === stepPath) preview = {...completed, issue_scope: preview?.issue_scope};
    else return route.abort();
    return route.fulfill({json: preview});
  });

  const url = "/skills?character_id=" + fixture.character_id + "&draft_id=" + draft.draft_id +
    "&view=repair&focus=" + firstIssue.field_path + (failed ? "&run_id=" + failed.run_id : "");
  await page.goto(url);
  const panel = page.getByTestId("combat-problem-view");
  await expect(panel).toBeVisible({timeout: 30_000});
  await expect(panel.getByTestId("combat-current-draft-problem-group")).toContainText(/普攻|普通攻击/);
  if (!fill) await expandMoreRepair(panel);
  return {panel, writes, repairPath, stepPath, draftPath, original, replayPath, fillPath, finishFill,
    addProposal: () => {concurrentProposal = true;}};
}

for (const scope of ["current", "all"] as const) {
  test(`one click fills ${scope} from existing AI work without a configured provider`, async ({page, request}) => {
    test.setTimeout(90_000);
    if (scope === "all") await page.setViewportSize({width: 390, height: 910});
    const {panel, writes, fillPath, original, finishFill} = await openRepairPage(page, request, "saved", "FILLED");
    const toolbar = panel.getByTestId("draft-ai-fill");
    await expect(toolbar).toContainText("0 次模型调用");
    const current = toolbar.getByRole("button", {name: "AI 一键修复当前问题"});
    const all = toolbar.getByRole("button", {name: "AI 一键修复全部可修项"});
    await expect(current).toBeEnabled();
    await expect(all).toBeEnabled();
    const launch = scope === "current" ? current : all;
    const body = {
      expected_revision: original.revision, scope, confirmed_fill: true,
      ...(scope === "current" ? {issue_scope: {field_path: firstIssue.field_path, rule_code: firstIssue.rule_code}} : {}),
    };
    try {
      await launch.click();
      await expect(page.getByRole("dialog", {name: "确认修复范围"})).toHaveCount(0);
      await expect.poll(() => writes).toEqual([{path: fillPath, body}]);
      await expect(current).toBeDisabled();
      await expect(all).toBeDisabled();
      await launch.evaluate(node => (node as HTMLButtonElement).click());
    } finally {
      finishFill();
    }
    const result = toolbar.getByRole("status");
    await expect(result).toContainText(`已填入草稿 · 第 ${original.revision + 1} 版`);
    await expect(result.getByText("从已有候选补齐普通攻击", {exact: true})).toBeVisible();
    if (scope === "all") {
      await expect(result).toContainText("跳过 1 项");
      await expect(result.getByText("被动缺少可复用的来源", {exact: true})).toBeVisible();
    }
    await expect(panel.getByTestId("combat-current-draft-problem-group")).toContainText("被动");
    expect(writes).toEqual([{path: fillPath, body}]);
    await page.reload();
    await expect(panel.getByTestId("combat-current-draft-problem-group")).toContainText("被动");
    expect(writes).toEqual([{path: fillPath, body}]);
  });
}

for (const scenario of ["pending", "candidate"] as const) {
  test(`existing ${scenario} does not block a free fill when nothing can be reused`, async ({page, request}) => {
    test.setTimeout(90_000);
    const {panel, writes, fillPath, original, finishFill} = await openRepairPage(page, request, scenario, "UNCHANGED");
    const toolbar = panel.getByTestId("draft-ai-fill");
    const all = toolbar.getByRole("button", {name: "AI 一键修复全部可修项"});
    await expect(all).toBeEnabled();
    finishFill();
    await all.click();
    const result = toolbar.getByRole("status");
    await expect(result).toContainText(`草稿未变化 · 第 ${original.revision} 版`);
    await expect(result.getByText("被动缺少可复用的来源", {exact: true})).toBeVisible();
    await expect(panel.getByTestId("combat-current-draft-problem-group")).toContainText(/普攻|普通攻击/);
    expect(writes).toEqual([{
      path: fillPath, body: {expected_revision: original.revision, scope: "all", confirmed_fill: true},
    }]);
  });
}

test("a server that did not echo the selected scope cannot start a paid batch step", async ({page, request}) => {
  test.setTimeout(90_000);
  const {panel, writes, repairPath} = await openRepairPage(page, request, "legacy");
  await panel.getByRole("button", {name: "AI 修复当前问题"}).click();
  await page.getByRole("dialog", {name: "确认修复范围"}).getByRole("button", {name: "确认修复"}).click();
  await expect(panel.getByText(/服务返回的修复范围与确认内容不一致/)).toBeVisible();
  expect(writes.map(call => call.path)).toEqual([repairPath]);
});

test("confirmation rechecks pending proposals even without a revision change", async ({page, request}) => {
  test.setTimeout(90_000);
  const {panel, writes, addProposal} = await openRepairPage(page, request, "missingCore");
  await panel.getByRole("button", {name: "AI 修复全部可修项"}).click();
  const dialog = page.getByRole("dialog", {name: "确认修复范围"});
  await expect(dialog).toBeVisible();
  addProposal();
  await dialog.getByRole("button", {name: "确认修复"}).click();
  await expect(panel.getByRole("button", {name: "查看待审建议 · 不耗额度"})).toBeVisible();
  expect(writes).toEqual([]);
});

for (const single of [true, false]) {
  test(single ? "repair one saved issue after explicit confirmation" : "repair all eligible issues on a narrow screen", async ({page, request}) => {
    test.setTimeout(90_000);
    await page.setViewportSize({width: single ? 1440 : 390, height: 910});
    const {panel, writes, repairPath, stepPath, draftPath, original} = await openRepairPage(page, request);
    const launch = panel.getByRole("button", {name: single ? "AI 修复当前问题" : "AI 修复全部可修项"});
    const dialog = page.getByRole("dialog", {name: "确认修复范围"});
    await expect(launch).toBeEnabled();
    await launch.click();
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText(/普攻|普通攻击/);
    if (single) await expect(dialog).not.toContainText("被动");
    else await expect(dialog).toContainText("被动");
    await expect(dialog).toContainText(single ? "最多 1 次模型调用" : "最多 8 次模型调用");
    expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    await dialog.getByRole("button", {name: /取消/}).click();
    await expect(dialog).not.toBeVisible();
    expect(writes).toEqual([]);

    await launch.click();
    await dialog.getByRole("button", {name: "确认修复"}).click();
    await expect(panel.getByText("普通攻击动作已补齐", {exact: true})).toBeVisible();
    expect(writes.map(call => call.path)).toEqual([repairPath, stepPath]);
    expect(writes[0].body).toMatchObject({
      authorized_provider_call: true, expected_revision: original.revision, expected_draft_id: original.draft_id,
    });
    if (single) expect(writes[0].body.issue_scope).toEqual({field_path: firstIssue.field_path, rule_code: firstIssue.rule_code});
    else expect(writes[0].body).not.toHaveProperty("issue_scope");
    expect(writes[1].body).toMatchObject({expected_revision: original.revision, expected_step: 0});
    expect((await (await request.get(api + draftPath)).json()).draft).toEqual(original.draft);
  });
}

for (const single of [true, false]) {
  test(single ? "missing concept requests only one skill without running kit generation" : "repair all requests one draft-bound full candidate", async ({page, request}) => {
    test.setTimeout(90_000);
    const {panel, writes, original, repairPath, stepPath} = await openRepairPage(page, request, "missingCore");
    const action = panel.getByRole("button", {name: single ? "AI 修复当前问题" : "AI 修复全部可修项"});
    await expect(action).toBeEnabled();
    await action.click();
    const dialog = page.getByRole("dialog", {name: "确认修复范围"});
    await expect(dialog).toContainText(/普攻|普通攻击/);
    if (single) {
      await expect(dialog).toContainText("最多 1 次模型调用");
      await expect(dialog).toContainText("不生成其他技能");
      expect(writes).toEqual([]);
      await dialog.getByRole("button", {name: "确认修复"}).click();
      await expect(panel.getByText("普通攻击动作已补齐", {exact: true})).toBeVisible();
      expect(writes.map(call => call.path)).toEqual([repairPath, stepPath]);
      expect(writes[0].body).toMatchObject({
        authorized_provider_call: true, expected_draft_id: original.draft_id, expected_revision: original.revision,
        issue_scope: {field_path: "skills.basic_attack", rule_code: "FIELD_REQUIRED"},
      });
      expect(writes[0].body).not.toHaveProperty("allow_contract_self_heal");
      return;
    }
    await expect(dialog).toContainText(/最多.{0,12}6.{0,5}次/);
    expect(writes).toEqual([]);
    const submitted = page.waitForResponse(response => new URL(response.url()).pathname === generationPath && response.request().method() === "POST");
    await dialog.getByRole("button", {name: "确认修复"}).click();
    await submitted;
    expect(writes.map(call => call.path)).toEqual([generationPath]);
    expect(writes[0].body).toMatchObject({
      character_id: original.character_id,
      authoring_draft_id: original.draft_id,
      authoring_draft_revision: original.revision,
      generation_contract: "combat_designer_v6_unified",
      workflow_mode: "product_workbench_vnext",
      scope: ["all"],
    });
    expect(writes[0].body).not.toHaveProperty("authoring_bridge");
    expect(writes[0].body.brief).toContain("合成草稿");
  });
}

test("an existing review preview can be reopened without another repair request", async ({page, request}) => {
  test.setTimeout(90_000);
  const {panel, writes} = await openRepairPage(page, request, "pending");
  await expect(panel.getByText("普通攻击动作已补齐", {exact: true})).toBeVisible();
  await expect(panel.getByRole("button", {name: "AI 修复全部可修项"})).toHaveCount(0);
  await page.reload();
  await expandMoreRepair(panel);
  await expect(panel.getByText("普通攻击动作已补齐", {exact: true})).toBeVisible();
  expect(writes).toEqual([]);
});

test("a pending V6 candidate opens for review instead of requesting another generation", async ({page, request}) => {
  test.setTimeout(90_000);
  const {panel, writes} = await openRepairPage(page, request, "candidate");
  const review = panel.getByRole("button", {name: "审核已有候选 · 不耗额度"});
  await expect(review).toBeEnabled();
  await expect(panel.getByRole("button", {name: /AI 修复当前问题|AI 修复全部可修项/})).toHaveCount(0);
  await review.click();
  await expect(page).toHaveURL(/view=review/);
  expect(writes).toEqual([]);
});

test("offline numeric replay of an older revision requires explicit approval of growth anchors", async ({page, request}) => {
  test.setTimeout(90_000);
  const {panel, writes, replayPath, original} = await openRepairPage(page, request, "offlineReplay");
  await expect(page.getByRole("button", {name: "关闭问题诊断与修复中心"})).toHaveCount(0);
  const replay = panel.getByRole("button", {name: /离线修复第.*版任务/});
  await expect(replay).toBeEnabled();
  await expect(replay).toContainText(String(original.revision - 1));
  const confirmations: string[] = [];
  page.on("dialog", async dialog => {
    confirmations.push(dialog.message());
    if (confirmations.length === 2) await dialog.accept();
    else await dialog.dismiss();
  });
  await replay.click();
  expect(confirmations).toEqual([expect.stringContaining("1、6、12、15")]);
  expect(confirmations[0]).toContain("不覆盖当前草稿");
  expect(confirmations[0]).toContain("不调用模型");
  expect(writes).toEqual([]);
  const submitted = page.waitForResponse(response => new URL(response.url()).pathname === replayPath && response.request().method() === "POST");
  await replay.click();
  await submitted;
  expect(confirmations).toHaveLength(2);
  expect(confirmations[1]).toBe(confirmations[0]);
  expect(writes).toEqual([{path: replayPath, body: {stage: "numeric_constellations", rebuild_growth_from_anchors: true}}]);
});
