import {expect, test} from "@playwright/test";
import type {
  CombatSkillKitDraftRecord,
  CombatSkillKitEvaluation,
  CombatSkillKitGenerationRunV2,
  CombatSkillKitV2,
} from "../lib/api/types";

const characterId = "char_office_006";

async function installFakeProviderProfile(page: import("@playwright/test").Page) {
  // Browser behavior must be testable without a configured paid Provider.
  await page.route("**/api/settings/llm", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      schema_version: "web-llm-provider-settings/0.1",
      configuration_source: "user_settings", configuration_status: "ready",
      provider: "deepseek", model: "deepseek-flash", base_url: "https://api.deepseek.com",
      api_key_configured: true, api_key_masked: "••••••••", credential_source: "user_settings",
      error_code: null, providers: [],
    }),
  }));
}

async function openMahiru(page: import("@playwright/test").Page) {
  page.setDefaultTimeout(20_000);
  await installFakeProviderProfile(page);
  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByTestId("combat-creative-brief-provider-status")).toContainText("deepseek / deepseek-flash");
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20_000});
}

async function startFullSkillKitGeneration(page: import("@playwright/test").Page) {
  const submit = page.locator(".combat-ai-advanced button.combat-ai-submit");
  await expect(submit).toHaveAccessibleName("生成完整技能组");
  await submit.click();
}

async function installFakeGenerationProvider(
  page: import("@playwright/test").Page,
  delayMs = 0,
  options: {includeGenerationBaseKit?: boolean} = {},
) {
  await installFakeProviderProfile(page);
  const [currentResponse, completeResponse] = await Promise.all([
    page.request.get(`/api/combat-designer/characters/${characterId}`),
    page.request.get("/api/combat-designer/characters/char_office_001"),
  ]);
  expect(currentResponse.ok()).toBeTruthy();
  expect(completeResponse.ok()).toBeTruthy();
  const current = await currentResponse.json();
  const completeSource = await completeResponse.json();
  const serializedKit = JSON.stringify(completeSource.kit)
    .replaceAll("char_office_001", characterId)
    .replaceAll("severine", "mahiru");
  const kit = JSON.parse(serializedKit) as CombatSkillKitV2;
  kit.character_id = current.character_id;
  kit.display_name = current.display_name;
  kit.source_world = current.kit.source_world;
  kit.source_fingerprint = current.source_fingerprint;
  kit.combat_identity = {element: "frost", combat_profession: "assault", team_role: "main_dps"};
  kit.validation_metadata = {
    review_state: "REVIEW_REQUIRED",
    findings: [],
    mechanism_execution: {
      status: "STRUCTURED_NOT_EXECUTABLE",
      requested_features: ["ordered_sampling", "offbeat_timing", "delayed_settlement"],
      unsupported_features: ["delayed_settlement", "offbeat_timing", "ordered_sampling"],
      unmapped_action_paths: [],
      experimental_prerequisites: [],
      simulation_scope: "DISCRETE_RULE_EVENTS_ONLY",
    },
  };

  const skillNames: Record<string, string> = {
    basic_attack: "凝霜破锋",
    passive: "晶裂追势",
    e: "冰棱突击",
    q: "霜华终段",
    support: "协同入场",
  };
  const skillDescriptions: Record<string, string> = {
    basic_attack: "三段凝霜攻击，各段按独立合法直接命中结算。",
    passive: "每次独立合法直接命中获得 1 点支援条，同一动作只结算一次。",
    e: "快速凝霜突进命中后建立排轴标记，标记存在 10 秒。",
    q: "消耗有效标记开启抢轴或稳轴，队友按序完成两拍。",
    support: "通过合法支援切换入场后造成一次凝霜伤害。",
  };
  for (const [slot, skill] of Object.entries(kit.skills)) {
    if (slot in skillNames) {
      skill.name = skillNames[slot];
      skill.description = skillDescriptions[slot];
      skill.status = "DEFINED";
    }
    for (const effect of skill.effects) {
      if (typeof effect.details === "object" && effect.details !== null) {
        const details = effect.details as Record<string, unknown>;
        if (details.origin === "canon_source") details.origin = "fake_provider_fixture";
      }
    }
  }
  kit.skills.passive.effects = [{
    effect_id: "mahiru_passive_support_meter_once",
    event: "direct_hit",
    operation: "grant_resource",
    target: "self",
    amount: 1,
    unit: "support_meter",
    source: {owner_actor_id: characterId, source_skill_id: "mahiru_passive"},
    once_per_action: true,
    details: {resource_id: "support_meter", fixture_only: true},
  }];
  kit.skills.e.level_scaling = {
    ...kit.skills.e.level_scaling,
    e_direct: Array.from({length: 15}, (_, level) => Number((220 * (1 + level * 0.1)).toFixed(1))),
  };
  kit.constellations = Array.from({length: 6}, (_, index) => ({
    id: `C${index + 1}`,
    name: `真昼命座 ${index + 1}`,
    effect: `合成测试效果 ${index + 1}：待人工审核。`,
    progression_modifiers: index === 2 ? {skill_level_bonus: 3} : {},
  }));
  kit.team_synergy = {
    preferred_team: {name: "晶裂队", elements: ["kinetic", "frost"]},
    core_loop: {
      name: "零命核心循环",
      sequence: ["真昼E", "朔／澪E → 朔／澪Q", "塞维琳合法Support"],
      requires_real_crystallize_event: true,
    },
    review_note: "Fake Provider 合成提案，不代表正式 Canon。",
  };
  kit.timelines = [{
    id: "mahiru_zero_constellation_rotation",
    name: "零命核心循环",
    sequence: ["真昼E", "朔／澪E → 朔／澪Q", "塞维琳合法Support"],
  }];

  const runs = new Map<string, {brief: string; createdAt: number; run: Record<string, unknown>}>();
  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)?(?:\/(?:cancel|resume))?(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/latest")) {
      await route.fulfill({status: 200, contentType: "application/json", body: "null"});
      return;
    }
    if (request.method() === "POST" && path.endsWith("/generation-runs")) {
      const payload = request.postDataJSON() as {brief: string; workflow_mode?: string};
      const runId = `fake-stage-run-${Date.now()}`;
      const workflowMode = payload.workflow_mode ?? "legacy_full";
      const failedEmpty = payload.brief.includes("__MOCK_EMPTY__");
      const failedInvalid = payload.brief.includes("__MOCK_INVALID__");
      const failedPartial = payload.brief.includes("__MOCK_PARTIAL__");
      const failed = failedEmpty || failedInvalid || failedPartial;
      const status = failed ? "FAILED" : "SUCCEEDED";
      const currentStage = failedEmpty
        ? "core_concept"
        : failedInvalid ? "numeric_constellations" : failedPartial ? "compile" : "human_review";
      const run: Record<string, unknown> = {
        schema_version: "combat-skillkit-generation-run/2.0",
        pipeline_version: 4,
        workflow_mode: workflowMode,
        run_id: runId,
        character_id: current.character_id,
        source_fingerprint: current.source_fingerprint,
        provider: "deepseek",
        model: "deepseek-flash",
        status,
        current_stage: currentStage,
        stage_status: failedEmpty
          ? {core_concept: "FAILED", skill_mechanics: "NOT_STARTED", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"}
          : failedInvalid
            ? {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED", numeric_constellations: "FAILED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"}
            : failedPartial
              ? {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED", numeric_constellations: "SUCCEEDED", compile: "FAILED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"}
            : {core_concept: "SUCCEEDED", skill_mechanics: "SUCCEEDED", numeric_constellations: "SUCCEEDED", compile: "SUCCEEDED", mechanism_validation: "STRUCTURED_NOT_EXECUTABLE", human_review: "REVIEW_REQUIRED"},
        core_proposal: failedEmpty ? null : {schema_version: "combat_skillkit_concept_ir_v2", core_mechanic: {name: "凝霜窗口", rule: "建立窗口并按条件兑现。", mechanic_features: ["resource_tracking", "state_lifecycle"]}},
        skill_proposal: failedEmpty ? null : {schema_version: "combat_skillkit_skill_ir_v2", skills: {basic_attack: {name: skillNames.basic_attack}}},
        numeric_proposal: failed ? null : {schema_version: "combat_skillkit_numeric_ir_v2", constellations: kit.constellations},
        final_kit: failed && !failedPartial ? null : kit,
        generation_base_kit: options.includeGenerationBaseKit === false ? null : current.kit,
        error: failed ? {
          code: failedEmpty
            ? "COMBAT_SKILLKIT_CONCEPT_IR_INVALID"
            : failedPartial ? "COMBAT_SKILLKIT_COMPILE_FAILED" : "COMBAT_SKILLKIT_NUMERIC_IR_INVALID",
          stage: currentStage,
          reason_code: failedPartial ? "COMPILED_SKILLKIT_INCOMPLETE" : "STAGE_RESPONSE_SCHEMA_INVALID",
          message: failedEmpty
            ? "核心玩法概念未通过严格校验；没有进入技能机制展开。"
            : failedPartial ? "编译候选没有通过完整校验，不能作为完整提案采纳。" : "数值与命座提案未通过严格校验；A、B 阶段内容已保留。",
          details: {response_contract: failedEmpty ? "combat_skillkit_concept_ir_v2" : failedPartial ? "combat-skillkit/2.0" : "combat_skillkit_numeric_ir_v2", field_paths: failedEmpty ? ["core_mechanic"] : failedPartial ? ["skills.q"] : ["values"]},
        } : null,
        audits: [
          {stage: "core_concept", outcome: failedEmpty ? "FAILED" : "SUCCEEDED", response_contract: "combat_skillkit_concept_ir_v2", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 900, output_tokens: 600, total_tokens: 1500}, output_token_budget: 3072},
          ...(!failedEmpty ? [{stage: "skill_mechanics", outcome: "SUCCEEDED", response_contract: "combat_skillkit_skill_ir_v2", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 750, output_tokens: 1300, total_tokens: 2050}, output_token_budget: 8192}] : []),
          ...(!failedEmpty ? [{stage: "numeric_constellations", outcome: failedInvalid ? "FAILED" : "SUCCEEDED", response_contract: "combat_skillkit_numeric_ir_v2", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 1100, output_tokens: 900, total_tokens: 2000}, output_token_budget: 8192}] : []),
        ],
        cancel_requested: false,
        resume_available: failed,
        resume_count: 0,
        max_provider_calls: workflowMode === "product_workbench_vnext" ? 4 : 6,
        manual_resume_call_limit: 1,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      runs.set(runId, {brief: payload.brief, createdAt: Date.now(), run});
      await route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify(run)});
      return;
    }
    const runId = path.split("/").at(-1) ?? "";
    const saved = runs.get(runId);
    if (!saved) {
      await route.fulfill({status: 404, contentType: "application/json", body: JSON.stringify({error: {code: "COMBAT_SKILLKIT_RUN_NOT_FOUND", message: "任务不存在。"}})});
      return;
    }
    const run = saved.run;
    if ((delayMs > 0 || saved.brief.includes("__DELAY__")) && Date.now() - saved.createdAt < (delayMs || 1500)) {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({
        ...run,
        status: "RUNNING",
        current_stage: "skill_mechanics",
        stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "RUNNING", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"},
      })});
      return;
    }
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(run)});
  });
}

