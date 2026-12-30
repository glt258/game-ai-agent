import {mkdirSync} from "node:fs";
import {dirname, resolve} from "node:path";
import {expect, test} from "@playwright/test";
import type {
  CombatSkillKitGenerationRunV2,
  CombatSkillKitStageBRepairWorkspace,
} from "../lib/api/types";

const characterId = "char_office_006";

function evidenceScreenshot(filename: string): string {
  const defaultDirectory = resolve(process.cwd(), "../artifacts/combat-designer-ui-redesign");
  const outputPath = resolve(process.env.COMBAT_DESIGNER_EVIDENCE_DIR ?? defaultDirectory, filename);
  mkdirSync(dirname(outputPath), {recursive: true});
  return outputPath;
}

function failedRun() {
  return {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 3,
    run_id: "stage-b-repair-e2e",
    character_id: characterId,
    source_fingerprint: "source-fingerprint",
    provider: "deepseek",
    model: "deepseek-flash",
    status: "FAILED",
    current_stage: "skill_mechanics",
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "FAILED", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"},
    core_proposal: {
      schema_version: "combat_skillkit_concept_ir_v2",
      resources: [{resource_id: "clips", name: "片段", purpose: "测试引用"}],
    },
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "Stage B 结构校验失败。",
      details: {diagnostic_artifact_id: "encrypted-source", diagnostic_artifact_status: "AVAILABLE", field_paths: ["skills.support", "mechanic_program.feature_bindings"]},
    },
    audits: [],
    cancel_requested: false,
    resume_available: true,
    resume_count: 0,
    max_provider_calls: 3,
    manual_resume_call_limit: 1,
    created_at: "2026-10-26T10:00:00+00:00",
    updated_at: "2026-10-26T10:01:00+00:00",
  };
}

function repairWorkspace(): CombatSkillKitStageBRepairWorkspace {
  const baseProposal = {
    schema_version: "combat_skillkit_skill_ir_v2",
    skills: {
      basic_attack: {status: "DEFINED", name: "采样", actions: [{kind: "damage", machine_event: "direct_hit"}]},
      passive: {status: "DEFINED", name: "错拍"},
      e: {status: "DEFINED", name: "录入"},
      q: {status: "DEFINED", name: "重录"},
      support: {status: "DEFINED", name: null, description: "", input_type: null, trigger: "", role_in_loop: null, actions: [], modes: []},
      r: {status: "NO_SKILL"},
    },
    states: [{state_id: "clip_window", name: "片段窗口", purpose: "保留采样", lifecycle: "event_bound", expires_on: "target_invalidated"}],
    mechanic_program: {
      rules: [{rule_id: "record_clip", event_type: "direct_hit", conditions: [{condition_id: "hit_target", expression: {operator: "event_type", expected_event_type: "direct_hit"}}], operations: [{operation_id: "gain_clip", operation: "state_increment", state_id: "clip_window", amount_parameter_id: "one_clip"}]}],
      feature_bindings: [
        {feature_id: "state_lifecycle", rule_id: "record_clip", operation_ids: ["gain_clip"], acceptance_expectation_ids: []},
        {feature_id: "explicit_reaction", rule_id: "record_clip", operation_ids: ["gain_clip"], acceptance_expectation_ids: []},
      ],
      capability_gaps: [],
    },
  };
  return {
    schema_version: "combat-skillkit-stage-b-repair/1",
    run_id: "stage-b-repair-e2e",
    stage: "skill_mechanics",
    status: "NOT_SAVED",
    run_revision: 5,
    repair_revision: 0,
    source_artifact_id: "encrypted-source",
    source_digest: "source-digest",
    base_digest: "base-digest",
    working_artifact_id: null,
    working_digest: "working-digest",
    base_proposal: baseProposal as Record<string, unknown>,
    working_proposal: baseProposal as Record<string, unknown>,
    normalization_operations: [{rule: "SAFE_FIELD_NORMALIZATION", source_path: "mechanic_program.rules"}],
    diff: [],
    change_history: [],
    validation: {status: "FAILED", field_errors: [{field_path: "skills.support.actions", error_type: "value_error", rule_code: "SUPPORT_MECHANIC_REQUIRED", message: "已声明的 Support 缺少动作或模式。"}], execution_status: "NOT_RUN", feature_coverage_status: "GAP", feature_coverage_note: "无不同的实际轨迹。", feature_binding_review: [], capability_gaps: []},
    mechanism_execution_status: "NOT_RUN",
  };
}

