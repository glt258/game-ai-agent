import {expect, test} from "@playwright/test";

test("offline Studio save/open keeps the retired skill editor read-only", async ({page}) => {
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

  await page.getByRole("tab", {name: "历史技能关联"}).click();
  await expect(page.getByText("单技能设计器已退役")).toBeVisible();
  await expect(page.getByText("当前角色有 0 项历史关联。")).toBeVisible();
  await page.getByRole("tab", {name: "角色方案"}).click();

  await page.getByRole("button", {name: "保存角色"}).click();
  await expect(page.getByRole("button", {name: "已保存"})).toBeVisible();

  await page.goto("/saved-characters");
  await expect(page.getByRole("heading", {name: "Saved Characters"})).toBeVisible();
  await page.getByRole("article").filter({hasText: "编辑后的辅助角色"}).first().getByRole("link", {name: "Open"}).click();
  await expect(page).toHaveURL(/\/studio\?character=/);
  await expect(page.getByText("角色方案已生成")).toBeVisible();
  await page.getByRole("tab", {name: "历史技能关联"}).click();
  await expect(page.getByText("单技能设计器已退役")).toBeVisible();
  await expect(page.getByText("当前角色有 0 项历史关联。")).toBeVisible();

  await page.getByRole("tab", {name: "角色方案"}).click();
  await page.getByRole("button", {name: "编辑"}).click();
  await page.locator("#draft-occupation").fill("现场协调员");
  await page.getByRole("button", {name: "保存角色"}).click();
  await expect(page.getByRole("button", {name: "已保存"})).toBeVisible();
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

test("Skills route opens the whole-character Combat Designer V2", async ({page}) => {
  await page.goto("/skills?view=overview");
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByRole("region", {name: "当前任务"})).toBeVisible();
  await expect(page.getByRole("button", {name: "新建角色草稿"})).toBeEnabled();
  const retiredPlayground = await page.request.get("/api/skills/playground/meta");
  expect(retiredPlayground.status()).toBe(404);
});

test("Combat Designer V2 does not expose the retired single-skill editor", async ({page}) => {
  await page.goto("/skills");
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("技能定位")).toHaveCount(0);
  await expect(page.getByRole("button", {name: "生成技能"})).toHaveCount(0);
  const retiredCharacterSkill = await page.request.post("/api/characters/skill-design", {data: {}});
  expect(retiredCharacterSkill.status()).toBe(404);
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
        provider: "opencode_go",
        model: "deepseek-v4.1-flash",
        poll_after_ms: 250,
      })});
      return;
    }
    await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({
      schema_version: "web-live-job/0.2",
      job_id: "e2e-character-provider-failure",
      kind: "character_generation",
      status: "FAILED",
      provider: "opencode_go",
      model: "deepseek-v4.1-flash",
      elapsed_ms: 2875,
      result: null,
      error: {
        code: "PROVIDER_FAILURE",
        message: "模型服务调用失败，请稍后重试。",
        stage: "generation_provider_invocation",
        retryable: false,
        details: {
          provider: "opencode_go",
          model: "deepseek-v4.1-flash",
          provider_status_code: null,
          provider_retryable: null,
          attempt_count: 1,
          retry_count: 0,
        },
        audit: {
          stage: "generation_provider_invocation",
          model_invocations: [{
            provider: "opencode_go",
            model: "deepseek-v4.1-flash",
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
  await expect(diagnostics).toContainText("opencode_go / deepseek-v4.1-flash");
  await expect(diagnostics).toContainText("1 / 0");
  await expect(diagnostics).toContainText("400");
  await expect(diagnostics).toContainText("invalid_request_error");
  await expect(diagnostics).toContainText("unsupported_tool_schema");
  await expect(diagnostics).toContainText("tools");
  await expect(diagnostics).toContainText("req-f3-safe");
});