async function installInMemoryDraftStore(
  page: import("@playwright/test").Page,
  initialKit: CombatSkillKitV2 | null = null,
) {
  let record: CombatSkillKitDraftRecord | null = initialKit ? {
    schema_version: "combat-skillkit-draft-record/2.0",
    draft_id: "e2e-mahiru-review-draft",
    character_id: initialKit.character_id,
    source_fingerprint: initialKit.source_fingerprint,
    kit: structuredClone(initialKit),
    review: null,
    review_state: "REVIEW_REQUIRED",
    revision: 0,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  } : null;
  await page.route(/\/api\/combat-designer\/(?:drafts(?:\/[^/?]+)?|evaluate)$/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const collectionPath = "/api/combat-designer/drafts";
    if (path === collectionPath && request.method() === "GET") {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({schema_version: "combat-skillkit-drafts/2.0", drafts: record ? [record] : []})});
      return;
    }
    if (path === collectionPath && request.method() === "POST") {
      const payload = request.postDataJSON() as {kit: CombatSkillKitV2};
      const timestamp = new Date().toISOString();
      record = {
        schema_version: "combat-skillkit-draft-record/2.0",
        draft_id: "e2e-mahiru-review-draft",
        character_id: payload.kit.character_id,
        source_fingerprint: payload.kit.source_fingerprint,
        kit: payload.kit,
        review: null,
        review_state: "REVIEW_REQUIRED",
        revision: 0,
        created_at: timestamp,
        updated_at: timestamp,
      };
      await route.fulfill({status: 201, contentType: "application/json", body: JSON.stringify(record)});
      return;
    }
    if (path === "/api/combat-designer/evaluate" && request.method() === "POST") {
      const payload = request.postDataJSON() as {kit: CombatSkillKitV2};
      const evaluation: CombatSkillKitEvaluation = {
        schema_version: "combat-skillkit-evaluation/2.0",
        status: "PASS",
        review_state: "REVIEW_REQUIRED",
        structure_status: "STRUCTURE_VALID",
        findings: [],
        summary: "Fake evaluation passed; final design review remains separate.",
      };
      expect(payload.kit.character_id).toBe(characterId);
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(evaluation)});
      return;
    }
    const draftId = path.split("/").at(-1);
    if (request.method() === "GET" && record && draftId === record.draft_id) {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(record)});
      return;
    }
    if (request.method() === "PUT" && record && draftId === record.draft_id) {
      const payload = request.postDataJSON() as {expected_revision: number; kit: CombatSkillKitV2};
      if (payload.expected_revision !== record.revision) {
        await route.fulfill({status: 409, contentType: "application/json", body: JSON.stringify({error: {
          code: "COMBAT_SKILLKIT_CONFLICT",
          message: "草稿修订冲突。",
          stage: "combat_persistence",
          retryable: false,
          details: {},
          audit: null,
        }})});
        return;
      }
      record = {...record, kit: payload.kit, review: null, revision: record.revision + 1, updated_at: new Date().toISOString()};
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(record)});
      return;
    }
    await route.fulfill({status: 404, contentType: "application/json", body: JSON.stringify({error: {code: "COMBAT_SKILLKIT_DRAFT_NOT_FOUND", message: "草稿不存在。"}})});
  });
  return {
    getRecord: () => record,
    advanceExternalRevision: () => {
      if (record) record = {...record, revision: record.revision + 1, updated_at: new Date().toISOString()};
    },
  };
}

test("fake Provider proposal is previewed, applied, edited, saved, and reopened", async ({page}) => {
  const consoleErrors: string[] = [];
  let submittedWorkflowMode: string | undefined;
  page.on("pageerror", (error) => consoleErrors.push(error.message));
  page.on("request", (request) => {
    if (request.method() !== "POST" || !new URL(request.url()).pathname.endsWith("/generation-runs")) return;
    submittedWorkflowMode = (request.postDataJSON() as {workflow_mode?: string}).workflow_mode;
  });
  page.on("response", (response) => {
    const path = new URL(response.url()).pathname;
    // Chromium requests this optional icon on each navigation; the app has no favicon asset.
    if (response.status() >= 400 && path !== "/favicon.ico") consoleErrors.push(response.status() + " " + path);
  });
  await installFakeGenerationProvider(page);
  await page.route(/\/api\/combat-designer\/ai\/generation-runs\/[^/]+\/authoring-draft$/, (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: "null",
  }));
  const draftStore = await installInMemoryDraftStore(page);
  await openMahiru(page);
  const canonBeforeResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  const canonBefore = await canonBeforeResponse.json();
  const brief = "为真昼设计 S 级凝霜强袭主 C，加入晶裂队并与朔／澪、塞维琳协同；包含零命核心循环、成长倍率和六命座。";
  await page.locator(".combat-ai-advanced > summary").click();
  await page.getByLabel("角色战斗设计要求").fill(brief);
  await page.getByLabel("AI 修改范围").selectOption("all");
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("最多调用模型 6 次");
    await dialog.accept();
  });
  await startFullSkillKitGeneration(page);

  const proposal = page.getByTestId("ai-proposal-preview");
  await expect(proposal).toBeVisible();
  const compare = proposal.getByRole("button", {name: "与生成前方案对比", exact: true});
  await expect(compare).toBeVisible();
  await compare.click();
  let comparison = proposal.getByTestId("skillkit-comparison");
  await expect(comparison.locator(".combat-kit-comparison-slot")).toHaveCount(6);
  await expect(comparison.locator(".combat-ai-scope-diff article").first()).toContainText("生成前方案");
  await expect(comparison).toContainText("AI 方案");
  await proposal.getByRole("button", {name: "返回提案概览", exact: true}).click();
  await expect(proposal.getByLabel("生成的核心机制")).toContainText("凝霜窗口");
  await expect(proposal.getByTestId("full-generation-validation"))
    .toContainText("尚无可执行的机制规则");
  await expect(proposal.getByTestId("readable-mechanic")).toContainText("获得资源");
  await expect(proposal.locator(".combat-proposal-json")).not.toBeVisible();

  expect(submittedWorkflowMode).toBeUndefined();
  const savedWorkSelection = await page.getByLabel("打开已保存的战斗设计草稿").inputValue();
  let restorationWrites = 0;
  const countRestorationWrites = (request: import("@playwright/test").Request) => {
    if (request.method() === "GET") return;
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/combat-designer/authoring-drafts/") || path.startsWith("/api/combat-designer/drafts")) {
      restorationWrites += 1;
    }
  };
  page.on("request", countRestorationWrites);
  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId);
  const restoredProposal = page.getByTestId("ai-proposal-preview");
  await expect(restoredProposal).toBeVisible({timeout: 20_000});
  await expect(page.getByLabel("打开已保存的战斗设计草稿")).toHaveValue(savedWorkSelection);
  expect(restorationWrites).toBe(0);
  page.off("request", countRestorationWrites);
  const restoredCompare = restoredProposal.getByRole("button", {name: "与生成前方案对比", exact: true});
  await expect(restoredCompare).toBeVisible();
  await restoredCompare.click();
  comparison = restoredProposal.getByTestId("skillkit-comparison");
  await expect(comparison.locator(".combat-kit-comparison-slot")).toHaveCount(6);
  await expect(comparison.locator(".combat-ai-scope-diff article").first()).toContainText("生成前方案");
  await restoredProposal.getByRole("button", {name: "返回提案概览", exact: true}).click();

  const stages = page.getByTestId("combat-generation-run");
  await expect(stages).toContainText("核心玩法构思");
  await expect(stages).toContainText("技能机制展开");
  await expect(stages).toContainText("数值与六命座");
  await expect(stages).toContainText("数值编译");
  await expect(stages).toContainText("机制验证");
  await expect(stages).toContainText("待人工审核");
  await expect(stages.locator("li[data-status='REVIEW_REQUIRED']")).toContainText("待人工审核");
  await page.locator(".combat-ai-advanced > summary").click();
  await page.locator(".combat-ai-cost-details summary").click();
  await expect(page.getByText("最近调用：deepseek / deepseek-flash", {exact: false})).toBeVisible();
  await expect(proposal).toContainText("凝霜破锋");
  await expect(proposal).toContainText("晶裂追势");
  await expect(proposal).toContainText("冰棱突击");
  await expect(proposal).toContainText("霜华终段");
  await expect(proposal).toContainText("协同入场");
  await proposal.getByText("查看完整结构化提案（含机制、成长、队伍循环和命座）").click();
  await expect(proposal).toContainText("零命核心循环");
  await expect(proposal).toContainText("真昼命座 6");

  const acceptedSaveResponse = page.waitForResponse((response) =>
    response.request().method() === "POST" && new URL(response.url()).pathname === "/api/combat-designer/drafts",
  );
  const acceptedEvaluationResponse = page.waitForResponse((response) =>
    response.request().method() === "POST" && new URL(response.url()).pathname === "/api/combat-designer/evaluate",
  );
  await page.getByRole("button", {name: "接受并保存完整提案", exact: true}).click();
  const [acceptedSave, acceptedEvaluation] = await Promise.all([acceptedSaveResponse, acceptedEvaluationResponse]);
  expect(acceptedSave.ok()).toBeTruthy();
  expect((await acceptedEvaluation.json()).structure_status).toBe("STRUCTURE_VALID");
  await expect(page.getByLabel("打开已保存的战斗设计草稿")).toHaveValue(`skillkit:${draftStore.getRecord()?.draft_id}`);
  await expect(proposal).toHaveCount(0);
  await expect(page.getByLabel("属性")).toHaveValue("frost");
  await expect(page.getByLabel("六职业")).toHaveValue("assault");
  await expect(page.getByLabel("队伍职责")).toHaveValue("main_dps");

  await page.getByRole("tab", {name: "技能编辑"}).click();
  for (const [slot, name] of [
    ["普通攻击", "凝霜破锋"],
    ["被动", "晶裂追势"],
    ["E", "冰棱突击"],
    ["Q", "霜华终段"],
    ["Support", "协同入场"],
  ]) {
    await page.getByRole("button", {name: new RegExp(slot)}).click();
    await expect(page.locator(".combat-skill-form select").first()).toHaveValue("DEFINED");
    await expect(page.getByLabel("技能名称")).toHaveValue(name);
    await expect(page.getByLabel("技能描述")).not.toHaveValue("");
  }
  await page.getByRole("button", {name: /^R/}).click();
  await expect(page.locator(".combat-skill-form select").first()).toHaveValue("NO_SKILL");
  await page.getByRole("button", {name: /^Q/}).click();
  const editedQDescription = `用户审核后修改的 Q 描述 ${Date.now()}。`;
  await page.getByLabel("技能描述").fill(editedQDescription);
  await page.getByRole("button", {name: /保存(?:为)?草稿/}).click();
  await expect(page.getByText("草稿已保存；尚未写入正式世界观。", {exact: true})).toBeVisible();

  const saved = draftStore.getRecord();
  expect(saved).toBeTruthy();
  if (!saved) throw new Error("In-memory draft save did not return a record.");
  expect(saved.kit.combat_identity).toEqual({element: "frost", combat_profession: "assault", team_role: "main_dps"});
  expect(saved.kit.skills.q.description).toBe(editedQDescription);
  expect(saved.kit.skills.r.status).toBe("NO_SKILL");
  expect(saved.kit.constellations).toHaveLength(6);
  expect(saved.kit.skills.e.level_scaling.e_direct).toHaveLength(15);
  const coreLoop = saved.kit.team_synergy.core_loop as {sequence: string[]};
  expect(coreLoop.sequence).toContain("朔／澪E → 朔／澪Q");
  expect(saved.kit.source_fingerprint).toBe(canonBefore.source_fingerprint);
  const canonAfterResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  expect(await canonAfterResponse.json()).toEqual(canonBefore);

  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20_000});
  await page.getByLabel("打开已保存的战斗设计草稿").selectOption(`skillkit:${saved.draft_id}`);
  await expect(page.getByText(/已打开技能组草稿/)).toBeVisible();
  await page.getByRole("tab", {name: "技能编辑"}).click();
  await page.getByRole("button", {name: /^Q/}).click();
  await expect(page.getByLabel("技能描述")).toHaveValue(editedQDescription);
  expect(consoleErrors).toEqual([]);
});

