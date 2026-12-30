import {expect, test} from "@playwright/test";
import type {CombatSkillKitGenerationRunV2} from "../lib/api/types";

const characterId = "char_office_006";
const actionErrorPath = "skills.basic_attack.actions[2].resource_gain.kind_ref";

function failedRun(
  runId: string,
  stage: "skill_mechanics" | "initial_numeric_design" | "numeric_constellations",
  fieldErrors: Array<Record<string, unknown>>,
  details: Record<string, unknown> = {},
  pipelineVersion = 3,
): CombatSkillKitGenerationRunV2 {
  return {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: pipelineVersion,
    workflow_mode: pipelineVersion >= 5 ? "legacy_full" : null,
    run_id: runId,
    character_id: characterId,
    source_fingerprint: "e2e-fingerprint",
    provider: "fake",
    model: "fake-provider",
    status: "FAILED",
    current_stage: stage,
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: stage === "skill_mechanics" ? "FAILED" : "SUCCEEDED",
      initial_numeric_design: stage === "initial_numeric_design" ? "FAILED" : "NOT_STARTED",
      numeric_constellations: stage === "numeric_constellations" ? "FAILED" : "NOT_STARTED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2", core_mechanic: {name: "保留的核心机制"}, resources: [{resource_id: "shard", name: "霜晶", purpose: "支援技能消耗"}]},
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: stage === "skill_mechanics" ? "COMBAT_SKILLKIT_SKILL_IR_INVALID" : "COMBAT_SKILLKIT_NUMERIC_IR_INVALID",
      stage,
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "本次生成提案未通过严格校验；当前已保存草稿保持不变。",
      details: {
        response_contract: stage === "skill_mechanics"
          ? "combat_skillkit_mechanic_intent_ir_v1"
          : pipelineVersion >= 5
            ? "combat_authoring_numeric_proposal_ir_v2"
            : "combat_skillkit_numeric_ir_v2",
        diagnostic_artifact_id: "e2e-artifact",
        diagnostic_artifact_status: "NOT_SAVED",
        automatic_repair_status: "NOT_ATTEMPTED",
        automatic_repair_reason: "AUTO_REPAIR_LIMIT_REACHED",
        field_errors: fieldErrors,
        ...details,
      },
    },
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: pipelineVersion >= 5 ? 6 : 3,
    manual_resume_call_limit: 1,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  } as unknown as CombatSkillKitGenerationRunV2;
}

function skill(name: string, actions: Array<Record<string, unknown>> = []) {
  return {name, description: `${name}效果说明`, input_type: "direct_action", trigger: "满足实际触发条件", role_in_loop: "build", actions, modes: []};
}

function stageBWorkspace(runId: string) {
  const workingProposal = {
    schema_version: "combat_skillkit_skill_ir_v2",
    skills: {
      basic_attack: skill("普通攻击", [
        {kind: "damage", machine_event: "direct_hit", target: "enemy", trigger_text: "命中", detail: "造成伤害", unit: "percent_atk"},
        {kind: "trigger", machine_event: "on_use", target: "self", trigger_text: "技能使用", detail: "记录动作"},
        {kind: "resource_gain", machine_event: "direct_hit", target: "self", trigger_text: "命中后", detail: "获取资源", reference_id: "unknown_resource"},
      ]),
      passive: skill("被动"),
      e: skill("E技能"),
      q: skill("Q技能"),
      support: {name: "", description: "", input_type: null, trigger: "", role_in_loop: null, actions: [], modes: []},
      r: {status: "NO_SKILL", name: null, actions: [], modes: []},
    },
    states: [],
    mechanic_program: {rules: [], feature_bindings: [], capability_gaps: []},
  };
  return {
    schema_version: "combat-skillkit-stage-b-repair/1",
    run_id: runId,
    stage: "skill_mechanics",
    status: "NOT_SAVED",
    run_revision: 2,
    repair_revision: 0,
    source_artifact_id: "e2e-source-artifact",
    source_digest: "source-digest",
    base_digest: "base-digest",
    working_artifact_id: null,
    working_digest: "working-digest",
    base_proposal: structuredClone(workingProposal),
    working_proposal: structuredClone(workingProposal),
    normalization_operations: [],
    diff: [],
    change_history: [],
    validation: {
      status: "FAILED",
      field_errors: [{field_path: actionErrorPath, error_type: "value_error", rule_code: "RESOURCE_REFERENCE_UNRESOLVED", message: "关联资源不存在。"}],
      execution_status: "NOT_RUN",
      feature_coverage_status: "GAP",
      feature_coverage_note: "机制场景尚未运行。",
      feature_binding_review: [],
      capability_gaps: [{gap_id: "gap-trace-required", description: "该机制仍需不同场景中的独立行为轨迹。"}],
    },
    mechanism_execution_status: "NOT_RUN",
  };
}