test("failed Stage B can be edited, validated offline, and applied without starting Stage C", async ({page}) => {
  const characterResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  const character = await characterResponse.json() as {source_fingerprint: string};
  const run = {...failedRun(), source_fingerprint: character.source_fingerprint} as CombatSkillKitGenerationRunV2;
  let workspace = repairWorkspace();
  let providerRequestCount = 0;
  let canonWriteCount = 0;

  await page.route(/\/combat-designer\/ai\/generation-runs\/latest(?:\?.*)?$/, async (route) => {
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(run)});
  });
  await page.route("**/api/combat-designer/ai/generation-runs", async (route) => {
    if (route.request().method() === "POST") {
      providerRequestCount += 1;
      await route.fulfill({status: 500, contentType: "application/json", body: JSON.stringify({error: {code: "UNEXPECTED_PROVIDER_REQUEST", message: "must not generate"}})});
      return;
    }
    await route.continue();
  });
  await page.route("**/api/combat-designer/ai/generation-runs/stage-b-repair-e2e/stage-b-repair", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
      return;
    }
    if (route.request().method() === "PUT") {
      const request = route.request().postDataJSON() as {working_proposal: Record<string, unknown>};
      workspace = {
        ...workspace,
        status: "DRAFT",
        run_revision: 6,
        repair_revision: 1,
        working_artifact_id: "encrypted-human-revision",
        working_proposal: request.working_proposal,
        working_digest: "repaired-digest",
        diff: [{field_path: "skills.support.name", before: null, after: "接步"}],
        change_history: [{revision: 1, source: "HUMAN_EDIT", changed_paths: ["skills.support.name"]}],
        validation: {status: "STRUCTURE_VALIDATED", field_errors: [], execution_status: "NOT_RUN", feature_coverage_status: "GAP", feature_coverage_note: "实际轨迹尚未运行。", feature_binding_review: [], capability_gaps: []},
      };
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
      return;
    }
    await route.continue();
  });
  await page.route("**/api/combat-designer/ai/generation-runs/stage-b-repair-e2e/stage-b-repair/validate", async (route) => {
    workspace = {...workspace, validation: {...workspace.validation, status: "STRUCTURE_VALIDATED"}};
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
  });
  await page.route("**/api/combat-designer/ai/generation-runs/stage-b-repair-e2e/stage-b-repair/apply", async (route) => {
    const applied = {
      ...run,
      status: "FAILED",
      current_stage: "numeric_constellations",
      stage_status: {...run.stage_status, skill_mechanics: "SUCCEEDED", numeric_constellations: "NOT_STARTED"},
      skill_proposal: workspace.working_proposal,
      error: {...run.error, stage: "numeric_constellations", code: "COMBAT_SKILLKIT_OFFLINE_REPAIR_APPLIED", message: "Stage B 已人工修复。"},
      resume_available: true,
    };
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(applied)});
  });
  await page.route("**/api/combat-designer/drafts/**", async (route) => {
    if (["PUT", "POST", "DELETE"].includes(route.request().method())) canonWriteCount += 1;
    await route.continue();
  });

  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  const runPanel = page.getByTestId("combat-generation-run");
  await expect(runPanel).toContainText("技能机制展开");
  await runPanel.locator(".combat-run-technical > summary").click();
  await page.getByRole("button", {name: "检查并人工修复 Stage B"}).click();
  const editor = page.getByTestId("stage-b-repair-workspace");
  await expect(editor).toBeVisible();
  await expect(editor).toContainText("Support 已声明，但还没有可执行动作或模式");
  await editor.getByText("查看开发者机制关联详情").click();
  await expect(editor).toContainText("事件轨迹证据");

  await editor.getByLabel("技能名称").fill("接步");
  await editor.getByLabel("动作输入方式").selectOption("support_switch");
  await editor.getByLabel("循环职责").selectOption("support");
  await editor.getByLabel("触发条件").fill("合法支援切换入场");
  await editor.getByLabel("技能描述").fill("合法支援切入后为队友建立协击机会。");
  await editor.getByRole("button", {name: "添加动作"}).click();
  const action = editor.locator(".combat-repair-action");
  await action.getByLabel("动作效果").selectOption("team_followup");
  await action.getByLabel("触发时机").selectOption("legal_support_switch");
  await action.getByLabel("动作触发条件").fill("合法支援切入");
  await action.getByLabel("效果说明").fill("生成一次协击资格");
  await expect(editor.locator(".combat-repair-binding")).toHaveCount(0);

  await editor.getByRole("button", {name: "保存加密修复修订"}).click();
  await expect(editor).toContainText("修复内容已保存为新的本机加密修订");
  await editor.getByRole("button", {name: "离线重新校验"}).click();
  await expect(editor).toContainText("Feature 覆盖：GAP");
  await editor.getByRole("checkbox", {name: /我已检查差异/}).check();
  await editor.getByRole("button", {name: "确认应用 Stage B 修复"}).click();

  await expect(page.getByText("Stage B 人工修复已应用；Stage C 尚未开始。继续 Stage C 需要单独授权。", {exact: true})).toBeVisible();
  await expect(page.getByRole("button", {name: "授权并继续 Stage C"})).toBeVisible();
  expect(providerRequestCount).toBe(0);
  expect(canonWriteCount).toBe(0);
});