test("generation baseline stays unavailable instead of borrowing the current design", async ({page}) => {
  await installFakeGenerationProvider(page, 0, {includeGenerationBaseKit: false});
  await openMahiru(page);
  await page.locator(".combat-ai-advanced > summary").click();
  await page.getByLabel("角色战斗设计要求").fill("完整技能组设计；验收缺失的历史基线。 ");
  await page.getByLabel("AI 修改范围").selectOption("all");
  page.once("dialog", (dialog) => dialog.accept());
  await startFullSkillKitGeneration(page);

  const proposal = page.getByTestId("ai-proposal-preview");
  await expect(proposal).toBeVisible();
  const runId = await page.evaluate((id) => sessionStorage.getItem(`combat-skillkit-generation:${id}`), characterId);
  expect(runId).toBeTruthy();
  await page.evaluate((id) => {
    if (id) sessionStorage.removeItem(`combat-skillkit-generation:${id}:review-baseline`);
  }, runId);

  await page.reload();
  const restored = page.getByTestId("ai-proposal-preview");
  await expect(restored).toBeVisible();
  await expect(restored).toContainText("原始生成前基线不可用或角色不匹配");
  await expect(restored.getByRole("button", {name: "与生成前方案对比", exact: true})).toHaveCount(0);
});

test("discarding a complete generation leaves the current draft untouched", async ({page}) => {
  await installFakeGenerationProvider(page);
  const draftStore = await installInMemoryDraftStore(page);
  let draftWrites = 0;
  page.on("request", (request) => {
    if (request.method() !== "GET" && /\/api\/combat-designer\/drafts(?:\/|$)/.test(new URL(request.url()).pathname)) {
      draftWrites += 1;
    }
  });
  await openMahiru(page);
  await page.locator(".combat-ai-advanced > summary").click();
  await page.getByLabel("角色战斗设计要求").fill("完整技能组设计；只验收放弃操作。 ");
  await page.getByLabel("AI 修改范围").selectOption("all");
  page.once("dialog", (dialog) => dialog.accept());
  await startFullSkillKitGeneration(page);
  await expect(page.getByTestId("ai-proposal-preview")).toBeVisible();

  await page.getByRole("button", {name: "丢弃提案", exact: true}).click();
  await expect(page.getByTestId("ai-proposal-preview")).toHaveCount(0);
  expect(draftStore.getRecord()).toBeNull();
  expect(draftWrites).toBe(0);
});

test("a concurrent draft revision keeps the full proposal and rejects the save", async ({page}) => {
  const characterResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json();
  const draftStore = await installInMemoryDraftStore(page, character.kit as CombatSkillKitV2);
  await installFakeGenerationProvider(page);
  await openMahiru(page);
  await page.getByLabel("打开已保存的战斗设计草稿").selectOption("skillkit:e2e-mahiru-review-draft");
  await expect(page.getByText(/已打开技能组草稿/)).toBeVisible();
  const originalDescription = draftStore.getRecord()?.kit.skills.q.description;
  await page.locator(".combat-ai-advanced > summary").click();
  await page.getByLabel("角色战斗设计要求").fill("完整技能组设计；验收草稿修订冲突。 ");
  await page.getByLabel("AI 修改范围").selectOption("all");
  page.once("dialog", (dialog) => dialog.accept());
  await startFullSkillKitGeneration(page);
  const proposal = page.getByTestId("ai-proposal-preview");
  await expect(proposal).toBeVisible();

  draftStore.advanceExternalRevision();
  await page.getByRole("button", {name: "接受并保存完整提案", exact: true}).click();
  await expect(page.getByRole("alert").filter({hasText: "草稿修订冲突"})).toBeVisible();
  await expect(proposal).toBeVisible();
  expect(draftStore.getRecord()?.revision).toBe(1);
  expect(draftStore.getRecord()?.kit.skills.q.description).toBe(originalDescription);
});

test("failed run with a compiled partial kit cannot enter full-kit acceptance", async ({page}) => {
  await installFakeGenerationProvider(page);
  await openMahiru(page);
  await page.locator(".combat-ai-advanced > summary").click();
  await page.getByLabel("角色战斗设计要求").fill("__MOCK_PARTIAL__ 编译候选不完整。 ");
  await page.getByLabel("AI 修改范围").selectOption("all");
  page.once("dialog", (dialog) => dialog.accept());
  await startFullSkillKitGeneration(page);

  const runPanel = page.getByTestId("combat-generation-run");
  await expect(runPanel.getByTestId("partial-generation-result")).toBeVisible();
  await expect(page.getByTestId("ai-proposal-preview")).toHaveCount(0);
  await expect(page.getByRole("button", {name: "接受并保存完整提案", exact: true})).toHaveCount(0);
});