function stageCWorkspace(runId: string) {
  const constellations = Array.from({length: 6}, (_, index) => ({id: `C${index + 1}`, name: `命座${index + 1}`, effect: index === 5 ? "" : `效果${index + 1}`}));
  const proposal = {
    schema_version: "combat_skillkit_numeric_ir_v2",
    values: {damage_e_main: "120"},
    growth_curve_overrides: [{curve_id: "custom_curve_e_main", target_ids: ["damage_e_main"], anchors: [{level: 6, factor: "1.1"}, {level: 12, factor: "1.2"}, {level: 15, factor: "1.3"}]}],
    constellations,
  };
  return {
    schema_version: "combat-skillkit-stage-c-repair/1",
    run_id: runId,
    stage: "numeric_constellations",
    status: "NOT_SAVED",
    run_revision: 3,
    repair_revision: 0,
    source_artifact_id: "e2e-numeric-artifact",
    source_digest: "numeric-source-digest",
    base_digest: "numeric-base-digest",
    working_artifact_id: null,
    working_digest: "numeric-working-digest",
    base_proposal: structuredClone(proposal),
    working_proposal: structuredClone(proposal),
    targets: [{key: "damage_e_main", field_path: "values.damage_e_main", unit: "percent_atk", purpose: "E 技能主段伤害"}],
    normalization_operations: [],
    diff: [],
    change_history: [],
    validation: {status: "FAILED", field_errors: [{field_path: "constellations[5].effect", error_type: "missing", rule_code: "FIELD_REQUIRED", message: "C6效果缺失。"}], execution_status: "NOT_RUN"},
  };
}

async function routeGenerationRun(page: import("@playwright/test").Page, run: ReturnType<typeof failedRun>) {
  const characterResponse = await page.request.get(`/api/combat-designer/characters/${run.character_id}`);
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json();
  run.source_fingerprint = character.source_fingerprint as string;
  await page.route("**/api/combat-designer/ai/generation-runs/latest?*", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(run),
  }));
  await page.route(`**/api/combat-designer/ai/generation-runs/${run.run_id}`, (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(run),
  }));
}

