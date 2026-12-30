import {expect, test} from "@playwright/test";
import type {CombatSkillKitGenerationRunV2} from "../lib/api/types";

for (const scenario of ["new_partial", "new_failure", "history_invalid", "history_mixed", "history_failure"]) {
test(`skill-name review ${scenario}`, async ({page}, testInfo) => {
  const allInvalid = scenario.endsWith("failure");
  const hasHistory = scenario.startsWith("history");
  const mixedHistory = scenario === "history_mixed";
  const expectedName = mixedHistory ? "Encore" : "借过·Encore";
  // All mutations terminate in this in-memory fixture. No test API port or
  // writable production target is needed; Canon is read only for source ID.
  let unexpectedMutations = 0;
  await page.route("**/api/**", async (route) => {
    if (route.request().method() === "GET") await route.fallback();
    else {
      unexpectedMutations += 1;
      await route.fulfill({status: 500, body: "Unexpected mutation"});
    }
  });
  const sourceResponse = await page.request.get("/api/combat-designer/characters/char_office_006");
  expect(sourceResponse.ok()).toBeTruthy();
  const source = await sourceResponse.json();
  const runId = "synthetic-mahiru-e-naming-quality";
  const now = new Date().toISOString();
  const draft = {
    schema_version: "combat_authoring_draft_v1", run_id: runId, source_artifact_id: null,
    character_name: "真昼（受控命名测试）", creative_brief: "仅审阅技能名，不改机制或数值。",
    combat_identity: {element: "frost", combat_profession: "assault", team_role: "main_dps"},
    core_concept: {core_mechanic: {name: "合成采样窗口"}},
    skills: Object.fromEntries(["basic_attack", "passive", "e", "q", "support"].map((slot) => [slot, {
      name: `原有${slot}名称`, description: `${slot}合成效果：投掷纸牌镖刃，命中后取得采样。`, trigger: "合法命中时", actions: ["保留原动作"],
    }])),
    states: [], mechanism_notes: [], mechanism_gap: false, r_status: "NO_SKILL",
    numeric: {schema_version: "combat_authoring_numeric_ir_v1", values: [{authoring_id: "e_damage", label: "E倍率", value: "120", unit: "%", level_12: null, level_15: null, level_values: []}], constellations: [], rotations: []},
    stage_c_proposal: null, standard_growth_curve: null, skill_growth_curves: {}, finalization: null,
  };
  const original = structuredClone(draft);
  const record = {
    draft_id: "synthetic-naming-draft", character_id: "char_office_006", source_fingerprint: source.source_fingerprint,
    run_id: runId, revision: 1, created_at: now, updated_at: now,
    draft_status: "PARTIAL_DRAFT", product_status: "NEEDS_AI_COMPLETION", mechanism_status: "WITH_GAPS",
    canon_finalized: false, current_formal_combat_design: null, formal_design_read_error: null,
    missing_slots: [], completion_plan: {missing_core_concept: false, missing_skill_slots: [], needs_constellations: true, needs_numeric_values: false, needs_numeric: true},
    validation: {contract: "combat_authoring_draft_v1", status: "INCOMPLETE", revision: 1, issues: []},
    source_compatibility: {status: "MATCH", editor_available: true, can_reassociate: false, changed_fields: [], unverified_current_fields: [], run_source_matches_current: true, draft_source_matches_current: true, formal_design_association: "NO_FORMAL_DESIGN", formal_design_id: null, formal_design_source_draft_id: null, formal_design_source_revision: null},
    draft,
  };
  const run: CombatSkillKitGenerationRunV2 = {
    schema_version: "combat-skillkit-generation-run/2.0", pipeline_version: 4, workflow_mode: "product_workbench_vnext",
    run_id: runId, character_id: "char_office_006", brief: draft.creative_brief, source_fingerprint: source.source_fingerprint,
    provider: "deepseek", model: "deepseek-flash", status: "SUCCEEDED", current_stage: "human_review",
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "REVIEW_REQUIRED"},
    core_proposal: draft.core_concept, skill_proposal: null, numeric_proposal: null, final_kit: null, error: null,
    audits: [], authoring_name_proposals: [], cancel_requested: false, resume_available: false, resume_count: 0,
    max_provider_calls: 4, manual_resume_call_limit: 1, created_at: now, updated_at: now,
  };
  // Backend Fake Provider tests exercise actual filtering and retry. This
  // browser path verifies punctuation and aesthetic warnings stay reviewable.
  const rejectedNames = ["待命名", "方案3"];
  const names = ["借过·Encore"];
  const proposal = {
    attempt_id: "synthetic-naming-attempt", target_type: "skill" as const, target_id: "e", target_ids: ["e"],
    expected_revision: 1, latest_applied_revision: 1, applied_names: {}, compatibility_status: "CURRENT" as const,
    status: "REVIEW_REQUIRED" as const,
    name_policy_version: "skill-name-open-form/2", provider_calls_started: 1, max_provider_calls: 2,
    eligibility_policy_version: "skill-name-open-form/2", eligibility_status: "AVAILABLE" as const,
    character_context_used: true, context_source_labels: ["当前正式人物档案", "已确认武器设定"],
    proposal: {schema_version: "combat_authoring_name_ir_v1" as const, target_type: "skill" as const, target_id: "e", items: [{target_id: "e", candidates: names.map((name) => ({name, eligibility: "AVAILABLE" as const, style: "口语与舞台双关", theme_association: "礼貌语气与现场演出形成反差", rationale: "把日常招呼与返场意象并置；名称不必复述采样机制。", quality_diagnostics: [{severity: "DESIGN_WARNING", rule_code: "NAME_POOL_SIMILARITY", message: "并置意象较接近既有表达，请由用户判断是否保留。"}] }))}]},
    validation_warnings: ["DESIGN_WARNING：名称中的并置意象较接近既有表达，请人工判断。"],
    hard_errors: [],
  };
  const legacyNames = mixedHistory ? [rejectedNames[0], "Encore"] : rejectedNames;
  const legacy: NonNullable<CombatSkillKitGenerationRunV2["authoring_name_proposals"]>[number] = {
    ...proposal, attempt_id: "legacy-saved-name-attempt", name_policy_version: null,
    eligibility_status: mixedHistory ? "PARTIALLY_INVALIDATED" : "INVALIDATED",
    proposal: {...proposal.proposal, items: [{target_id: "e", candidates: legacyNames.map((name) => ({
      ...proposal.proposal.items[0].candidates[0], name,
      eligibility: name === "Encore" ? "AVAILABLE" : "INVALIDATED",
      invalidation_reason: name === "Encore" ? undefined : "HARD_ERROR：占位名称不可应用。",
    }))}]},
  };
  if (hasHistory) {
    run.authoring_name_proposals = [legacy];
    run.audits = [{stage: "authoring_name", attempt_id: legacy.attempt_id, outcome: "SUCCEEDED", proposal_payload: structuredClone(legacy.proposal)}];
  }
  const auditBefore = structuredClone(run.audits);
  let namingCalls = 0;
  let applyCalls = 0;
  await page.route("**/api/settings/llm", (route) => route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({schema_version: "web-llm-provider-settings/0.1", configuration_source: "user_settings", configuration_status: "ready", provider: "deepseek", model: "deepseek-flash", base_url: "https://api.deepseek.com", api_key_configured: true, api_key_masked: "••••••••", credential_source: "user_settings", error_code: null, providers: []})}));
  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)*(?:\?.*)?$/, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/propose-name")) {
      expect(route.request().postDataJSON()).toMatchObject({target_type: "skill", target_id: "e", expected_revision: 1});
      namingCalls += 1;
      if (allInvalid) {
        await route.fulfill({status: 422, contentType: "application/json", body: JSON.stringify({error: {code: "COMBAT_AUTHORING_NAME_PROPOSAL_FAILED", status_code: 422, stage: "authoring_name", retryable: false, audit: null, message: "HARD_ERROR：占位名称无效，一次重新生成后仍无有效候选。", details: {severity: "HARD_ERROR", provider_calls_started: 2, max_provider_calls: 2, field_errors: rejectedNames.map((name, index) => ({severity: "HARD_ERROR", rule_code: "NAME_PLACEHOLDER", field_path: `items[0].candidates[${index}].name`, message: `${name} 是占位名称。`}))}}})});
        return;
      }
      run.authoring_name_proposals = [proposal];
      if (hasHistory) run.audits[0] = {...run.audits[0], proposal_superseded: true, superseded_by: proposal.attempt_id};
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(proposal)});
    } else if (path.endsWith("/apply")) {
      expect(route.request().postDataJSON()).toEqual({target_id: "e", candidate_index: mixedHistory ? 1 : 0, expected_revision: 1});
      applyCalls += 1;
      record.draft.skills.e.name = expectedName;
      record.revision = 2;
      record.validation.revision = 2;
      run.authoring_name_proposals = [];
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({draft: record, generation_run: run})});
    } else if (route.request().method() === "GET") {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(path.endsWith("/authoring-draft") ? record : run)});
    } else {
      unexpectedMutations += 1;
      await route.fulfill({status: 500, body: "Unexpected generation mutation"});
    }
  });
  await page.goto("/skills?character_id=char_office_006");
  const editor = page.getByLabel("可编辑创作草稿");
  await expect(editor).toBeVisible({timeout: 30000});
  await editor.locator('[data-product-step="skills"]').click();
  await editor.locator(".combat-authoring-skill-rail button").nth(2).click();
  const skillEditor = editor.locator(".combat-readable-skill-edit");
  if (await skillEditor.getAttribute("open") === null) await skillEditor.locator(":scope > summary").click();
  const card = editor.getByTestId("authoring-name-proposal-e");
  if (hasHistory) {
    await expect(card).toBeVisible();
    await expect(card.getByRole("radio")).toHaveCount(mixedHistory ? 1 : 0);
    await expect(card.getByRole("button", {name: "应用并保存此名称"})).toHaveCount(mixedHistory ? 1 : 0);
    await expect(card.getByLabel("已失效名称审计")).toBeAttached();
    expect(namingCalls).toBe(0);
    await card.screenshot({path: testInfo.outputPath("historical-name-eligibility.png")});
  }
  if (!mixedHistory) {
    page.once("dialog", async (dialog) => {
      expect(dialog.message()).toContain("最多调用模型 2 次");
      expect(dialog.message()).toContain("追加一次重新生成");
      await dialog.accept();
    });
    if (hasHistory) await card.getByRole("button", {name: "重新生成名称", exact: true}).click();
    else await editor.getByRole("button", {name: "AI 重新命名"}).click();
  }
  if (allInvalid) {
    await expect(editor.getByRole("status").filter({hasText: /HARD_ERROR：占位名称无效/})).toBeVisible();
    if (hasHistory) {
      await expect(card.getByRole("radio")).toHaveCount(0);
      await expect(card.getByRole("button", {name: "应用并保存此名称"})).toHaveCount(0);
      await expect(card.getByRole("button", {name: "重新生成名称", exact: true})).toBeVisible();
      expect(run.audits).toEqual(auditBefore);
    } else await expect(card).toHaveCount(0);
    expect(record.draft).toEqual(original);
    expect(namingCalls).toBe(1);
    expect(applyCalls).toBe(0);
    expect(unexpectedMutations).toBe(0);
    await editor.screenshot({path: testInfo.outputPath("hard-negative-failed.png")});
    return;
  }
  await expect(card.locator(".combat-name-candidate")).toHaveCount(1);
  await expect(card).toContainText("DESIGN_WARNING");
  await expect(card).not.toContainText("分隔符机械拼接");
  for (const name of rejectedNames) await expect(card.locator(".combat-name-candidate", {hasText: name})).toHaveCount(0);
  await card.getByRole("button", {name: "查看命名思路"}).last().click();
  await expect(card).toContainText("语言与意象");
  await card.screenshot({path: testInfo.outputPath("mahiru-e-name-review.png")});
  await card.getByRole("radio").last().check();
  expect(record.draft).toEqual(original);
  await card.getByRole("button", {name: "应用并保存此名称"}).click();
  await expect(editor.getByLabel("E创作名称")).toHaveValue(expectedName);
  await page.reload();
  await editor.locator('[data-product-step="skills"]').click();
  await editor.locator(".combat-authoring-skill-rail button").nth(2).click();
  await expect(editor.getByLabel("E创作名称")).toHaveValue(expectedName);
  const expected = structuredClone(original);
  expected.skills.e.name = expectedName;
  expect(record.draft).toEqual(expected);
  expect(namingCalls).toBe(mixedHistory ? 0 : 1);
  expect(applyCalls).toBe(1);
  expect(unexpectedMutations).toBe(0);
  if (hasHistory) expect(run.audits[0].proposal_payload).toEqual(auditBefore[0].proposal_payload);
  await page.screenshot({path: testInfo.outputPath("mahiru-e-name-saved.png"), fullPage: true});
});
}
