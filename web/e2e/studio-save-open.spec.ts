import {expect, test} from "@playwright/test";
import type {CombatSkillKitV2} from "../lib/api/types";

test("offline Studio draft edits remain checkable in the current workflow", async ({page}) => {
  await page.goto("/studio");
  await page.getByRole("button", {name: "加载示例需求"}).click();
  await page.getByRole("button", {name: "生成角色"}).click();
  await expect(page.getByText("角色方案已生成")).toBeVisible();

  await page.getByRole("button", {name: "编辑"}).click();
  await page.locator("#draft-name").fill("编辑后的辅助角色");
  await page.locator("#draft-occupation").fill("公共安全联席体系现场协调员");
  await page.getByRole("button", {name: "检查修改"}).click();
  await page.getByText("查看生成与检查明细").click();
  await expect(page.getByText("修改后的方案检查通过")).toBeVisible();
  await expect(page.locator("#draft-name")).toHaveValue("编辑后的辅助角色");
  await expect(page.locator("#draft-occupation")).toHaveValue("公共安全联席体系现场协调员");
  await page.getByRole("tab", {name: "设计检查"}).click();
  await expect(page.getByTestId("character-design-checks")).toBeVisible();
});

test("live Character Studio renders a safe finalization context reason", async ({page}) => {
  await page.route(/\/api\/characters\/generate\/jobs(?:\/.*)?$/, async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify({
        schema_version: "web-live-job/0.2",
        job_id: "e2e-character-context-failure",
        kind: "character_generation",
        status: "PENDING",
        provider: "local_fake",
        model: "fixture-character-model",
        poll_after_ms: 250,
      })});
      return;
    }
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({
      schema_version: "web-live-job/0.2",
      job_id: "e2e-character-context-failure",
      kind: "character_generation",
      status: "FAILED",
      provider: "local_fake",
      model: "fixture-character-model",
      elapsed_ms: 18,
      result: null,
      error: {
        code: "GENERATION_CONTEXT_FAILED",
        message: "Character generation context could not be constructed safely.",
        stage: "finalization_context",
        context_failure_reason: "HISTORY_PAIRING_MISMATCH",
        retryable: false,
        details: {},
        audit: null,
      },
    })});
  });

  await page.goto("/studio");
  await page.getByRole("button", {name: "加载示例需求"}).click();
  await page.getByLabel("生成方式").selectOption("live");
  await page.getByRole("button", {name: "生成角色"}).click();

  const diagnostics = page.getByTestId("character-failure-diagnostics");
  await expect(page.getByText("Character generation context could not be constructed safely.")).toBeVisible();
  await diagnostics.locator("summary").click();
  await expect(diagnostics).toContainText("GENERATION_CONTEXT_FAILED");
  await expect(diagnostics).toContainText("finalization_context");
  await expect(diagnostics).toContainText("HISTORY_PAIRING_MISMATCH");
});

test("offline Character Studio shows the Chinese planner result and technical details", async ({page}) => {
  await page.goto("/studio");
  await page.getByRole("button", {name: "加载示例需求"}).click();
  await page.getByRole("button", {name: "生成角色"}).click();
  await expect(page.getByTestId("character-planner-view")).toBeVisible();
  await expect(page.getByTestId("character-planner-view")).toContainText("性格");
  await expect(page.getByTestId("character-planner-view")).toContainText("核心玩法");
  await expect(page.getByTestId("character-planner-view")).toContainText("设计检查");
  await page.getByRole("tab", {name: "设计检查"}).click();
  await expect(page.getByTestId("character-design-checks")).toBeVisible();
  await page.getByRole("tab", {name: "技术详情"}).click();
  await expect(page.getByTestId("character-technical-details")).toContainText("CharacterDraft 原始数据");
  await expect(page.getByTestId("character-technical-details")).toContainText("draft_id");
});