test("scoped skill proposal preserves unrelated edits made while the request is running", async ({page}) => {
  await installFakeProviderProfile(page);
  const sourceResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  expect(sourceResponse.ok()).toBeTruthy();
  const source = await sourceResponse.json();
  const proposed = structuredClone(source.kit) as CombatSkillKitV2;
  proposed.skills.e.description = "AI 定向修改后的 E 描述。";
  proposed.skills.q.description = "这项提案不应覆盖 Q。";
  let submittedScope: string[] | null = null;
  const draftStore = await installInMemoryDraftStore(page);

  await page.route("**/api/combat-designer/ai/generate", async (route) => {
    const payload = route.request().postDataJSON() as {scope: string[]};
    submittedScope = payload.scope;
    await new Promise((resolve) => setTimeout(resolve, 750));
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema_version: "combat-skillkit-ai-result/2.0",
        kit: proposed,
        review_state: "REVIEW_REQUIRED",
        provider_audit: {
          provider: "deepseek",
          model: "deepseek-flash",
          invocation_id: null,
          response_contract: "combat_skillkit_v2",
          usage: {input_tokens: 500, output_tokens: 200, total_tokens: 700},
        },
      }),
    });
  });

  await openMahiru(page);
  await page.locator(".combat-skill-overview-card").nth(2).getByRole("button", {name: "AI 定向修改"}).click();
  await page.locator(".combat-ai-advanced > summary").click();
  await expect(page.getByLabel("AI 修改范围")).toHaveValue("skills.e");
  await page.getByLabel("角色战斗设计要求").fill("只改 E，保留 Q。");
  const requestPromise = page.waitForRequest((item) => item.method() === "POST" && item.url().endsWith("/api/combat-designer/ai/generate"));
  const scopedSubmit = page.locator(".combat-ai-advanced button.combat-ai-submit");
  await expect(scopedSubmit).toHaveAccessibleName("修改E");
  page.once("dialog", (dialog) => dialog.accept());
  await scopedSubmit.click();
  const aiRequest = await requestPromise;
  expect(aiRequest.postDataJSON().scope).toEqual(["skills.e"]);

  await page.getByRole("button", {name: /^Q/}).click();
  await page.getByLabel("技能描述").fill("用户在生成期间修改的 Q。");
  const proposal = page.getByTestId("ai-proposal-preview");
  await expect(proposal).toContainText("AI 定向修改后的 E 描述。");
  await expect(proposal).toContainText("接受后只更新 E");
  await expect(proposal.getByRole("checkbox")).toHaveCount(0);
  await proposal.getByRole("button", {name: "接受并保存E"}).click();
  await expect(page.getByLabel("技能描述")).toHaveValue("用户在生成期间修改的 Q。");
  const saved = draftStore.getRecord();
  expect(submittedScope).toEqual(["skills.e"]);
  if (!saved) throw new Error("Scoped proposal save did not create a saved draft.");
  expect(saved.kit.skills.e.description).toBe("AI 定向修改后的 E 描述。");
  expect(saved.kit.skills.q.description).toBe("用户在生成期间修改的 Q。");
});

test("bounded auto-repair progress and call limits are clear before submission", async ({page}) => {
  await openMahiru(page);
  const now = new Date().toISOString();
  const runId = "e2e-auto-repair-progress";
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 4,
    workflow_mode: "legacy_full",
    run_id: runId,
    character_id: characterId,
    source_fingerprint: "e2e-fingerprint",
    provider: "deepseek",
    model: "deepseek-flash",
    status: "RUNNING",
    current_stage: "skill_mechanics",
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: "AI_REPAIRING",
      numeric_constellations: "NOT_STARTED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2", core_mechanic: {name: "错拍重录"}},
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: null,
    audits: [
      {
        stage: "skill_mechanics",
        attempt_kind: "INITIAL_GENERATION",
        attempt_index: 1,
        outcome: "FAILED",
        validation_result: "FAIL",
        final_status: "REJECTED",
        provider: "deepseek",
        model: "deepseek-flash",
        response_contract: "combat_skillkit_skill_ir_v2",
        provider_call_status: "RESPONSE_RECEIVED",
        provider_http_status: 200,
        finish_reason: "stop",
        usage: {input_tokens: 1200, output_tokens: 900, total_tokens: 2100},
        output_token_budget: 8192,
      },
      {
        stage: "skill_mechanics",
        attempt_kind: "AI_REPAIR",
        attempt_index: 2,
        attempt_state: "STARTING",
        outcome: "IN_PROGRESS",
        validation_result: "PENDING",
        final_status: "AWAITING_RESPONSE",
        provider: "deepseek",
        model: "deepseek-flash",
        response_contract: "combat_skillkit_skill_ir_v2",
        provider_call_status: "UNKNOWN",
        usage: null,
        output_token_budget: 8192,
      },
    ],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 6,
    manual_resume_call_limit: 1,
    created_at: now,
    updated_at: now,
  };
  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)?(?:\/(?:cancel|resume))?(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && path.endsWith("/generation-runs")) {
      await route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify(run)});
      return;
    }
    if (request.method() === "POST" && path.endsWith("/cancel")) {
      const cancelled = {
        ...run,
        status: "CANCELLED",
        cancel_requested: true,
        stage_status: {...run.stage_status, skill_mechanics: "CANCELLED"},
        error: {
          code: "COMBAT_SKILLKIT_GENERATION_CANCELLED",
          stage: "skill_mechanics",
          reason_code: "USER_CANCELLED_REMAINING_STAGES",
          message: "用户取消了后续阶段；已完成内容仍保留。",
          details: {provider_call_status: "UNKNOWN"},
        },
      };
      Object.assign(run, cancelled);
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(cancelled)});
      return;
    }
    if (path.endsWith(`/${runId}`)) {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(run)});
      return;
    }
    await route.fulfill({status: 404, contentType: "application/json", body: JSON.stringify({error: {code: "NOT_FOUND", message: "任务不存在。"}})});
  });

  await page.locator(".combat-ai-advanced > summary").click();
  const costDetails = page.locator(".combat-ai-cost-details");
  await costDetails.locator(":scope > summary").click();
  await expect(costDetails).toContainText("完整技能组最多 6 次模型调用");
  await expect(costDetails).toContainText("一次有界纠错");
  await expect(costDetails).toContainText("Provider 输入和输出用量结算");
  await page.getByLabel("角色战斗设计要求").fill("验证有界纠错进度状态，不提交真实模型。 ");
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("最多调用模型 6 次");
    await dialog.accept();
  });
  await startFullSkillKitGeneration(page);

  const panel = page.getByTestId("combat-generation-run");
  await expect(panel).toContainText("发现错误，AI 正在自动纠错");
  await expect(panel).toContainText("自动纠错 · 技能机制展开");
  await expect(panel).toContainText("每项失败阶段最多执行一次有界恢复");
  await expect(panel).toContainText("输入 1200 / 输出 900 tokens");
  await page.getByRole("button", {name: "停止后续生成"}).click();
  await expect(panel).toContainText("已取消，已完成阶段保留");
});

test("invalid and incomplete fake responses show errors instead of success", async ({page}) => {
  await installFakeGenerationProvider(page);
  await openMahiru(page);
  await page.locator(".combat-ai-advanced > summary").click();
  const brief = page.getByLabel("角色战斗设计要求");
  const start = async () => {
    page.once("dialog", (dialog) => dialog.accept());
    await startFullSkillKitGeneration(page);
  };
  await brief.fill("__MOCK_EMPTY__");
  await start();
  await expect(page.locator(".combat-designer-shell .notice.error[role='alert']").first()).toContainText("核心玩法概念");
  await expect(page.getByTestId("ai-proposal-preview")).toHaveCount(0);
  await expect(page.getByLabel("属性")).toHaveValue("unresolved");

  await brief.fill("__MOCK_INVALID__");
  await start();
  await expect(page.locator(".combat-run-retained-work")).toContainText("技能设计已保存，部分内容需要继续完善");
  const technicalDetails = page.getByTestId("combat-generation-run").locator(".combat-run-technical");
  await technicalDetails.locator(":scope > summary").click();
  await expect(technicalDetails).toContainText("数值与命座提案未通过严格校验");
  await expect(page.getByTestId("ai-proposal-preview")).toHaveCount(0);
});

test("stage B validation details identify rules and explain manual resume cost", async ({page}) => {
  await installFakeProviderProfile(page);
  const runId = "fake-stage-b-validation-run";
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 2,
    run_id: runId,
    character_id: characterId,
    source_fingerprint: "e2e-fingerprint",
    provider: "deepseek",
    model: "deepseek-flash",
    status: "FAILED",
    current_stage: "skill_mechanics",
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: "FAILED",
      numeric_constellations: "NOT_STARTED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v1", core_mechanic: {name: "已保存构思"}},
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "技能机制展开未通过严格校验；核心玩法阶段已保留。",
      details: {
        response_contract: "combat_skillkit_skill_ir_v1",
        field_paths: ["skills.passive.actions[0]", "states[0]", "states[1]"],
        field_errors: [
          {field_path: "skills.passive.actions[0]", error_type: "value_error", rule_code: "ACTION_UNIT_FORBIDDEN", message: "该动作类型不能声明数值单位。", repairability: "MANUAL_REVIEW_REQUIRED", automatic_repair: "NOT_ATTEMPTED"},
          {field_path: "states[0]", error_type: "value_error", rule_code: "TIMED_STATE_EXIT_FORBIDDEN", message: "定时状态的结束时间由数值阶段提供，不能填写事件退出条件。", repairability: "MANUAL_REVIEW_REQUIRED", automatic_repair: "NOT_ATTEMPTED"},
          {field_path: "states[1]", error_type: "value_error", rule_code: "EVENT_BOUND_STATE_EXIT_REQUIRED", message: "事件状态必须声明明确的退出事件。", repairability: "MANUAL_REVIEW_REQUIRED", automatic_repair: "NOT_ATTEMPTED"},
        ],
      },
    },
    audits: [
      {stage: "core_concept", outcome: "SUCCEEDED", response_contract: "combat_skillkit_concept_ir_v1", provider_http_status: 200, finish_reason: "stop", usage: {input_tokens: 3240, output_tokens: 593, total_tokens: 3833}},
      {stage: "skill_mechanics", outcome: "FAILED", response_contract: "combat_skillkit_skill_ir_v1", provider_http_status: 200, finish_reason: "stop", usage: {input_tokens: 1762, output_tokens: 1446, total_tokens: 3208}},
    ],
    cancel_requested: false,
    resume_available: true,
    resume_count: 0,
    max_provider_calls: 3,
    manual_resume_call_limit: 1,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };

  await page.route("**/api/combat-designer/ai/generation-runs/latest?*", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: "null",
  }));
  await page.route("**/api/combat-designer/ai/generation-runs", (route) => route.fulfill({
    status: 202,
    contentType: "application/json",
    body: JSON.stringify(run),
  }));
  await page.route(`**/api/combat-designer/ai/generation-runs/${runId}`, (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(run),
  }));

  await openMahiru(page);
  await page.getByLabel("角色战斗设计要求").fill("__MOCK_SKILL_SCHEMA_DIAGNOSTICS__");
  page.once("dialog", (dialog) => dialog.accept());
  await page.locator(".combat-ai-submit").first().click();

  const diagnostics = page.getByTestId("combat-generation-run");
  await expect(diagnostics).toContainText("COMBAT_SKILLKIT_SKILL_IR_INVALID");
  await expect(diagnostics).toContainText("skills.passive.actions[0]");
  await expect(diagnostics).toContainText("ACTION_UNIT_FORBIDDEN");
  await expect(diagnostics).toContainText("定时状态的结束时间由数值阶段提供");
  await expect(diagnostics).toContainText("事件状态必须声明明确的退出事件");
  await expect(diagnostics).toContainText("自动修复未执行");
  await expect(diagnostics).toContainText("恢复会重新请求当前失败阶段");
  await expect(diagnostics).toContainText("已保存构思");
  await expect(page.getByTestId("ai-proposal-preview")).toHaveCount(0);
});

