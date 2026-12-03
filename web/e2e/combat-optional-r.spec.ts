import {expect, test, type Locator} from "@playwright/test";
import type {CombatSkillKitGenerationRunV2} from "../lib/api/types";

async function revealSkillTextEditor(editor: Locator) {
  const section = editor.locator("details.combat-readable-skill-edit");
  if (!(await section.evaluate((node) => (node as HTMLDetailsElement).open))) {
    await section.locator("summary").click();
  }
}

for (const scenario of ["blank", "NO_SKILL", "configured", "reject", "dirty", "save_conflict", "backend_error", "mark_no_skill"]) {
test(`controlled R design ${scenario}`, async ({page}, testInfo) => {
  // Provider contract/semantics run through real FastAPI + FakeProvider in
  // test_combat_optional_r.py. Browser mutations here terminate in memory.
  let unexpectedMutations = 0;
  await page.route("**/api/**", async (route) => {
    if (route.request().method() === "GET") await route.fallback();
    else { unexpectedMutations += 1; await route.fulfill({status: 500, body: "Unexpected mutation"}); }
  });
  const source = await (await page.request.get("/api/combat-designer/characters/char_office_006")).json();
  const runId = "controlled-optional-r";
  const now = new Date().toISOString();
  const configured = ["configured", "mark_no_skill"].includes(scenario);
  const rSkill = {name: "再来一手", description: "投掷纸牌镖刃造成一次伤害，冷却后可再次使用。", trigger: "主动输入 R", actions: ["damage · R命中 · enemy · percent_atk · 一次直接命中"]};
  const draft = {
    schema_version: "combat_authoring_draft_v1", run_id: runId, source_artifact_id: null,
    character_name: "受控 R 测试角色", creative_brief: "只设计 R，保留其他槽。",
    combat_identity: {element: "frost", combat_profession: "assault", team_role: "main_dps"},
    core_concept: {core_mechanic: {name: "受控核心玩法"}},
    skills: Object.fromEntries(["basic_attack", "passive", "e", "q", "support"].map((slot) => [slot, {name: `保留${slot}`, description: "保存的原有效果", trigger: "合法触发", actions: ["原有动作保持"]}])),
    states: [], mechanism_notes: [], mechanism_gap: false,
    r_status: scenario === "blank" ? "UNKNOWN" : configured ? "DEFINED" : "NO_SKILL",
    numeric: null, stage_c_proposal: null, standard_growth_curve: null, skill_growth_curves: {}, finalization: null,
  };
  if (configured) draft.skills.r = {...rSkill, name: "原 R 名称"};
  const original = structuredClone(draft);
  const record = {
    draft_id: "controlled-r-draft", revision: 1, created_at: now, updated_at: now,
    draft_status: "PARTIAL_DRAFT", product_status: "NEEDS_AI_COMPLETION", mechanism_status: "WITH_GAPS",
    canon_finalized: false, current_formal_combat_design: null, formal_design_read_error: null,
    missing_slots: [], completion_plan: {missing_core_concept: false, missing_skill_slots: [], needs_constellations: true, needs_numeric_values: false, needs_numeric: true},
    validation: {contract: "combat_authoring_draft_v1", status: "INCOMPLETE", revision: 1, issues: []},
    source_compatibility: {status: "MATCH", editor_available: true, can_reassociate: false, changed_fields: [], unverified_current_fields: [], run_source_matches_current: true, draft_source_matches_current: true, formal_design_association: "NO_FORMAL_DESIGN", formal_design_id: null, formal_design_source_draft_id: null, formal_design_source_revision: null}, draft,
  };
  const run: CombatSkillKitGenerationRunV2 = {
    schema_version: "combat-skillkit-generation-run/2.0", pipeline_version: 4, workflow_mode: "product_workbench_vnext",
    run_id: runId, character_id: "char_office_006", brief: draft.creative_brief, source_fingerprint: source.source_fingerprint,
    provider: "fake", model: "controlled", status: "SUCCEEDED", current_stage: "human_review",
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "REVIEW_REQUIRED"},
    core_proposal: draft.core_concept, skill_proposal: null, numeric_proposal: null, final_kit: null, error: null,
    audits: [], authoring_skill_proposals: [], authoring_name_proposals: [], cancel_requested: false, resume_available: false, resume_count: 0,
    max_provider_calls: 4, manual_resume_call_limit: 1, created_at: now, updated_at: now,
  };
  const reply = (value: unknown, status = 200) => ({status, contentType: "application/json", body: JSON.stringify(value)});
  let proposalCalls = 0;
  let saveCalls = 0;
  let rejectCalls = 0;
  await page.route("**/api/settings/llm", (route) => route.fulfill(reply({schema_version: "web-llm-provider-settings/0.1", configuration_source: "user_settings", configuration_status: "ready", provider: "deepseek", model: "deepseek-flash", base_url: "https://api.deepseek.com", api_key_configured: true, api_key_masked: "••••••••", credential_source: "user_settings", error_code: null, providers: []})));
  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)*(?:\?.*)?$/, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/propose-skill")) {
      proposalCalls += 1;
      expect(route.request().postDataJSON()).toMatchObject({slot: "r", expected_revision: record.revision});
      if (scenario === "dirty") {
        expect(saveCalls).toBe(1);
        expect(record.draft.skills.r.description).toBe("受控尚未保存的 R 想法");
      }
      if (scenario === "backend_error") {
        await route.fulfill(reply({error: {message: "R 技能机制不合法；草稿未修改。", details: {field_errors: [{field_path: "skills.r.actions[0].machine_event", rule_code: "ACTION_EVENT_UNSUPPORTED", message: "伤害不能使用 on_use"}]}}}, 422));
      } else {
        run.authoring_skill_proposals = [{attempt_id: "controlled-r-proposal", slot: "r", expected_revision: record.revision, current_draft_revision: record.revision, skill: rSkill, compatibility_status: "CURRENT", status: "REVIEW_REQUIRED"}];
        await route.fulfill(reply({attempt_id: "controlled-r-proposal", slot: "r", expected_revision: record.revision, skill: rSkill}));
      }
    } else if (path.endsWith("/reject")) {
      rejectCalls += 1;
      run.authoring_skill_proposals = [];
      await route.fulfill(reply(run));
    } else if (path.endsWith("/authoring-draft") && route.request().method() === "PUT") {
      saveCalls += 1;
      const body = route.request().postDataJSON();
      expect(body.expected_revision).toBe(record.revision);
      if (scenario === "save_conflict") {
        await route.fulfill(reply({error: {message: "修订冲突：R 已由其他编辑更新；本地输入仍保留。"}}, 409));
      } else {
        record.draft = body.draft;
        record.revision += 1;
        record.validation.revision = record.revision;
        if (record.draft.skills.r?.name === rSkill.name) run.authoring_skill_proposals = [];
        await route.fulfill(reply(record));
      }
    } else if (route.request().method() === "GET") await route.fulfill(reply(path.endsWith("/authoring-draft") ? record : run));
    else { unexpectedMutations += 1; await route.fulfill(reply({error: "Unexpected request"}, 500)); }
  });
  await page.goto("/skills?character_id=char_office_006");
  const editor = page.getByLabel("可编辑创作草稿");
  const openR = async () => {
    await expect(editor).toBeVisible({timeout: 30000});
    await editor.locator('[data-product-step="skills"]').click();
    await editor.locator(".combat-authoring-skill-rail button").nth(5).click();
    await revealSkillTextEditor(editor);
  };
  await openR();
  if (scenario === "mark_no_skill") {
    await editor.getByRole("button", {name: "标记为未配置", exact: true}).click();
    await editor.getByRole("button", {name: "保存创作草稿", exact: true}).click();
    await expect(editor.getByText(/修订 2 · 已保存/)).toBeVisible();
    await page.reload(); await openR();
    await expect(editor.getByLabel("R创作名称")).toHaveValue("");
    await expect(editor.getByRole("button", {name: "AI 创建此技能", exact: true})).toBeVisible();
    expect(record.draft.r_status).toBe("NO_SKILL");
    expect(record.draft.skills.r).toBeUndefined();
    expect(proposalCalls).toBe(0);
  } else {
    await editor.getByText("可选的 AI 修改要求", {exact: true}).click();
    await editor.getByLabel("局部 AI 修改要求").fill("请设计完整 R，保留其他技能和核心玩法。");
    const dirtyScenario = ["dirty", "save_conflict"].includes(scenario);
    if (dirtyScenario) await editor.getByLabel("R创作描述").fill("受控尚未保存的 R 想法");
    page.on("dialog", (dialog) => dialog.accept());
    await editor.getByRole("button", {name: /AI (创建|修改)此技能/}).click();
    if (dirtyScenario) {
      await expect(editor.getByRole("group", {name: "保存后继续技能设计"})).toBeVisible();
      expect(proposalCalls).toBe(0);
      await editor.getByRole("button", {name: "保存并继续 AI 设计"}).click();
    }
    if (scenario === "save_conflict") {
      await expect(editor.getByRole("status")).toContainText("修订冲突");
      await expect(editor.getByLabel("R创作描述")).toHaveValue("受控尚未保存的 R 想法");
      expect(proposalCalls).toBe(0);
      expect(record.draft).toEqual(original);
    } else if (scenario === "backend_error") {
      await expect(editor.getByRole("status")).toContainText("R 技能机制不合法");
      await editor.getByText("查看技能提案错误字段", {exact: true}).click();
      await expect(editor).toContainText("skills.r.actions[0].machine_event");
      expect(record.draft).toEqual(original);
      expect(saveCalls).toBe(0);
    } else {
      const proposal = editor.getByRole("region", {name: "局部 AI 提案", exact: true});
      await expect(proposal).toBeVisible();
      await expect(proposal).toContainText(rSkill.name);
      if (!dirtyScenario) expect(record.draft).toEqual(original);
      await proposal.screenshot({path: testInfo.outputPath("r-proposal.png")});
      if (scenario === "reject") {
        await proposal.getByRole("button", {name: "拒绝局部提案", exact: true}).click();
        await expect(proposal).toHaveCount(0);
        expect(rejectCalls).toBe(1);
        expect(record.draft).toEqual(original);
        await page.reload(); await openR();
        await expect(editor.getByLabel("R创作名称")).toHaveValue("");
      } else {
        await proposal.getByRole("button", {name: "接受局部提案", exact: true}).click();
        await expect(editor.getByLabel("R创作名称")).toHaveValue(rSkill.name);
        await page.reload(); await openR();
        await expect(editor.getByLabel("R创作名称")).toHaveValue(rSkill.name);
        expect(record.draft.r_status).toBe("DEFINED");
      }
      expect(proposalCalls).toBe(1);
    }
  }
  for (const slot of ["basic_attack", "passive", "e", "q", "support"]) expect(record.draft.skills[slot]).toEqual(original.skills[slot]);
  expect(record.draft.numeric).toEqual(original.numeric);
  expect(unexpectedMutations).toBe(0);
  await editor.screenshot({path: testInfo.outputPath("r-final-state.png")});
});
}

test("saved R edits stay local until the user saves the draft", async ({page}, testInfo) => {
  // Create an isolated blank draft with the local Fake API, then prove that
  // editing optional R does not write through until the user saves it.
  await page.goto("/skills?character_id=char_office_006");
  await page.getByRole("button", {name: "新建空白草稿", exact: true}).click();
  const editor = page.getByLabel("已保存创作草稿");
  await expect(editor).toBeVisible({timeout: 30000});

  let mutations = 0;
  await page.route("**/api/**", async (route) => {
    if (route.request().method() === "GET") await route.continue();
    else { mutations += 1; await route.abort(); }
  });
  await editor.locator(".combat-slot-list button").nth(5).click();
  await editor.getByLabel("R创作描述").fill("受控浏览器编辑：此文本尚未保存。");
  await expect(editor.getByText(/有未保存修改/).last()).toBeVisible();
  expect(mutations).toBe(0);
  await editor.screenshot({path: testInfo.outputPath("r-unsaved-click.png")});
  await expect(editor.getByRole("button", {name: "保存原创作草稿", exact: true})).toBeEnabled();
});
