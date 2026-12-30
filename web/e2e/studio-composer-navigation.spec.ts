import {expect, test} from "@playwright/test";

const sampleBrief = "设计一位夜班电台主持人，记得给她一个鲜明的个人目标。";

test("new character input survives a trip to Model Settings and My Works", async ({page}) => {
  await page.goto("/studio");
  const brief = page.getByRole("textbox", {name: "描述你想设计的角色"});
  const executionMode = page.getByLabel("生成方式");
  const nav = page.getByRole("complementary", {name: "主要导航"});

  await brief.fill(sampleBrief);
  await executionMode.selectOption("live");
  await page.locator('.workbench-ai a[href="/studio/settings"]').click();
  await expect(page.getByRole("heading", {name: "模型 / API 设置"})).toBeVisible();
  await nav.getByRole("link", {name: "角色设计", exact: true}).click();
  await expect(brief).toHaveValue(sampleBrief);
  await expect(executionMode).toHaveValue("live");

  await nav.getByRole("link", {name: "我的作品", exact: true}).click();
  await expect(page.getByRole("heading", {name: "我的作品"})).toBeVisible();
  await page.goBack();
  await expect(brief).toHaveValue(sampleBrief);
  await expect(executionMode).toHaveValue("live");
});

test("returning from a work URL reopens the new character input", async ({page}) => {
  await page.route("**/api/characters/proposals/missing-composer-test-proposal", (route) => route.fulfill({
    status: 404,
    json: {error: {code: "NOT_FOUND", message: "找不到测试草稿。", stage: "test", retryable: false}},
  }));
  await page.goto("/studio");
  const brief = page.getByRole("textbox", {name: "描述你想设计的角色"});
  await brief.fill(sampleBrief);

  await page.goto("/studio?proposal=missing-composer-test-proposal");
  await expect(brief).toBeEmpty();
  await page.getByRole("complementary", {name: "主要导航"}).getByRole("link", {name: "角色设计", exact: true}).click();
  await expect(brief).toHaveValue(sampleBrief);
});

test("creating a new character clears a written brief only after confirmation", async ({page}) => {
  await page.goto("/studio");
  const brief = page.getByRole("textbox", {name: "描述你想设计的角色"});
  const executionMode = page.getByLabel("生成方式");
  const create = page.locator(".role-create-button");
  const confirmations: string[] = [];
  await brief.fill(sampleBrief);
  await executionMode.selectOption("live");

  page.once("dialog", async (dialog) => {
    confirmations.push(dialog.message());
    await dialog.dismiss();
  });
  await create.click();
  await expect(brief).toHaveValue(sampleBrief);

  page.once("dialog", async (dialog) => {
    confirmations.push(dialog.message());
    await dialog.accept();
  });
  await create.click();
  await expect(brief).toBeEmpty();
  expect(confirmations).toHaveLength(2);
  expect(confirmations.every((message) => message.includes("清空当前描述"))).toBe(true);
  await page.reload();
  await expect(brief).toBeEmpty();
  await expect(executionMode).toHaveValue("live");
});

test("opening the AI assistant on a narrow screen focuses and reveals the brief", async ({page}) => {
  await page.setViewportSize({width: 390, height: 844});
  await page.goto("/studio");
  const brief = page.getByRole("textbox", {name: "描述你想设计的角色"});
  await expect(brief).toBeInViewport({ratio: 1});
  await expect(page.getByRole("navigation", {name: "人物档案分类"})).toHaveCount(0);
  await expect(brief).not.toBeFocused();

  await page.getByRole("button", {name: "收起 AI 助手", exact: true}).click();
  await expect(brief).toBeHidden();
  await page.getByRole("button", {name: "打开 AI 助手", exact: true}).click();
  await expect(brief).toBeFocused();
  await expect(brief).toBeInViewport({ratio: 1});
});

test("compact navigation keeps the active page and task controls keyboard reachable", async ({page}) => {
  await page.setViewportSize({width: 390, height: 844});
  await page.goto("/studio");
  const nav = page.getByRole("navigation", {name: "Studio 工作区"});
  const more = nav.getByRole("button", {name: "更多", exact: true});
  const settings = nav.getByRole("link", {name: "模型设置", exact: true});
  await expect(nav.getByRole("link", {name: "角色设计", exact: true})).toHaveAttribute("aria-current", "page");
  await expect(settings).toBeHidden();
  await more.click();
  await settings.focus();
  await page.keyboard.press("Escape");
  await expect(more).toBeFocused();
  await expect(settings).toBeHidden();

  const tasks = page.getByRole("button", {name: "生成任务", exact: true});
  await tasks.click();
  await expect(page.getByRole("dialog", {name: "生成任务中心"})).toBeVisible();
  await expect(page.getByRole("button", {name: "关闭生成任务中心"})).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(tasks).toBeFocused();
  await expect(page.getByRole("dialog", {name: "生成任务中心"})).toBeHidden();
  await tasks.click();
  await nav.getByRole("link", {name: "我的作品", exact: true}).click();
  await expect(page.getByRole("dialog", {name: "生成任务中心"})).toBeHidden();
});