test("saved Stage B field diagnostics show known rules and disclose missing legacy detail", async ({page}) => {
  await installFakeProviderProfile(page);
  const runId = "fake-stage-b-validation-run";
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 2,
    run_id: runId,
    character_id: characterId,
    source_fingerprint: "e2e-fingerprint",
    provider: "deepseek",
    model: "deepseek-flash",
    status: "FAILED",
    current_stage: "skill_mechanics",
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: "FAILED",
      numeric_constellations: "NOT_STARTED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v1", core_mechanic: {name: "已保存构思"}},
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "技能机制展开未通过严格校验；核心玩法阶段已保留。",
      details: {
        response_contract: "combat_skillkit_skill_ir_v1",
        field_paths: ["skills.passive.actions[0]", "states[0]", "states[1]"],
        field_errors: [
          {field_path: "skills.passive.actions[0]", error_type: "value_error", rule_code: "ACTION_UNIT_FORBIDDEN", message: "该动作类型不能声明数值单位。", repairability: "MANUAL_REVIEW_REQUIRED", automatic_repair: "NOT_ATTEMPTED"},
          {field_path: "states[0]", error_type: "value_error"},
          {field_path: "states[1]", error_type: "value_error", rule_code: "EVENT_BOUND_STATE_EXIT_REQUIRED", message: "事件状态必须声明明确的退出事件。", repairability: "MANUAL_REVIEW_REQUIRED", automatic_repair: "NOT_ATTEMPTED"},
        ],
      },
    },
    audits: [
      {stage: "core_concept", outcome: "SUCCEEDED", response_contract: "combat_skillkit_concept_ir_v1", provider_http_status: 200, finish_reason: "stop", usage: {input_tokens: 3240, output_tokens: 593, total_tokens: 3833}},
      {stage: "skill_mechanics", outcome: "FAILED", response_contract: "combat_skillkit_skill_ir_v1", provider_http_status: 200, finish_reason: "stop", usage: {input_tokens: 1762, output_tokens: 1446, total_tokens: 3208}},
    ],
    cancel_requested: false,
    resume_available: true,
    resume_count: 0,
    max_provider_calls: 3,
    manual_resume_call_limit: 1,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };

  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)?(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/latest")) {
      await route.fulfill({status: 200, contentType: "application/json", body: "null"});
    } else if (request.method() === "POST" && path.endsWith("/generation-runs")) {
      await route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify(run)});
    } else if (path.endsWith(`/${runId}`)) {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(run)});
    } else {
      await route.fulfill({status: 404, contentType: "application/json", body: JSON.stringify({error: {code: "COMBAT_SKILLKIT_RUN_NOT_FOUND", message: "任务不存在。"}})});
    }
  });

  await openMahiru(page);
  await page.getByLabel("角色战斗设计要求").fill("__MOCK_SKILL_SCHEMA_DIAGNOSTICS__");
  page.once("dialog", (dialog) => dialog.accept());
  await page.locator(".combat-ai-submit").first().click();

  const diagnostics = page.getByTestId("combat-generation-run");
  await expect(diagnostics).toContainText("COMBAT_SKILLKIT_SKILL_IR_INVALID");
  await expect(diagnostics).toContainText("skills.passive.actions[0]");
  await expect(diagnostics).toContainText("该动作类型不能声明数值单位");
  await expect(diagnostics).toContainText("states[0]");
  await expect(diagnostics).toContainText("原任务未保存具体规则说明");
  await expect(diagnostics).toContainText("EVENT_BOUND_STATE_EXIT_REQUIRED");
  await expect(diagnostics).toContainText("自动修复未执行");
  await expect(diagnostics).toContainText("恢复会重新请求当前失败阶段");
  await expect(diagnostics).toContainText("已保存构思");
  await expect(page.getByTestId("ai-proposal-preview")).toHaveCount(0);
});

test("legacy Stage C failure explains why it cannot be replayed offline", async ({page}) => {
  await installFakeProviderProfile(page);
  const runId = "legacy-growth-anchor-run";
  const characterResponse = await page.request.get(
    `/api/combat-designer/characters/${characterId}`,
  );
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json();
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 2,
    run_id: runId,
    character_id: characterId,
    source_fingerprint: character.source_fingerprint,
    provider: "deepseek",
    model: "deepseek-flash",
    status: "FAILED",
    current_stage: "numeric_constellations",
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: "SUCCEEDED",
      numeric_constellations: "FAILED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v1", core_mechanic: {name: "采样·错拍·重录"}},
    skill_proposal: {schema_version: "combat_skillkit_skill_ir_v1", skills: {q: {name: "合成机制"}}},
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: "COMBAT_SKILLKIT_NUMERIC_IR_INVALID",
      stage: "numeric_constellations",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "数值与命座提案未通过严格校验；A、B 阶段成果仍然保留。",
      details: {
        response_contract: "combat_skillkit_numeric_ir_v1",
        field_paths: ["growth_anchors"],
        field_errors: [{field_path: "growth_anchors", error_type: "value_error"}],
        diagnostic_artifact_status: "NOT_SAVED",
      },
    },
    audits: [
      {stage: "core_concept", outcome: "SUCCEEDED", response_contract: "combat_skillkit_concept_ir_v1", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 3240, output_tokens: 593, total_tokens: 3833}},
      {stage: "skill_mechanics", outcome: "SUCCEEDED", response_contract: "combat_skillkit_skill_ir_v1", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 1905, output_tokens: 1234, total_tokens: 3139}},
      {stage: "numeric_constellations", outcome: "FAILED", response_contract: "combat_skillkit_numeric_ir_v1", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 3728, output_tokens: 693, total_tokens: 4421}},
    ],
    cancel_requested: false,
    resume_available: true,
    resume_count: 0,
    max_provider_calls: 3,
    manual_resume_call_limit: 1,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };

  await page.route("**/api/combat-designer/ai/generation-runs/latest?*", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(run),
  }));
  await page.route(`**/api/combat-designer/ai/generation-runs/${runId}`, (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(run),
  }));

  await openMahiru(page);
  const diagnostics = page.getByTestId("combat-generation-run");
  await expect(diagnostics).toContainText("growth_anchors");
  await expect(diagnostics).toContainText("原任务未保存具体规则说明");
  await expect(diagnostics).toContainText("本次失败没有可用的离线响应副本");
  await expect(page.getByRole("button", {name: "离线重放此阶段（不调用模型）"})).toHaveCount(0);
});

test("saved Stage C artifact offers local replay without a Provider call", async ({page}) => {
  await installFakeProviderProfile(page);
  const runId = "saved-numeric-response-run";
  const characterResponse = await page.request.get(
    `/api/combat-designer/characters/${characterId}`,
  );
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json();
  const failedRun: CombatSkillKitGenerationRunV2 = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 3,
    run_id: runId,
    character_id: characterId,
    source_fingerprint: character.source_fingerprint,
    provider: "deepseek",
    model: "deepseek-flash",
    status: "FAILED",
    current_stage: "numeric_constellations",
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: "SUCCEEDED",
      numeric_constellations: "FAILED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2", core_mechanic: {name: "构思已保存", mechanic_features: ["state_lifecycle"]}},
    skill_proposal: {schema_version: "combat_skillkit_skill_ir_v2", skills: {q: {name: "技能已保存"}}},
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: "COMBAT_SKILLKIT_NUMERIC_IR_INVALID",
      stage: "numeric_constellations",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "数值与命座提案未通过严格校验；A、B 阶段成果仍然保留。",
      details: {
      response_contract: "combat_skillkit_numeric_ir_v2",
        field_paths: ["growth_curve_overrides[0].anchors"],
        field_errors: [{field_path: "growth_curve_overrides[0].anchors", error_type: "value_error", rule_code: "GROWTH_ANCHOR_LEVELS_INVALID", message: "自定义曲线必须分别提供等级 6、12、15 的锚点，不能重复或缺失。", expected_type: "包含等级 6、12、15 的锚点列表", actual_type: "array", repairability: "MANUAL_REVIEW_REQUIRED", automatic_repair: "NOT_ATTEMPTED"}],
        diagnostic_artifact_id: "0123456789abcdef0123456789abcdef",
        diagnostic_artifact_status: "AVAILABLE",
        diagnostic_artifact_expires_at: "2026-11-09T00:00:00+00:00",
      },
    },
    audits: [
      {stage: "core_concept", outcome: "SUCCEEDED", response_contract: "combat_skillkit_concept_ir_v2", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 900, output_tokens: 500, total_tokens: 1400}, output_token_budget: 3072},
      {stage: "skill_mechanics", outcome: "SUCCEEDED", response_contract: "combat_skillkit_skill_ir_v2", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 800, output_tokens: 900, total_tokens: 1700}, output_token_budget: 8192},
      {stage: "numeric_constellations", outcome: "FAILED", response_contract: "combat_skillkit_numeric_ir_v2", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 1000, output_tokens: 500, total_tokens: 1500}, output_token_budget: 8192},
    ],
    cancel_requested: false,
    resume_available: true,
    resume_count: 0,
    max_provider_calls: 3,
    manual_resume_call_limit: 1,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };
  let currentRun: CombatSkillKitGenerationRunV2 = failedRun;
  let replayRequests = 0;
  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)?(?:\/replay-stage(?:-c)?)?(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/latest")) {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(currentRun)});
    } else if (request.method() === "POST" && (path.endsWith("/replay-stage") || path.endsWith("/replay-stage-c"))) {
      replayRequests += 1;
      expect(request.postDataJSON()).toEqual({stage: "numeric_constellations"});
      currentRun = {
        ...failedRun,
        status: "SUCCEEDED",
        current_stage: "human_review",
        stage_status: {...failedRun.stage_status, numeric_constellations: "SUCCEEDED", compile: "SUCCEEDED", mechanism_validation: "SUCCEEDED", human_review: "REVIEW_REQUIRED"},
        numeric_proposal: {schema_version: "combat_skillkit_numeric_ir_v2", growth_curve_overrides: []},
        error: null,
      };
      await route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify({...currentRun, status: "QUEUED", current_stage: "compile"})});
    } else {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(currentRun)});
    }
  });

  await openMahiru(page);
  const diagnostics = page.getByTestId("combat-generation-run");
  await expect(diagnostics).toContainText("本机加密保存");
  await expect(diagnostics).toContainText("期望：包含等级 6、12、15 的锚点列表 · 实际：array");
  await diagnostics.locator(".combat-run-technical > summary").click();
  await expect(page.getByRole("button", {name: "离线重放此阶段（不调用模型）"})).toBeVisible();
  await page.getByRole("button", {name: "离线重放此阶段（不调用模型）"}).click();
  await expect(diagnostics).toContainText("SUCCEEDED");
  await expect(page.getByText("没有调用模型")).toBeVisible();
  expect(replayRequests).toBe(1);
});