test("Studio design diagnostics hide internal codes and open the exact editable field", async ({page}) => {
  const generated = await page.request.post("/api/characters/generate", {
    data: {brief: "合成角色：用于验证设计检查字段导航。", request_id: "phase5b_studio_diagnostic"},
  });
  expect(generated.ok(), await generated.text()).toBeTruthy();
  const result = await generated.json();
  result.validators = [
    ...result.validators.filter((validator: {status: string}) => validator.status !== "failed" && validator.status !== "warning"),
    {
      name: "evaluation_runner",
      status: "failed",
      code: "NAME_TOO_SHORT",
      field_path: "name",
      message: "姓名需要补充后才能通过当前设计检查。",
      details: {},
    },
  ];
  await page.route("**/api/characters/generate", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(result),
  }));
  await page.route("**/api/characters/validate", (route) => route.fulfill({
    status: 503,
    contentType: "application/json",
    body: JSON.stringify({error: {
      code: "SYNTHETIC_VALIDATION_FAILURE",
      message: "合成设计检查请求失败。",
      stage: "validation",
      retryable: false,
      details: {},
      audit: null,
    }}),
  }));

  await page.goto("/studio");
  await page.locator(".role-create-button").click();
  await page.getByLabel("生成方式").selectOption("offline");
  const generateButton = page.getByRole("button", {name: "生成角色提案"});
  await expect(generateButton).toBeDisabled();
  await expect(page.getByText("先填写角色描述，才能生成角色提案。", {exact: true})).toBeVisible();
  await page.locator("#character-ai-brief").fill("合成角色：用于验证设计检查字段导航。");
  await expect(generateButton).toBeEnabled();
  await generateButton.click();
  await expect(page.getByTestId("character-planner-view")).toBeVisible();
  await page.getByRole("tab", {name: "设计检查"}).click();
  const checks = page.getByTestId("character-design-checks");
  await expect(checks).toContainText("姓名需要补充后才能通过当前设计检查。");
  await expect(checks.getByText("NAME_TOO_SHORT", {exact: true})).toBeHidden();
  const technicalDetails = checks.locator("details").first();
  await technicalDetails.locator("summary").click();
  await expect(technicalDetails).toContainText("NAME_TOO_SHORT");
  await expect(technicalDetails).toContainText("name");

  await checks.getByRole("button", {name: "前往修改 · 姓名"}).click();
  const name = page.locator("#draft-name");
  await expect(page.getByRole("tab", {name: "角色方案"})).toHaveAttribute("aria-selected", "true");
  await expect(name).toBeVisible();
  await expect(name).toBeFocused();
  const checkButton = page.getByRole("button", {name: "检查修改"});
  await expect(checkButton).toBeDisabled();
  await expect(page.getByText("当前没有未保存修改；编辑字段后即可检查。", {exact: true})).toBeVisible();
  await name.fill("可用于导航验收的姓名");
  await expect(checkButton).toBeEnabled();
  await checkButton.click();
  await expect(page.getByRole("alert").filter({hasText: "合成设计检查请求失败。"})).toBeVisible();
});

test("live Character Studio generation stays disabled until model settings are available", async ({page}) => {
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
  await page.route("**/api/characters/generate/jobs**", async (route) => {
    if (route.request().method() === "POST") generationRequests += 1;
    await route.fulfill({status: 500, contentType: "application/json", body: JSON.stringify({error: {message: "Unexpected generation request"}})});
  });

  await page.goto("/studio");
  await page.locator(".role-create-button").click();
  await page.getByLabel("生成方式").selectOption("live");
  await page.locator("#character-ai-brief").fill("用于检查未配置模型时的操作反馈。");

  const generateButton = page.getByRole("button", {name: "生成角色提案"});
  await expect(generateButton).toBeDisabled();
  await expect(page.getByText("没有可用的模型配置；请先完成模型设置。", {exact: false})).toBeVisible();
  await expect(page.getByRole("link", {name: "前往模型设置"})).toHaveAttribute("href", "/studio/settings");
  expect(generationRequests).toBe(0);

  await page.getByRole("link", {name: "前往模型设置"}).click();
  await expect(page).toHaveURL(/\/studio\/settings$/);
  await expect(page.getByText("尚未配置", {exact: false}).first()).toBeVisible();
});

test("Combat Designer V2 opens a world role and navigates current authoring panels", async ({page}) => {
  let generationSubmissions = 0;
  await page.route("**/api/combat-designer/ai/generation-runs", async (route) => {
    if (route.request().method() === "POST") generationSubmissions += 1;
    await route.fulfill({status: 500, contentType: "application/json", body: JSON.stringify({error: {code: "UNEXPECTED_GENERATION", message: "This smoke test must not generate."}})});
  });

  await page.goto("/skills?character_id=char_office_001");
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue("char_office_001", {timeout: 20000});
  for (const panel of ["技能编辑", "成长与命座", "机制逻辑图", "配队推演", "设计评估"]) {
    const tab = page.getByRole("tab", {name: panel});
    await tab.click();
    await expect(tab).toHaveAttribute("aria-selected", "true");
  }
  expect(generationSubmissions).toBe(0);
});

test("generic mechanic capability gaps stay visible and do not masquerade as execution", async ({page}) => {
  const characterId = "char_office_006";
  const sourceResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  expect(sourceResponse.ok()).toBeTruthy();
  const character = await sourceResponse.json() as {kit: CombatSkillKitV2; [key: string]: unknown};
  const kit = structuredClone(character.kit);
  const gap = {
    gap_id: "gap_priority_target_reassignment",
    intent: "按多个目标的实时优先级重分配协同标记。",
    missing_primitive: "priority_target_reassignment",
    represented_part: "目标标记与目标失效可记录。",
    unrepresented_part: "稳定的优先级排序与平局规则尚未定义。",
    affects_numeric_simulation: true,
    requires_human_input: true,
    recommended_extension: "先声明有限排序字段和确定性平局规则。",
  };
  kit.mechanic_program = {
    schema_version: "generic_mechanic_program_v1",
    owner_actor_id: characterId,
    states: [],
    parameters: {},
    parameter_units: {},
    parameter_level_scaling: {},
    parameter_skill_slots: {},
    resources: [],
    rules: [],
    constellation_modifiers: [],
    capability_gaps: [gap],
    represented_feature_ids: ["target_marking"],
  };
  await page.route(`**/api/combat-designer/characters/${characterId}`, (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({...character, kit}),
  }));

  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  await expect(page.getByRole("tab", {name: "机制逻辑图"})).toBeVisible();
  await page.getByRole("tab", {name: "机制逻辑图"}).click();
  const programView = page.getByTestId("generic-mechanic-program");
  await expect(programView).toContainText("gap_priority_target_reassignment");
  await expect(programView).toContainText("稳定的优先级排序与平局规则尚未定义。");
  await expect(programView).toContainText("规则结构通过只表示可解析");
  await expect(programView).toContainText("没有可执行规则");
});