test("settings focus invalid fields, protect changes and lock the form during save", async ({page}) => {
  await page.setViewportSize({width: 360, height: 740});
  const settings = {
    schema_version: "web-llm-provider-settings/0.1", configuration_source: "unconfigured",
    configuration_status: "needs_configuration", provider: "deepseek", model: "example", base_url: null,
    api_key_configured: false, api_key_masked: null, credential_source: "missing", error_code: null,
    providers: [{id: "deepseek", label: "示例服务商", requires_base_url: false,
      known_transport_models: [], supports_chat_completions: true}],
  };
  let saves = 0;
  let finish!: () => void;
  const saving = new Promise<void>((resolve) => { finish = resolve; });
  await page.route("**/api/settings/llm", async (route) => {
    if (route.request().method() === "PUT") {
      saves += 1;
      await saving;
    }
    await route.fulfill({json: settings});
  });
  await page.goto("/studio/settings");
  const save = page.locator(".settings-save-bar button");
  const model = page.getByLabel("模型 ID", {exact: true});
  await model.fill("");
  await save.click();
  await expect(model).toBeFocused();
  await expect(page.getByRole("alert").filter({hasText: "请填写模型 ID"})).toBeInViewport();
  await model.fill("example");
  const toggle = page.getByTestId("generation-timeout-settings").locator("summary");
  await toggle.click();
  await page.getByTestId("generation-timeout-mode").selectOption("custom");
  const limit = page.getByTestId("generation-timeout-generator");
  await limit.fill("0");
  await toggle.click();
  await save.click();
  await expect(limit).toBeFocused();
  expect(saves).toBe(0);
  await limit.fill("120");
  page.once("dialog", (prompt) => prompt.dismiss());
  await page.getByRole("link", {name: "我的作品", exact: true}).click();
  await expect(limit).toHaveValue("120");
  await save.click();
  try {
    await expect(model).toBeDisabled();
    await expect(save).toBeDisabled();
  } finally {
    finish();
  }
  await expect(page.getByText("设置已保存，下次生成生效")).toBeVisible();
  expect(saves).toBe(1);
});

test("reference search ignores late results and returns focus to the opened card", async ({page}) => {
  await page.setViewportSize({width: 360, height: 740});
  const row = {
    schema_version: "web-reference-character-summary/0.1", reference_id: "reference-1",
    display_name: "样例角色", game_name: "测试", combat_roles: [], availability: {},
  };
  let release!: () => void;
  const slow = new Promise<void>((resolve) => { release = resolve; });
  await page.route((url) => url.pathname.startsWith("/api/reference-characters"), async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/reference-1")) {
      return route.fulfill({json: {
        schema_version: "web-reference-character/0.1", reference_id: row.reference_id,
        identity: {canonical_name: row.display_name, game_name: row.game_name, localized_names: {}},
        facts: {narrative: {}}, abilities: [], combat_analysis: null, sources: [], metadata: {warnings: []},
      }});
    }
    const delayed = url.searchParams.has("q");
    if (delayed) await slow;
    await route.fulfill({json: {
      schema_version: "web-reference-character-list/0.1",
      characters: delayed ? [] : [row], total: delayed ? 0 : 1,
    }});
  });
  await page.goto("/characters");
  const search = page.getByLabel("搜索角色");
  const card = page.locator(".reference-card");
  await expect(card).toBeVisible();
  const requested = page.waitForRequest("**/api/reference-characters?q=slow");
  await search.fill("slow");
  await search.press("Enter");
  await requested;
  await page.getByRole("button", {name: "清除条件"}).click();
  await expect(card).toBeVisible();
  const response = page.waitForResponse("**/api/reference-characters?q=slow");
  release();
  await response;
  await card.click();
  await expect(page.locator(".reference-back")).toBeFocused();
  await expect(page.locator("#reference-detail-title")).toBeInViewport();
  await page.goBack();
  await expect(card).toBeFocused();
});