test("saved Authoring IR v1 Stage B response restores the aliased basic attack without a Provider call", async ({page}, testInfo) => {
  const runId = "saved-authoring-v1-stage-b-run";
  const now = new Date().toISOString();
  const makeDraft = (revision: number, includeBasicAttack: boolean) => {
    const skills: Record<string, {name: string; description: string; trigger: string; actions: string[]}> = {
      passive: {name: "霜痕", description: "记录合法命中。", trigger: "被动触发时。", actions: ["记录一次命中。"]},
      e: {name: "寒锋", description: "建立短时窗口。", trigger: "主动使用时。", actions: ["建立窗口。"]},
      q: {name: "凝霜", description: "消耗窗口兑现爆发。", trigger: "窗口有效时。", actions: ["消耗窗口。"]},
      support: {name: "协同入场", description: "切入后衔接队伍。", trigger: "合法切换时。", actions: ["提供一次协同。"]},
    };
    if (includeBasicAttack) {
      skills.basic_attack = {name: "霜刃", description: "普通攻击建立节奏。", trigger: "普通攻击命中时。", actions: ["造成普通攻击。"]};
    }
    const issues = [
      ...(includeBasicAttack ? [] : [{field_path: "skills.basic_attack", rule_code: "FIELD_REQUIRED", message: "basic_attack 技能尚未生成。"}]),
      ...[1, 2, 3, 4, 5, 6].map((index) => ({field_path: `numeric.constellations[${index - 1}]`, rule_code: "FIELD_REQUIRED", message: `C${index} 尚未完成。` })),
      {field_path: "numeric.values", rule_code: "FIELD_REQUIRED", message: "数值尚未设计。"},
    ];
    return {
      draft_id: "synthetic-mahiru-authoring-draft",
      revision,
      created_at: now,
      updated_at: now,
      draft_status: "PARTIAL_DRAFT",
      product_status: "NEEDS_AI_COMPLETION",
      mechanism_status: "WITH_GAPS",
      canon_finalized: false,
      current_formal_combat_design: null,
      formal_design_read_error: null,
      source_compatibility: {
        status: "MATCH",
        editor_available: true,
        can_reassociate: false,
        changed_fields: [],
        unverified_current_fields: [],
        run_source_matches_current: true,
        draft_source_matches_current: true,
        formal_design_association: "NO_FORMAL_DESIGN",
        formal_design_id: null,
        formal_design_source_draft_id: null,
        formal_design_source_revision: null,
      },
      missing_slots: includeBasicAttack ? [] : ["basic_attack"],
      completion_plan: {missing_core_concept: false, missing_skill_slots: includeBasicAttack ? [] : ["basic_attack"], needs_constellations: true, needs_numeric_values: true, needs_numeric: true},
      validation: {contract: "combat_authoring_draft_v1", status: "INCOMPLETE", revision, issues},
      draft: {
        schema_version: "combat_authoring_draft_v1",
        run_id: runId,
        source_artifact_id: "synthetic-encrypted-response",
        character_name: "真昼",
        creative_brief: "受控浏览器恢复测试。",
        combat_identity: {element: "frost", combat_profession: "assault", team_role: "main_dps"},
        core_concept: {schema_version: "combat_skillkit_concept_ir_v2", core_mechanic: {name: "合成构思"}},
        skills,
        mechanism_notes: [],
        states: [],
        mechanism_gap: true,
        r_status: "NO_SKILL",
        numeric: {schema_version: "combat_authoring_numeric_ir_v1", values: [], constellations: [], rotations: []},
        stage_c_proposal: null,
        standard_growth_curve: null,
        skill_growth_curves: {},
        finalization: null,
      },
    };
  };
  const failedRun: CombatSkillKitGenerationRunV2 = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 4,
    workflow_mode: "legacy_full",
    run_id: runId,
    character_id: characterId,
    brief: "受控 Stage B 恢复测试。",
    source_fingerprint: "synthetic-source-fingerprint",
    provider: "deepseek",
    model: "deepseek-flash",
    status: "FAILED",
    current_stage: "skill_mechanics",
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "FAILED", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"},
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2", core_mechanic: {name: "已保存的合成构思"}},
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "首次提案与一次纠错均未通过技能槽校验；已成功的核心玩法阶段仍保留。",
      details: {
        response_contract: "combat_skillkit_authoring_ir_v1",
        field_paths: ["skills.basic_attack"],
        field_errors: [{field_path: "skills.basic_attack", error_type: "stage_b_slot_validation_error", rule_code: "SKILL_SLOT_REQUIRED", message: "缺少必备技能槽。", actual_type: "missing"}],
        automatic_repair_status: "FAILED",
        automatic_repair_attempts: 1,
        diagnostic_artifact_id: "0123456789abcdef0123456789abcdef",
        diagnostic_artifact_status: "AVAILABLE",
        diagnostic_artifact_stage: "skill_mechanics",
        diagnostic_artifact_truncated: false,
      },
    },
    audits: [
      {stage: "core_concept", outcome: "SUCCEEDED", response_contract: "combat_skillkit_concept_ir_v2", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 900, output_tokens: 500, total_tokens: 1400}},
      {stage: "skill_mechanics", outcome: "FAILED", response_contract: "combat_skillkit_authoring_ir_v1", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 1800, output_tokens: 650, total_tokens: 2450}},
      {stage: "skill_mechanics", outcome: "FAILED", response_contract: "combat_skillkit_authoring_ir_v1", provider_http_status: 200, attempt_count: 1, retry_count: 0, finish_reason: "stop", usage: {input_tokens: 2600, output_tokens: 600, total_tokens: 3200}},
    ],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 6,
    manual_resume_call_limit: 1,
    created_at: now,
    updated_at: now,
  };
  let currentRun = {...failedRun, resume_available: true};
  let currentDraft = makeDraft(1, false);
  let replayRequests = 0;
  let generationRequests = 0;

  await page.route("**/api/settings/llm", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      schema_version: "web-llm-provider-settings/0.1",
      configuration_source: "user_settings",
      configuration_status: "ready",
      provider: "deepseek",
      model: "deepseek-flash",
      base_url: "https://api.deepseek.com",
      api_key_configured: true,
      api_key_masked: "••••••••",
      credential_source: "user_settings",
      error_code: null,
      providers: [],
    }),
  }));
  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)*(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/authoring-draft")) {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(currentDraft)});
    } else if (path.endsWith("/latest")) {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(currentRun)});
    } else if (request.method() === "POST" && path.endsWith("/replay-stage")) {
      replayRequests += 1;
      expect(request.postDataJSON()).toEqual({stage: "skill_mechanics"});
      currentRun = {
        ...failedRun,
        status: "FAILED",
        current_stage: "numeric_constellations",
        stage_status: {...failedRun.stage_status, skill_mechanics: "SUCCEEDED", numeric_constellations: "FAILED"},
        skill_proposal: {schema_version: "combat_skillkit_skill_ir_v2", skills: {basic_attack: {name: "合成普攻"}, r: {status: "NO_SKILL"}}},
        error: {
          code: "COMBAT_SKILLKIT_OFFLINE_REPLAY_SUCCEEDED",
          stage: "numeric_constellations",
          reason_code: "OFFLINE_REPLAY_STAGE_ACCEPTED",
          message: "已保存响应通过离线校验；下一阶段未自动运行，也没有调用模型。",
          details: {offline_replay_status: "SUCCEEDED", offline_replay_provider_call_status: "NOT_CALLED", next_stage: "numeric_constellations"},
        },
        resume_available: true,
      };
      currentDraft = makeDraft(2, true);
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(currentRun)});
    } else if (request.method() === "POST" && path.endsWith("/generation-runs")) {
      generationRequests += 1;
      await route.fulfill({status: 500, contentType: "application/json", body: JSON.stringify({error: "unexpected generation request"})});
    } else {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(currentRun)});
    }
  });

  await openMahiru(page);
  const diagnostics = page.getByTestId("combat-generation-run");
  await expect(page.getByTestId("current-authoring-validation")).toContainText("8 项未通过");
  await expect(diagnostics).toContainText("skills.basic_attack");
  const history = diagnostics.locator(".combat-run-history");
  if (!(await history.evaluate((node) => (node as HTMLDetailsElement).open))) {
    await history.locator(":scope > summary").click();
  }
  await expect(history).toHaveJSProperty("open", true);
  await diagnostics.locator(".combat-run-technical > summary").click();
  const replayButton = page.getByRole("button", {name: "离线重放此阶段（不调用模型）"});
  await expect(page.getByRole("button", {name: "仅重试技能机制展开"})).toBeVisible();
  await expect(replayButton).toBeVisible();
  await replayButton.click();

  await expect(page.getByText("已离线验证保存的阶段响应；后续阶段没有自动运行，也没有调用模型。 ")).toBeVisible();
  await expect(page.getByTestId("current-authoring-validation")).toContainText("7 项未通过");
  await expect(page.getByText("skills.basic_attack")).toHaveCount(0);
  expect(replayRequests).toBe(1);
  expect(generationRequests).toBe(0);
  await page.screenshot({path: testInfo.outputPath("stage-b-recovery.png"), fullPage: true});
});