test("live Character Studio submits and polls a bounded fake job", async ({page}) => {
  const offline = await page.request.post("/api/characters/generate", {
    data: {brief: "设计一名辅助角色。", request_id: "e2e_live_fixture"},
  });
  expect(offline.ok()).toBeTruthy();
  const result = await offline.json();
  let pollCount = 0;
  await page.route(/\/api\/characters\/generate\/jobs(?:\/.*)?$/, async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify({
        schema_version: "web-live-job/0.2",
        job_id: "e2e-character-job",
        kind: "character_generation",
        status: "PENDING",
        provider: "local_fake",
        model: "fixture-character-model",
        poll_after_ms: 250,
      })});
      return;
    }
    pollCount += 1;
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({
      schema_version: "web-live-job/0.2",
      job_id: "e2e-character-job",
      kind: "character_generation",
      status: "SUCCEEDED",
      provider: "local_fake",
      model: "fixture-character-model",
      elapsed_ms: 18,
      result,
      error: null,
    })});
  });

  await page.goto("/studio");
  await page.getByRole("button", {name: "加载示例需求"}).click();
  await page.getByLabel("生成方式").selectOption("live");
  await page.getByRole("button", {name: "生成角色"}).click();
  await expect(page.getByTestId("character-planner-view")).toBeVisible();
  await expect(page.getByText("角色方案已生成")).toBeVisible();
  expect(pollCount).toBeGreaterThanOrEqual(1);
});

test("live Character Studio explains a typed provider failure without leaking details", async ({page}) => {
  await page.route(/\/api\/characters\/generate\/jobs(?:\/.*)?$/, async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify({
        schema_version: "web-live-job/0.2",
        job_id: "e2e-character-provider-failure",
        kind: "character_generation",
        status: "PENDING",
        provider: "deepseek",
        model: "deepseek-flash",
        poll_after_ms: 250,
      })});
      return;
    }
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({
      schema_version: "web-live-job/0.2",
      job_id: "e2e-character-provider-failure",
      kind: "character_generation",
      status: "FAILED",
      provider: "deepseek",
      model: "deepseek-flash",
      elapsed_ms: 2875,
      result: null,
      error: {
        code: "PROVIDER_FAILURE",
        message: "模型服务调用失败，请稍后重试。",
        stage: "generation_provider_invocation",
        retryable: false,
        details: {
          provider: "deepseek",
          model: "deepseek-flash",
          provider_status_code: null,
          provider_retryable: null,
          attempt_count: 1,
          retry_count: 0,
        },
        audit: {
          stage: "generation_provider_invocation",
          model_invocations: [{
            provider: "deepseek",
            model: "deepseek-flash",
            turn_number: 1,
            outcome: "provider",
            latency_ms: 2875,
            retry_count: 0,
            finish_reason: null,
            tool_call_count: 0,
            usage: null,
            purpose: "generation",
            provider_status_code: null,
            provider_retryable: null,
            provider_request_id: "req-f3-safe",
            upstream_status: 400,
            upstream_error_type: "invalid_request_error",
            upstream_error_code: "unsupported_tool_schema",
            upstream_error_param: "tools",
            attempts: [{
              attempt_number: 1,
              outcome: "provider",
              latency_ms: 2875,
              error_code: "provider",
              provider_request_id: "req-f3-safe",
              upstream_status: 400,
              upstream_error_type: "invalid_request_error",
              upstream_error_code: "unsupported_tool_schema",
              upstream_error_param: "tools",
              finish_reason: null,
              usage: null,
            }],
          }],
        },
      },
    })});
  });

  await page.goto("/studio");
  await page.getByRole("button", {name: "加载示例需求"}).click();
  await page.getByLabel("生成方式").selectOption("live");
  await page.getByRole("button", {name: "生成角色"}).click();

  await expect(page.getByText("模型服务调用失败，请稍后重试。")).toBeVisible();
  const diagnostics = page.getByTestId("character-failure-diagnostics");
  await diagnostics.locator("summary").click();
  await expect(diagnostics).toContainText("PROVIDER_FAILURE");
  await expect(diagnostics).toContainText("generation_provider_invocation");
  await expect(diagnostics).toContainText("deepseek / deepseek-flash");
  await expect(diagnostics).toContainText("1 / 0");
  await expect(diagnostics).toContainText("400");
  await expect(diagnostics).toContainText("invalid_request_error");
  await expect(diagnostics).toContainText("unsupported_tool_schema");
  await expect(diagnostics).toContainText("tools");
  await expect(diagnostics).toContainText("req-f3-safe");
});