async function openCombatDesigner(page: import("@playwright/test").Page) {
  await page.goto(`/skills?character_id=${characterId}&view=generation`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  // The generation view now keeps the legacy run inside a disclosure.
  await page.getByText("查看工程化 Run 信息", {exact: true}).click({timeout: 20000});
  await expect(page.getByTestId("combat-generation-run")).toBeVisible({timeout: 20000});
}

test("generation failure summary displays encoded numeric references as readable text", async ({page}) => {
  const run = failedRun("diagnosis-encoded-failure-summary", "skill_mechanics", []);
  run.failure_summary = {
    schema_version: "combat-generation-failure-summary/1",
    status: "FAILED",
    category: "MECHANISM_CONTRACT_INVALID",
    title: "&#x81EA;动修复失败",
    stage: "skill_mechanics",
    stage_label: "&#x6838;心玩法阶段 B",
    reason: "&#x81EA;动修复失败；请查看 &#x52;un ID。",
    progress_text: "&#x81EA;动修复已尝试 1 次。",
    affected_fields: [],
    repair: {status: "FAILED", attempts: 1, remaining_issues: [], text: "&#x81EA;动修复未通过。"},
    impact: {
      candidate_status: "CORE_CONCEPT_ONLY",
      draft_write_status: "NOT_WRITTEN",
      draft_id: null,
      draft_revision: null,
      canon_write_status: "NOT_PUBLISHED",
      last_successful_stage: "core_concept",
      last_successful_stage_label: "&#x6838;心玩法构思",
      not_started_stages: [],
      text: "&#x6838;心玩法构思已保留。",
    },
    next_action: {kind: "EXPLICIT_RESUME", text: "Run 已失败。", provider_call_may_occur: true},
    provider_usage: {calls: 2, transport_attempts: 2, transport_retries: 0, input_tokens: 10, output_tokens: 5, total_tokens: 15, usage_complete: true},
    diagnostics: {
      run_id: run.run_id,
      provider: run.provider,
      model: run.model,
      stage: run.current_stage,
      error_code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      response_contract: "combat_skillkit_mechanic_intent_ir_v1",
      provider_http_status: 200,
      provider_call_status: "RESPONSE_RECEIVED",
      diagnostic_reference: null,
      field_errors: [],
      repair_field_errors: [],
      status_evidence: {source: "DATABASE", confidence: "AUTHORITATIVE"},
      provider_usage: {calls: 2, transport_attempts: 2, transport_retries: 0, input_tokens: 10, output_tokens: 5, total_tokens: 15, usage_complete: true},
      artifact_status: "AVAILABLE",
    },
    copy_text: "&#x81EA;动修复失败 · &#x52;un ID",
  };
  await routeGenerationRun(page, run);
  await openCombatDesigner(page);

  const summary = page.getByTestId("generation-failure-summary");
  await expect(summary).toContainText("自动修复失败");
  await expect(summary).toContainText("核心玩法阶段 B");
  await expect(summary).toContainText("Run ID");
  await expect(summary).not.toContainText(/&#x/);
});

test("groups eleven schema errors and keeps the original field paths in collapsed technical details", async ({page}) => {
  const paths = [
    "character_id", "display_name", "schema_version", "skills", "skills.basic_attack.actions[0]",
    "skills.basic_attack.actions[1]", "skills.passive.actions[0]", "skills.e.actions[0]",
    "skills.q.actions[0]", "states[0]", "constellations[0]",
  ];
  const fields = paths.map((field_path, index) => ({
    field_path,
    error_type: "missing",
    rule_code: "FIELD_REQUIRED",
    automatic_repair: index === 0 ? "NOT_ATTEMPTED" : "ATTEMPTED_FAILED",
  }));
  const run = failedRun("diagnosis-eleven-fields", "skill_mechanics", fields, {
    automatic_repair_status: "FAILED",
    automatic_repair_reason: "PROVIDER_OR_INTERNAL_FAILURE_NOT_REPAIRABLE",
  });
  await routeGenerationRun(page, run);
  await openCombatDesigner(page);

  const center = page.getByTestId("combat-diagnosis-center");
  await page.getByRole("button", {name: /问题诊断与修复/}).click();
  await expect(center).toBeVisible();
  await center.getByRole("button", {name: "疑似生成数据结构不匹配"}).click();
  await expect(center.getByTestId("diagnostic-root-cause-group")).toContainText("关联 11 条字段异常");
  await expect(center.getByTestId("diagnostic-root-cause-group")).toContainText("可能是 AI 输出了其他阶段的数据");
  await expect(center.locator(".combat-diagnosis-group li")).toHaveCount(11);
  await center.locator(".combat-diagnosis-group li button").nth(4).click();
  await expect(center).toContainText("自动纠错已尝试但未通过");
  await expect(center.getByText("skills.basic_attack.actions[0]", {exact: true})).toBeHidden();

  await center.getByRole("button", {name: /普通攻击/}).first().click();
  await center.locator(".combat-diagnosis-technical > summary").click();
  await expect(center.getByText("skills.basic_attack.actions[0]", {exact: true})).toBeVisible();
});

test("system routing errors go to task diagnostics and offer no field repair form", async ({page}) => {
  const run = failedRun("diagnosis-system-route", "skill_mechanics", [], {});
  run.error = {
    code: "COMBAT_SKILLKIT_GENERATION_INTERNAL_ERROR",
    stage: "skill_mechanics",
    reason_code: "STAGED_GENERATION_INTERNAL_ERROR",
    message: "internal failure",
    details: {},
  };
  await routeGenerationRun(page, run);
  await openCombatDesigner(page);
  const center = page.getByTestId("combat-diagnosis-center");
  await page.getByRole("button", {name: /问题诊断与修复/}).click();
  await expect(center).toContainText("系统处理或校验路由发生故障");
  await expect(center.getByRole("button", {name: "AI 生成此技能的修复建议"})).toHaveCount(0);
  await expect(center.getByRole("button", {name: "打开可视化技能修复"})).toHaveCount(0);
  await center.getByRole("button", {name: "定位到问题"}).click();
  await expect(page.locator(".combat-run-technical")).toHaveAttribute("open", "");
});

test("V4 authoring-contract failures open the visual draft editor instead of the V2 repair workspace", async ({page}) => {
  const runId = "diagnosis-authoring-contract";
  const run = failedRun(runId, "skill_mechanics", [{
    field_path: "skills.support.actions[0]",
    error_type: "missing",
    rule_code: "FIELD_REQUIRED",
  }], {
    response_contract: "combat_skillkit_authoring_ir_v1",
    diagnostic_artifact_id: "authoring-response-artifact",
    diagnostic_artifact_status: "AVAILABLE",
  });
  run.pipeline_version = 4;
  run.max_provider_calls = 6;
  const recoveredDraft = {
    draft_id: "authoring-draft-v4",
    revision: 3,
    draft: {
      schema_version: "combat_authoring_draft_v1",
      run_id: runId,
      source_artifact_id: "authoring-response-artifact",
      character_name: "真昼",
      combat_identity: {},
      core_concept: null,
      skills: {support: {name: "接步", description: "支援设计", trigger: "合法切入", actions: ["补充协击动作"]}},
      mechanism_notes: [],
      states: [],
      mechanism_gap: true,
      r_status: "NO_SKILL",
      numeric: null,
      stage_c_proposal: null,
      standard_growth_curve: null,
      skill_growth_curves: {},
    },
    draft_status: "PARTIAL_DRAFT",
    missing_slots: ["basic_attack", "passive", "e", "q"],
    product_status: "NEEDS_AI_COMPLETION",
    mechanism_status: "WITH_GAPS",
    completion_plan: {
      missing_core_concept: false,
      missing_skill_slots: ["basic_attack", "passive", "e", "q"],
      needs_numeric: true,
    },
    validation: {
      contract: "combat_authoring_draft_v1",
      status: "INCOMPLETE",
      revision: 3,
      issues: [{field_path: "skills.support.actions[0]", rule_code: "FIELD_REQUIRED", message: "Support动作尚未恢复。"}],
    },
  };
  const stageBRequests: string[] = [];
  const writeRequests: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes(`/generation-runs/${runId}/stage-b-repair`)) stageBRequests.push(request.method());
    if (request.method() !== "GET" && request.url().includes("/api/combat-designer/ai/generation-runs/")) {
      writeRequests.push(`${request.method()} ${new URL(request.url()).pathname}`);
    }
  });
  await routeGenerationRun(page, run);
  await page.route(`**/api/combat-designer/ai/generation-runs/${runId}/authoring-draft/recover`, async (route) => {
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(recoveredDraft)});
  });
  await page.route(`**/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`, async (route) => {
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(recoveredDraft)});
  });

  await openCombatDesigner(page);
  await page.getByRole("button", {name: /问题诊断与修复/}).click();
  const center = page.getByTestId("combat-diagnosis-center");
  await expect(center).toContainText("当前草稿修订 3 的校验与历史生成任务分开显示。");
  await center.getByRole("button", {name: /本任务修复历史/}).click();
  await expect(center.getByLabel("本任务历史记录")).toContainText("Support 技能");
  await center.getByRole("button", {name: /当前待处理/}).click();
  await expect(center.getByRole("button", {name: "打开可视化创作草稿"})).toBeVisible();
  await center.getByRole("button", {name: "打开可视化创作草稿"}).click();

  const draftEditor = page.getByLabel("可编辑创作草稿");
  const supportActions = draftEditor.getByLabel("Support创作动作");
  await expect(supportActions).toBeFocused();
  await expect(supportActions).toHaveValue("补充协击动作");
  await expect(draftEditor).toContainText("修订 3");
  await expect(draftEditor.getByTestId("current-authoring-validation")).toContainText("当前草稿有 1 项未通过");
  expect(stageBRequests).toEqual([]);
  expect(writeRequests).toEqual([]);
  await expect(draftEditor).toContainText("机制缺口");
});