test("saved Stage B mechanic failure retries only that run with a controlled Provider profile", async ({page}, testInfo) => {
  // Protect real drafts/Canon: every mutation is blocked unless handled below.
  await page.route("**/api/**", async (route) => {
    if (route.request().method() === "GET") await route.fallback();
    else await route.fulfill({status: 500, body: "Unexpected mutation in read-only UI test"});
  });
  await installFakeProviderProfile(page);
  const runId = "synthetic-mechanic-contract-recovery";
  const sourceResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  expect(sourceResponse.ok()).toBeTruthy();
  const source = await sourceResponse.json();
  const core = {schema_version: "combat_skillkit_concept_ir_v2", core_mechanic: {name: "保留的合成核心构思"}};
  const fields = [
    "skills.passive.actions[0].machine_event", "skills.passive.modes[0].actions[0].machine_event",
    "skills.e.actions[0].machine_event", "skills.e.modes[0].actions[0].machine_event",
    "skills.e.modes[0].actions[1].machine_event", "skills.q.actions[0].machine_event",
    "skills.q.actions[1].machine_event", "skills.passive.actions[0].kind", "skills.support.actions[0].kind",
  ];
  let run: CombatSkillKitGenerationRunV2 = {
    schema_version: "combat-skillkit-generation-run/2.0", pipeline_version: 4,
    run_id: runId, character_id: characterId, source_fingerprint: source.source_fingerprint,
    provider: "deepseek", model: "deepseek-flash", status: "FAILED", current_stage: "skill_mechanics",
    stage_status: {core_concept: "SUCCEEDED", skill_mechanics: "FAILED", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"},
    core_proposal: core, skill_proposal: null, numeric_proposal: null, final_kit: null,
    error: {code: "COMBAT_SKILLKIT_SKILL_IR_INVALID", stage: "skill_mechanics", reason_code: "STAGE_RESPONSE_SCHEMA_INVALID", message: "技能机制事件校验未通过，已保存的核心构思仍保留。", details: {
      response_contract: "combat_skillkit_authoring_ir_v1", automatic_repair_status: "FAILED",
      field_paths: fields,
      field_errors: fields.map((field_path) => ({field_path, rule_code: field_path.endsWith("kind") ? "RESOURCE_DIRECTION_CONFLICT" : "ACTION_EVENT_UNSUPPORTED", message: field_path.endsWith("kind") ? "Stage A/B 资源槽位职责冲突；不能改写 Stage A。" : "动作事件组合没有对应消费者。"})),
    }},
    audits: [], cancel_requested: false, resume_available: true, resume_count: 0,
    max_provider_calls: 6, manual_resume_call_limit: 1, created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  let resumeCalls = 0;
  let startCalls = 0;
  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)*(?:\?.*)?$/, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/authoring-draft")) {
      await route.fulfill({status: 404, contentType: "application/json", body: JSON.stringify({error: {code: "COMBAT_SKILLKIT_DRAFT_NOT_FOUND", message: "合成任务无编辑草稿"}})});
      return;
    }
    if (route.request().method() === "POST" && path.endsWith("/resume")) {
      expect(path).toBe(`/api/combat-designer/ai/generation-runs/${runId}/resume`);
      resumeCalls += 1;
      run = {...run, resume_available: false, resume_count: 1};
    } else if (route.request().method() === "POST") {
      startCalls += 1;
      await route.fulfill({status: 500, body: "Must not start a new generation"});
      return;
    }
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(run)});
  });
  await openMahiru(page);
  const diagnostics = page.getByTestId("combat-generation-run");
  await expect(diagnostics).toBeAttached();
  const history = page.locator(".combat-workbench-history");
  if (await history.count()) await history.locator(":scope > summary").click();
  await diagnostics.locator(".combat-run-technical > summary").click();
  await expect(diagnostics).toContainText("保留的合成核心构思");
  for (const field of fields) await expect(diagnostics).toContainText(field);
  const retry = page.getByRole("button", {name: "仅重试技能机制展开"});
  await expect(retry).toBeEnabled();
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("已完成的步骤不会重跑");
    await dialog.accept();
  });
  await retry.click();
  await expect.poll(() => resumeCalls).toBe(1);
  await expect(diagnostics).toContainText("保留的合成核心构思");
  expect(run.core_proposal).toEqual(core);
  expect(run.stage_status.numeric_constellations).toBe("NOT_STARTED");
  expect(startCalls).toBe(0);
  await page.screenshot({path: testInfo.outputPath("stage-b-mechanic-recovery.png"), fullPage: true});
});

test("missing real Provider configuration disables AI generation without a Mock fallback", async ({page}) => {
  page.setDefaultTimeout(20_000);
  let generationRequests = 0;
  await page.route("**/api/settings/llm", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      schema_version: "web-llm-provider-settings/0.1",
      configuration_source: "unconfigured",
      configuration_status: "needs_configuration",
      provider: null,
      model: null,
      base_url: null,
      api_key_configured: false,
      api_key_masked: null,
      credential_source: "missing",
      error_code: null,
      providers: [],
    }),
  }));
  await page.route("**/api/combat-designer/ai/generation-runs", (route) => {
    generationRequests += 1;
    return route.abort();
  });
  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByTestId("combat-creative-brief-provider-status")).toContainText("未配置可用的真实模型");
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20_000});
  await page.getByLabel("角色战斗设计要求").fill("设计完整的角色技能组。 ");
  await expect(page.locator(".combat-ai-submit").first()).toBeDisabled();
  expect(generationRequests).toBe(0);
});

test("an in-flight response cannot replace edits and native select remains keyboard accessible", async ({page}) => {
  await installFakeGenerationProvider(page, 1500);
  await openMahiru(page);
  await page.locator(".combat-ai-advanced > summary").click();
  await page.getByLabel("角色战斗设计要求").fill("完整技能组设计");
  await page.getByLabel("AI 修改范围").selectOption("all");
  page.once("dialog", (dialog) => dialog.accept());
  await startFullSkillKitGeneration(page);
  await expect(page.getByRole("button", {name: "AI 处理中…"})).toBeVisible();

  await page.getByRole("tab", {name: "技能编辑"}).click();
  await page.getByRole("button", {name: /^Q/}).click();
  const description = page.getByLabel("技能描述");
  await description.fill("生成等待期间的用户编辑。");
  await expect(page.getByTestId("ai-proposal-preview")).toBeVisible();
  await expect(description).toHaveValue("生成等待期间的用户编辑。");
  await expect(page.getByText("生成期间草稿有修改")).toBeVisible();

  const status = page.locator(".combat-skill-form select").first();
  await status.selectOption("DEFINED");
  await status.focus();
  await status.press("ArrowDown");
  await expect(status).toHaveValue("UNRESOLVED");
  await status.press("ArrowUp");
  await expect(status).toHaveValue("DEFINED");
  const optionStyle = await page.locator(".combat-designer-shell select option[value='UNRESOLVED']").evaluate((element) => {
    const style = getComputedStyle(element);
    return {foreground: style.color, background: style.backgroundColor};
  });
  expect(optionStyle.foreground).toBe("rgb(27, 36, 48)");
  expect(optionStyle.background).toBe("rgb(240, 242, 245)");
});

