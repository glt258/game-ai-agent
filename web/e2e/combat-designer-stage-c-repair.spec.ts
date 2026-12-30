import {expect, test} from "@playwright/test";
import type {
  CombatSkillKitGenerationRunV2,
  CombatSkillKitStageCRepairWorkspace,
} from "../lib/api/types";

const characterId = "char_office_006";

function failedNumericRun(sourceFingerprint: string): CombatSkillKitGenerationRunV2 {
  return {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 3,
    run_id: "stage-c-repair-e2e",
    character_id: characterId,
    source_fingerprint: sourceFingerprint,
    provider: "deepseek",
    model: "deepseek-flash",
    status: "FAILED",
    current_stage: "numeric_constellations",
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED", numeric_constellations: "FAILED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"},
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2"},
    skill_proposal: {schema_version: "combat_skillkit_skill_ir_v2"},
    numeric_proposal: null,
    final_kit: null,
    error: {code: "COMBAT_SKILLKIT_NUMERIC_IR_INVALID", stage: "numeric_constellations", reason_code: "NUMERIC_IR_TARGET_INVALID", message: "有数值目标待补充。", details: {diagnostic_artifact_id: "encrypted-stage-c", diagnostic_artifact_status: "AVAILABLE", field_paths: ["values.damage_e_main_0"]}},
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

function numericWorkspace(): CombatSkillKitStageCRepairWorkspace {
  const proposal = {
    schema_version: "combat_skillkit_numeric_ir_v2",
    values: {},
    growth_curve_overrides: [],
    constellations: Array.from({length: 6}, (_, index) => ({id: `C${index + 1}`, name: `命座${index + 1}`, effect: `待人工检查的结构化效果 ${index + 1}`, modifiers: []})),
  } as Record<string, unknown>;
  return {
    schema_version: "combat-skillkit-stage-c-repair/1",
    run_id: "stage-c-repair-e2e",
    stage: "numeric_constellations",
    status: "NOT_SAVED",
    run_revision: 5,
    repair_revision: 0,
    source_artifact_id: "encrypted-stage-c",
    source_digest: "stage-c-source-digest",
    base_digest: "stage-c-base-digest",
    working_artifact_id: null,
    working_digest: "stage-c-working-digest",
    base_proposal: proposal,
    working_proposal: proposal,
    targets: [{key: "damage_e_main_0", field_path: "skills.e.effects[0].amount", unit: "percent_atk", purpose: "E 技能主伤害"}],
    normalization_operations: [],
    diff: [],
    change_history: [],
    validation: {status: "FAILED", field_errors: [{field_path: "values.damage_e_main_0", error_type: "missing", rule_code: "NUMERIC_VALUE_MISSING", message: "缺少 E 技能主伤害数值。"}], execution_status: "NOT_RUN"},
  };
}

test("Stage C missing numeric value can be filled and compiled without a Provider call", async ({page}) => {
  const characterResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  const character = await characterResponse.json() as {source_fingerprint: string};
  let run = failedNumericRun(character.source_fingerprint);
  let workspace = numericWorkspace();
  let providerCallCount = 0;
  await page.route(/\/combat-designer\/ai\/generation-runs\/latest(?:\?.*)?$/, async (route) => {
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(run)});
  });
  await page.route(/\/combat-designer\/ai\/generation-runs\/?$/, async (route) => {
    if (route.request().method() === "POST") providerCallCount += 1;
    await route.fulfill({status: 500, contentType: "application/json", body: JSON.stringify({error: {code: "UNEXPECTED_PROVIDER_CALL", message: "manual repair must stay offline"}})});
  });
  await page.route("**/stage-c-repair", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
      return;
    }
    const payload = route.request().postDataJSON() as {working_proposal: Record<string, unknown>};
    workspace = {
      ...workspace,
      status: "DRAFT",
      run_revision: 6,
      repair_revision: 1,
      working_artifact_id: "encrypted-stage-c-human-revision",
      working_digest: "repaired-stage-c-digest",
      working_proposal: payload.working_proposal,
      diff: [{field_path: "values.damage_e_main_0", before: undefined, after: "220"}],
      change_history: [{revision: 1, source: "HUMAN_EDIT", changed_paths: ["values.damage_e_main_0"]}],
      validation: {status: "STRUCTURE_VALIDATED", field_errors: [], execution_status: "NOT_RUN"},
    };
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
  });
  await page.route("**/stage-c-repair/validate", async (route) => {
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(workspace)});
  });
  await page.route("**/stage-c-repair/apply", async (route) => {
    run = {
      ...run,
      status: "QUEUED",
      current_stage: "compile",
      stage_status: {...run.stage_status, numeric_constellations: "SUCCEEDED", compile: "QUEUED"},
      numeric_proposal: workspace.working_proposal,
      error: null,
      resume_available: false,
    };
    await route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify(run)});
  });

  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  const runPanel = page.getByTestId("combat-generation-run");
  await expect(runPanel).toContainText("数值与六命座");
  await runPanel.locator(".combat-run-technical > summary").click();
  await page.getByRole("button", {name: "检查并人工补充 Stage C 数值"}).click();
  const editor = page.getByTestId("stage-c-repair-workspace");
  await expect(editor).toContainText("缺少 E 技能主伤害数值。");
  await editor.locator('[data-diagnostic-path="values.damage_e_main_0"] input').fill("220");
  await editor.getByRole("button", {name: "保存加密数值修订"}).click();
  await editor.getByRole("button", {name: "离线重新校验"}).click();
  await expect(editor).toContainText("数值目标与六命座校验通过");
  await editor.getByRole("checkbox", {name: /我已检查数值与命座差异/}).check();
  await editor.getByRole("button", {name: "确认应用并运行离线编译"}).click();
  await expect(page.getByText("Stage C 数值修复已应用；现在只运行确定性编译，不会调用模型。", {exact: true})).toBeVisible();
  await expect(page.getByTestId("combat-generation-run")).toContainText("数值编译");
  expect(providerCallCount).toBe(0);
});