test("resource references use a Chinese selector, locate the third action, and run strict Stage B revalidation", async ({page}) => {
  const runId = "diagnosis-resource-reference";
  const run = failedRun(runId, "skill_mechanics", [{field_path: actionErrorPath, error_type: "missing", rule_code: "RESOURCE_REFERENCE_UNRESOLVED", automatic_repair: "NOT_ATTEMPTED"}], {
    diagnostic_artifact_id: "resource-artifact",
    diagnostic_artifact_status: "AVAILABLE",
  });
  let workspace: Record<string, unknown> = stageBWorkspace(runId) as unknown as Record<string, unknown>;
  await routeGenerationRun(page, run);
  await page.route(`**/api/combat-designer/ai/generation-runs/${runId}/stage-b-repair**`, async (route) => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (request.method() === "GET") {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
      return;
    }
    if (request.method() === "PUT") {
      const body = request.postDataJSON() as {working_proposal: Record<string, unknown>};
      workspace = {
        ...workspace,
        status: "DRAFT",
        repair_revision: Number(workspace.repair_revision) + 1,
        working_artifact_id: "resource-repair-copy",
        working_proposal: body.working_proposal,
        diff: [{field_path: actionErrorPath, before: "unknown_resource", after: "shard"}],
      };
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
      return;
    }
    await route.continue();
  });
  await page.route(`**/api/combat-designer/ai/generation-runs/${runId}/stage-b-repair/validate`, async (route) => {
    const validation = workspace.validation as Record<string, unknown>;
    workspace = {...workspace, validation: {...validation, status: "STRUCTURE_VALIDATED", field_errors: []}};
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
  });

  await openCombatDesigner(page);
  const center = page.getByTestId("combat-diagnosis-center");
  await page.getByRole("button", {name: /问题诊断与修复/}).click();
  await expect(center).toContainText("普通攻击 · 第 3 个动作 · 资源获取 · 资源类型");
  await center.getByRole("button", {name: /暂时无法验证/}).click();
  await expect(center).toContainText("读取到 1 项机制能力 GAP");
  await center.getByRole("button", {name: /当前待处理/}).click();
  await center.getByRole("button", {name: "定位到问题"}).click();
  const resource = page.locator(`[data-diagnostic-path="${actionErrorPath}"]`);
  await expect(resource).toBeVisible();
  await expect(resource).toHaveValue("unknown_resource");
  await center.getByRole("button", {name: "关闭问题诊断与修复中心"}).click();

  await resource.selectOption("shard");
  await expect(page.getByTestId("stage-b-repair-workspace").getByRole("button", {name: "保存加密修复修订"})).toBeEnabled();
  await page.getByTestId("stage-b-repair-workspace").getByRole("button", {name: "保存加密修复修订"}).click();
  await expect(page.getByTestId("stage-b-repair-workspace")).toContainText("修复内容已保存为新的本机加密修订");
  const validateButton = page.getByTestId("stage-b-repair-workspace").getByRole("button", {name: "离线重新校验"});
  await expect(validateButton).toBeEnabled();
  const validationRequest = page.waitForRequest((request) => request.method() === "POST" && request.url().endsWith("/stage-b-repair/validate"), {timeout: 5000});
  await validateButton.click();
  await validationRequest;
  await expect(page.getByTestId("stage-b-repair-workspace")).toContainText("离线结构校验通过");
  await expect(page.getByTestId("stage-b-repair-workspace")).toContainText("GAP");
  await expect(page.getByTestId("stage-b-repair-workspace").locator("textarea.combat-structured-editor")).toHaveCount(0);
});