test("failed live generation presents safe provider and response diagnostics", async ({page}) => {
  await openMahiru(page);
  await page.route("**/api/combat-designer/ai/generation-runs", (route) => route.fulfill({
    status: 202,
    contentType: "application/json",
    body: JSON.stringify({
      schema_version: "combat-skillkit-generation-run/2.0",
      pipeline_version: 2,
      run_id: "e2e-malformed-run",
      character_id: characterId,
      source_fingerprint: "e2e-fingerprint",
      provider: "deepseek",
      model: "deepseek-flash",
      status: "FAILED",
      current_stage: "core_concept",
      stage_status: {core_concept: "FAILED", skill_mechanics: "NOT_STARTED", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"},
      core_proposal: null,
      skill_proposal: null,
      numeric_proposal: null,
      final_kit: null,
      error: {code: "COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED", stage: "core_concept", reason_code: "OUTPUT_TRUNCATED", message: "模型已返回内容，但核心玩法构思阶段因输出长度限制被截断；已完成阶段保留，没有自动重试。", details: {failure_category: "response_contract", response_contract: "combat_skillkit_concept_ir_v1", provider_http_status: 200, provider_call_status: "RESPONSE_RECEIVED", finish_reason: "length", attempt_count: 1, retry_count: 0, usage: {input_tokens: 4223, output_tokens: 6144, total_tokens: 10367}}},
      audits: [{stage: "core_concept", outcome: "FAILED", response_contract: "combat_skillkit_concept_ir_v1", provider: "deepseek", model: "deepseek-flash", provider_http_status: 200, provider_request_id: "ds-req-safe-001", provider_call_status: "RESPONSE_RECEIVED", attempt_count: 1, retry_count: 0, finish_reason: "length", usage: {input_tokens: 4223, output_tokens: 6144, total_tokens: 10367}, output_token_budget: 2048}],
      cancel_requested: false,
      resume_available: true,
      resume_count: 0,
      max_provider_calls: 3,
      manual_resume_call_limit: 1,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }),
  }));
  await page.route("**/api/combat-designer/ai/generation-runs/e2e-malformed-run", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      schema_version: "combat-skillkit-generation-run/2.0",
      pipeline_version: 2,
      run_id: "e2e-malformed-run",
      character_id: characterId,
      source_fingerprint: "e2e-fingerprint",
      provider: "deepseek",
      model: "deepseek-flash",
      status: "FAILED",
      current_stage: "core_concept",
      stage_status: {core_concept: "FAILED", skill_mechanics: "NOT_STARTED", numeric_constellations: "NOT_STARTED", compile: "NOT_STARTED", mechanism_validation: "NOT_STARTED", human_review: "NOT_STARTED"},
      core_proposal: null,
      skill_proposal: null,
      numeric_proposal: null,
      final_kit: null,
      error: {code: "COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED", stage: "core_concept", reason_code: "OUTPUT_TRUNCATED", message: "模型已返回内容，但核心玩法构思阶段因输出长度限制被截断；已完成阶段保留，没有自动重试。", details: {failure_category: "response_contract", response_contract: "combat_skillkit_concept_ir_v1", provider_http_status: 200, provider_call_status: "RESPONSE_RECEIVED", finish_reason: "length", attempt_count: 1, retry_count: 0, usage: {input_tokens: 4223, output_tokens: 6144, total_tokens: 10367}}},
      audits: [{stage: "core_concept", outcome: "FAILED", response_contract: "combat_skillkit_concept_ir_v1", provider: "deepseek", model: "deepseek-flash", provider_http_status: 200, provider_request_id: "ds-req-safe-001", provider_call_status: "RESPONSE_RECEIVED", attempt_count: 1, retry_count: 0, finish_reason: "length", usage: {input_tokens: 4223, output_tokens: 6144, total_tokens: 10367}, output_token_budget: 2048}],
      cancel_requested: false,
      resume_available: true,
      resume_count: 0,
      max_provider_calls: 3,
      manual_resume_call_limit: 1,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }),
  }));

  await page.getByLabel("角色战斗设计要求").fill("用安全回执验证诊断面板。 ");
  await page.locator(".combat-ai-advanced > summary").click();
  page.once("dialog", (dialog) => dialog.accept());
  await startFullSkillKitGeneration(page);

  await expect(page.locator(".combat-designer-shell .notice.error[role='alert']"))
    .toContainText("模型已返回内容");
  const diagnostics = page.getByTestId("combat-generation-run");
  await expect(diagnostics).toContainText("COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED");
  await diagnostics.locator(".combat-run-technical > summary").click();
  await expect(diagnostics).toContainText("deepseek / deepseek-flash");
  await expect(diagnostics).toContainText("OUTPUT_TRUNCATED");
  await expect(diagnostics).toContainText("HTTP 200");
  await expect(diagnostics).toContainText("输入 4223 / 输出 6144 tokens");
  await expect(diagnostics).toContainText("ds-req-safe-001");
  await expect(diagnostics).not.toContainText("Authorization");
});

test("unstructured HTTP 500 is shown in Chinese without claiming zero Provider calls", async ({page}) => {
  await openMahiru(page);
  await page.route("**/api/combat-designer/ai/generation-runs", (route) => route.fulfill({
    status: 500,
    contentType: "text/plain",
    body: "upstream connection closed",
  }));

  await page.getByLabel("角色战斗设计要求").fill("完整技能组离线错误状态验收。 ");
  await page.locator(".combat-ai-advanced > summary").click();
  page.once("dialog", (dialog) => dialog.accept());
  await startFullSkillKitGeneration(page);

  const alert = page.locator(".combat-designer-shell .notice.error[role='alert']").first();
  await expect(alert).toContainText("服务返回 HTTP 500");
  await expect(alert).toContainText("Provider 是否已调用未知");
  await expect(page.getByTestId("ai-proposal-preview")).toHaveCount(0);
  const diagnostics = page.getByTestId("combat-ai-error-diagnostics");
  await diagnostics.locator("summary").click();
  await expect(diagnostics).toContainText("HTTP_ERROR · http");
  await expect(diagnostics).toContainText("调用次数未知，重试次数未知");
  await expect(diagnostics).toContainText("Provider HTTP 未知");
});

test("generic mechanic rules and their deterministic trace are visible in the workbench", async ({page}) => {
  page.setDefaultTimeout(20_000);
  const response = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  expect(response.ok()).toBeTruthy();
  const character = await response.json() as {
    schema_version: string;
    character_id: string;
    source_fingerprint: string;
    kit: CombatSkillKitV2;
    character_context: Record<string, unknown>;
    display_name: string;
  };
  const kit = structuredClone(character.kit);
  kit.mechanic_program = {
    schema_version: "generic_mechanic_program_v1",
    owner_actor_id: kit.character_id,
    states: [{state_id: "ordered_samples", state_type: "ordered_sequence", lifecycle: "persistent", capacity_parameter_id: "sample_cap", overflow_policy: "reject", retain_source: true}],
    parameters: {sample_cap: 3, followup_damage: 25},
    parameter_units: {sample_cap: "count", followup_damage: "percent_atk"},
    parameter_level_scaling: {},
    parameter_skill_slots: {},
    resources: [],
    rules: [{
      rule_id: "record_and_settle",
      event_type: "direct_hit",
      conditions: [],
      operations: [
        {operation_id: "append_sample", operation: "sequence_append", state_id: "ordered_samples", source_field: "event_id"},
        {operation_id: "emit_followup", operation: "emit_effect", effect: {effect_id: "sample_followup", effect_type: "additional_damage", target: "target", amount_parameter_id: "followup_damage", unit: "percent_atk", once_per_source_action: true}},
      ],
      actor_scope: "owner",
      priority: 0,
      dedupe_scope: "event",
      max_triggers: 32,
    }],
    constellation_modifiers: [],
    capability_gaps: [],
    represented_feature_ids: ["ordered_sampling"],
  };
  kit.validation_metadata = {
    ...kit.validation_metadata,
    mechanism_execution: {
      status: "STRUCTURED_AWAITING_TRACE",
      requested_features: ["ordered_sampling"],
      unsupported_features: [],
      capability_gaps: [],
      unmapped_action_paths: [],
      experimental_prerequisites: [],
      simulation_scope: "DISCRETE_RULE_EVENTS_ONLY",
    },
  };

  await page.route(`**/api/combat-designer/characters/${characterId}`, (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({...character, kit}),
  }));
  const requestLog: {simulationPayload: Record<string, unknown> | null} = {simulationPayload: null};
  await page.route("**/api/combat-designer/simulate", async (route) => {
    requestLog.simulationPayload = route.request().postDataJSON() as Record<string, unknown>;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema_version: "combat-skillkit-simulation/2.0",
        status: "COMPLETED_WITH_SCENARIO_INPUTS",
        support_meter: {value: 0, cap: 100},
        events: [],
        generic_mechanic: {
          status: "COMPLETED",
          traces_by_actor: {
            [characterId]: {
              schema_version: "generic_mechanic_trace/1.0",
              status: "EXECUTED",
              events: [{event_id: "hit_1", event_type: "direct_hit", status: "ACCEPTED", provenance_status: "simulator_accepted", rules: [{rule_id: "record_and_settle", status: "APPLIED"}]}],
              states: {ordered_samples: {items: [{value: "hit_1"}]}},
              resources: {},
              effects: [{effect_id: "sample_followup", amount: 25}],
              scheduled_effects: [],
              constellation_modifications: [],
              capability_gaps: [],
            },
          },
        },
      }),
    });
  });

  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20_000});
  await page.getByRole("tab", {name: "机制逻辑图"}).click();
  await expect(page.getByTestId("generic-mechanic-program")).toContainText("generic_mechanic_program_v1");
  await expect(page.getByTestId("generic-mechanic-rule")).toContainText("record_and_settle");
  await expect(page.getByTestId("generic-mechanic-rule")).toContainText("direct_hit");
  await expect(page.getByTestId("generic-mechanic-rule")).toContainText("append_sample");

  await page.getByRole("tab", {name: "配队推演"}).click();
  await page.getByLabel(/离散事件序列/).fill(JSON.stringify([
    {kind: "use_skill", actor_id: characterId, skill_id: "e", at_ms: 0, source_action_id: "e1", target_id: "enemy"},
    {kind: "direct_hit", actor_id: characterId, source_action_id: "e1", cause_damage_id: "d1", at_ms: 1, target_id: "enemy", legal: true},
  ]));
  await page.getByRole("button", {name: "运行确定性推演"}).click();
  await expect(page.getByTestId("generic-mechanic-trace")).toContainText("EXECUTED");
  await expect(page.getByTestId("generic-mechanic-trace")).toContainText("simulator_accepted");
  await expect(page.getByTestId("generic-mechanic-trace")).toContainText("sample_followup");
  expect(requestLog.simulationPayload).not.toBeNull();
  const submittedKits = requestLog.simulationPayload!.kits as Array<{mechanic_program?: Record<string, unknown>}>;
  expect(submittedKits[0].mechanic_program?.schema_version).toBe("generic_mechanic_program_v1");
});