test("the latest real encrypted failed Stage B opens in the workbench without applying edits", async ({page}) => {
  await page.setViewportSize({width: 1440, height: 1000});
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.method() !== "GET" && request.url().includes("/api/combat-designer/")) {
      const path = `${request.method()} ${new URL(request.url()).pathname}`;
      writes.push(path);
    }
  });
  const latestResponse = await page.request.get(`/api/combat-designer/ai/generation-runs/latest?character_id=${characterId}`);
  expect(latestResponse.ok()).toBeTruthy();
  const latest = await latestResponse.json() as {run_id: string; status: string; current_stage: string};
  expect(latest).toMatchObject({status: "FAILED", current_stage: "skill_mechanics"});
  const latestRunResponse = await page.request.get(`/api/combat-designer/ai/generation-runs/${latest.run_id}`);
  expect(latestRunResponse.ok()).toBeTruthy();
  const latestRun = await latestRunResponse.json() as CombatSkillKitGenerationRunV2;
  expect([undefined, null, "legacy_full"]).toContain(latestRun.workflow_mode);
  expect(latestRun.error?.details.diagnostic_artifact_status).toBe("AVAILABLE");
  const authoringResponse = await page.request.get(`/api/combat-designer/ai/generation-runs/${latest.run_id}/authoring-draft`);
  expect(authoringResponse.ok()).toBeTruthy();
  const authoring = await authoringResponse.json() as {
    revision: number;
    draft_status: string;
    product_status: string;
    validation: {status: string};
    completion_plan: {missing_skill_slots: string[]};
    draft: {
      skills: Record<string, unknown>;
      numeric: {constellations: Array<{id: string}>; values: Array<{level_values: string[]}>} | null;
    };
  };
  expect(authoring).toMatchObject({revision: 10, draft_status: "COMPLETE_DRAFT", product_status: "COMPLETE_DRAFT"});
  expect(authoring.validation.status).toBe("PASSED");
  expect(authoring.completion_plan.missing_skill_slots).toEqual([]);
  expect(["basic_attack", "passive", "e", "q", "support"].every((slot) => Boolean(authoring.draft.skills[slot]))).toBe(true);
  expect(authoring.draft.numeric?.constellations.map((item) => item.id)).toEqual(["C1", "C2", "C3", "C4", "C5", "C6"]);
  expect(authoring.draft.numeric?.values).toHaveLength(37);
  expect(authoring.draft.numeric?.values.filter((item) => item.level_values.length === 15)).toHaveLength(7);

  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  const panel = page.getByTestId("combat-generation-run");
  await expect(panel.getByTestId("current-draft-validation-state")).toContainText("当前 Authoring Draft 修订 10 已通过当前创作契约校验");
  await expect(panel.locator(".combat-generation-stages li").filter({hasText: "技能机制展开"})).toContainText("历史失败 · 当前草稿已通过");
  await panel.locator(".combat-run-technical > summary").click();
  await expect(panel.locator(".combat-generation-run-heading > div > strong")).toContainText("技能机制展开");
  await expect(panel.locator(".combat-generation-error > p")).toContainText("未通过严格校验");

  await page.getByRole("button", {name: /问题诊断与修复/}).click();
  const diagnosisCenter = page.getByTestId("combat-diagnosis-center");
  await expect(diagnosisCenter).toBeVisible();
  await expect(diagnosisCenter).toContainText("当前待处理");
  await expect(diagnosisCenter).toContainText("本任务修复历史 15");
  await expect(diagnosisCenter).toContainText("当前草稿没有待修复的结构问题。历史失败记录可在“本任务修复历史”中查看。");
  await diagnosisCenter.getByRole("button", {name: /本任务修复历史/}).click();
  const history = diagnosisCenter.getByLabel("本任务历史记录");
  await expect(history.locator("li")).not.toHaveCount(0);
  await history.getByRole("button").first().click();
  await expect(diagnosisCenter.locator(".combat-diagnosis-title-row h3")).toBeVisible();
  const technicalDetails = diagnosisCenter.locator(".combat-diagnosis-technical");
  await technicalDetails.locator(":scope > summary").press("Enter");
  await expect(technicalDetails).toContainText("combat_skillkit_authoring_ir_v1");
  await page.screenshot({path: evidenceScreenshot("mahiru-diagnosis-history.png"), fullPage: true});
  await diagnosisCenter.getByRole("button", {name: "关闭问题诊断与修复中心"}).click();
  const authoringContainer = panel.locator(".combat-authoring-container");
  if (!(await authoringContainer.evaluate((element) => (element as HTMLDetailsElement).open))) {
    await authoringContainer.locator(":scope > summary").press("Enter");
  }

  const draftEditor = page.getByLabel("可编辑创作草稿");
  await expect(draftEditor).toBeVisible();
  await expect(draftEditor).toContainText("修订 10");
  await expect(draftEditor.getByTestId("current-authoring-validation")).toContainText("当前草稿字段完整");
  await expect(draftEditor.getByTestId("combat-authoring-semantic-review-note")).toBeVisible();
  const currentTask = page.locator(".combat-current-task");
  await expect(currentTask).toContainText("设计已齐，可审核定稿");
  await expect(currentTask).not.toContainText("0/5");

  await draftEditor.locator('[data-product-step="skills"]').click();
  for (const slot of ["basic_attack", "passive", "e", "q", "support"]) {
    await expect(draftEditor.locator(`.combat-authoring-skill-card[data-diagnostic-slot="${slot}"]`)).toHaveAttribute("data-status", "complete");
  }
  await page.screenshot({path: evidenceScreenshot("mahiru-restored-skills.png"), fullPage: true});

  await draftEditor.locator('[data-product-step="constellations"]').click();
  await expect(draftEditor.getByLabel("六命座设计").locator(".combat-constellation-card")).toHaveCount(6);
  await page.screenshot({path: evidenceScreenshot("mahiru-constellations.png"), fullPage: true});

  await draftEditor.locator('[data-product-step="numbers"]').click();
  await expect(draftEditor.getByLabel("技能与命座数值设计").locator(".combat-numeric-card")).toHaveCount(37);
  await expect(draftEditor.getByLabel("技能与命座数值设计")).toContainText("等级 1–15");
  await page.screenshot({path: evidenceScreenshot("mahiru-numbers.png"), fullPage: true});

  await draftEditor.locator('[data-product-step="review"]').click();
  const review = page.getByLabel("完整角色设计审核");
  await expect(review).toBeVisible();
  await expect(review).toContainText("普通攻击");
  await expect(review).toContainText("六命座");
  await expect(review).toContainText("关键数值与成长");
  await expect(review.getByRole("button", {name: "确认创作定稿"})).toBeEnabled();
  await page.screenshot({path: evidenceScreenshot("mahiru-review-ready.png"), fullPage: true});

  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  const restoredGeneration = page.getByTestId("combat-generation-run");
  await expect(restoredGeneration.getByTestId("current-draft-validation-state")).toContainText("修订 10 已通过当前创作契约校验");
  const restoredAuthoring = page.locator(".combat-authoring-container");
  if (!(await restoredAuthoring.evaluate((element) => (element as HTMLDetailsElement).open))) {
    await restoredAuthoring.locator(":scope > summary").press("Enter");
  }
  await expect(restoredAuthoring.locator(".combat-authoring-revision")).toHaveText("修订 10");
  const restoredDraftEditor = page.getByLabel("可编辑创作草稿");
  await expect(restoredDraftEditor).toBeVisible();
  await restoredDraftEditor.locator('[data-product-step="review"]').click();
  await expect(restoredAuthoring.getByLabel("完整角色设计审核").getByRole("button", {name: "确认创作定稿"})).toBeEnabled();
  expect(writes).toEqual([]);
});