test("C6 repair uses visual fields and revalidates without a JSON editor", async ({page}) => {
  const runId = "diagnosis-c6-effect";
  const run = failedRun(runId, "numeric_constellations", [{field_path: "constellations[5].effect", error_type: "missing", rule_code: "FIELD_REQUIRED", automatic_repair: "NOT_ATTEMPTED"}], {
    diagnostic_artifact_id: "numeric-artifact",
    diagnostic_artifact_status: "AVAILABLE",
  });
  let workspace: Record<string, unknown> = stageCWorkspace(runId) as unknown as Record<string, unknown>;
  await routeGenerationRun(page, run);
  await page.route(`**/api/combat-designer/ai/generation-runs/${runId}/stage-c-repair**`, async (route) => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (request.method() === "GET") {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
      return;
    }
    if (request.method() === "PUT") {
      const body = request.postDataJSON() as {working_proposal: Record<string, unknown>};
      workspace = {...workspace, status: "DRAFT", repair_revision: Number(workspace.repair_revision) + 1, working_artifact_id: "c6-repair-copy", working_proposal: body.working_proposal, diff: [{field_path: "constellations[5].effect", before: "", after: "C6修复效果"}]};
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
      return;
    }
    await route.continue();
  });
  await page.route(`**/api/combat-designer/ai/generation-runs/${runId}/stage-c-repair/validate`, async (route) => {
    const validation = workspace.validation as Record<string, unknown>;
    workspace = {...workspace, validation: {...validation, status: "STRUCTURE_VALIDATED", field_errors: []}};
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
  });

  await openCombatDesigner(page);
  const center = page.getByTestId("combat-diagnosis-center");
  await page.getByRole("button", {name: /问题诊断与修复/}).click();
  await expect(center).toContainText("C6 命座");
  await center.getByRole("button", {name: "打开数值与命座修复"}).click();
  const workspaceView = page.getByTestId("stage-c-repair-workspace");
  await expect(workspaceView.getByLabel("C6命座效果")).toBeVisible();
  await expect(workspaceView.getByLabel("Stage C 六命座 JSON")).toHaveCount(0);
  await workspaceView.getByLabel("C6命座效果").fill("C6修复效果");
  await workspaceView.getByRole("button", {name: "保存加密数值修订"}).click();
  await expect(workspaceView).toContainText("数值修复已保存为独立加密修订");
  await workspaceView.getByRole("button", {name: "离线重新校验"}).click();
  await expect(workspaceView).toContainText("数值目标与六命座校验通过");
  await expect(workspaceView).toContainText("确定性编译尚未运行");
});

test("integrated numeric failures do not offer the legacy numeric replay workspace", async ({page}) => {
  const run = failedRun(
    "integrated-numeric-no-legacy-replay",
    "numeric_constellations",
    [{field_path: "values.target_id", error_type: "missing", rule_code: "FIELD_REQUIRED"}],
    {
      diagnostic_artifact_id: "integrated-numeric-artifact",
      diagnostic_artifact_status: "AVAILABLE",
    },
    5,
  );
  await routeGenerationRun(page, run);
  await openCombatDesigner(page);

  const runPanel = page.getByTestId("combat-generation-run");
  await expect(runPanel).toContainText("部分成果可查看，后续阶段未完成");
  const technicalDetails = runPanel.locator("details.combat-run-technical");
  await technicalDetails.locator(":scope > summary").click();
  await expect(runPanel.getByRole("button", {name: "离线重放此阶段（不调用模型）"})).toHaveCount(0);
  await expect(runPanel.getByRole("button", {name: "检查并人工补充数值与命座"})).toHaveCount(0);
  await expect(runPanel).toContainText("当前没有兼容的离线重放或人工修复入口");
});
