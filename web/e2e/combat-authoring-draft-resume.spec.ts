import {expect, test} from "@playwright/test";

const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";

test("saved Mahiru draft resumes after leaving the designer and exposes a retry after a failed read", async ({page, browser}) => {
  test.setTimeout(90000);
  test.skip(
    process.env.STUDIO_REAL_DRAFT_ACCEPTANCE !== "1",
    "Run only against the original local Studio database with STUDIO_REAL_DRAFT_ACCEPTANCE=1; this scenario is read-only.",
  );

  let draftReadAttempts = 0;
  let allowDraftReads = false;
  const blockedWrites: string[] = [];
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    if (request.method() !== "GET") {
      blockedWrites.push(`${request.method()} ${new URL(request.url()).pathname}`);
      await route.abort();
      return;
    }

    if (new URL(request.url()).pathname === `/api/combat-designer/authoring-drafts/${draftId}`) {
      draftReadAttempts += 1;
      if (!allowDraftReads) {
        await route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({detail: "受控的草稿读取失败"}),
        });
        return;
      }
    }
    await route.continue();
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}`);
  await expect(page.locator(".combat-feedback-error")).toContainText("HTTP 503", {timeout: 20000});
  await expect(page.locator(".combat-feedback-error")).toContainText("草稿选择已保留，可重试");
  await expect(page.getByLabel("角色技能组")).toHaveCount(0);
  await expect(page.getByRole("button", {name: "重试加载草稿", exact: true})).toBeVisible();

  allowDraftReads = true;
  await page.getByRole("button", {name: "重试加载草稿", exact: true}).click();
  await expect(page.locator(".combat-current-draft")).toContainText(`修订 7 · ${draftId}`, {timeout: 20000});
  const savedDraftSelect = page.getByLabel("打开已保存的战斗设计草稿");
  await expect(savedDraftSelect.locator('option[value^="authoring:"]')).toHaveCount(3);
  await expect(savedDraftSelect.locator(`option[value="authoring:${draftId}"]`)).toContainText("r7");
  await expect(savedDraftSelect).toHaveValue(`authoring:${draftId}`);

  const workflow = page.getByRole("navigation", {name: "角色设计流程"});
  await workflow.getByRole("button", {name: /技能设计/}).click();
  const skillRail = page.getByRole("navigation", {name: "选择技能"});
  for (const name of ["追街的十二拍", "街声拾遗", "第二遍才高兴", "满座掌声响起来", "采样标记", "返场录音"]) {
    await expect(skillRail).toContainText(name);
  }
  await skillRail.getByRole("button").filter({hasText: "返场录音"}).click();
  await expect(page.locator('[data-diagnostic-slot="r"]')).toContainText("返场录音");
  await expect(page.getByLabel("R创作名称", {exact: true})).toBeEditable();
  await expect(page.getByLabel("R创作描述", {exact: true})).toBeEditable();
  await page.getByText("机制说明与设计边界", {exact: true}).click();
  await expect(page.getByLabel("创作状态说明")).toHaveValue(/采样/);
  await expect(page.getByLabel("创作状态说明")).toHaveValue(/街声回响/);

  await workflow.getByRole("button", {name: /六命座/}).click();
  const c1Name = await page.getByLabel("C1待审命座名称").inputValue();
  const c6Name = await page.getByLabel("C6待审命座名称").inputValue();
  expect(c1Name.trim()).not.toBe("");
  expect(c6Name.trim()).not.toBe("");
  await expect(page.getByLabel("C1待审命座名称")).toBeEditable();
  await expect(page.getByRole("button", {name: "使用 C1 建议", exact: true})).toBeVisible();
  await expect(page.locator(".combat-current-draft")).toContainText("修订 7");

  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.locator(".combat-current-draft")).toContainText(`修订 7 · ${draftId}`, {timeout: 20000});
  await page.reload();
  await expect(page.locator(".combat-current-draft")).toContainText(`修订 7 · ${draftId}`, {timeout: 20000});
  await expect(page.getByTestId("combat-creative-brief-provider-status")).toContainText("deepseek / deepseek-flash");
  await page.getByRole("navigation", {name: "角色设计流程"}).getByRole("button", {name: /六命座/}).click();
  await expect(page.getByLabel("C1待审命座名称")).toHaveValue(c1Name);
  await expect(page.getByLabel("C6待审命座名称")).toHaveValue(c6Name);

  const freshContext = await browser.newContext();
  try {
    const freshPage = await freshContext.newPage();
    let listReadAttempts = 0;
    const prematureRunReads: string[] = [];
    await freshPage.route("**/api/**", async (route) => {
      if (route.request().method() !== "GET") {
        blockedWrites.push(`${route.request().method()} ${new URL(route.request().url()).pathname}`);
        await route.abort();
        return;
      }
      if (new URL(route.request().url()).pathname === "/api/combat-designer/drafts") {
        listReadAttempts += 1;
        if (listReadAttempts <= 2) {
          await route.fulfill({
            status: 503,
            contentType: "application/json",
            body: JSON.stringify({detail: "受控的草稿列表读取失败"}),
          });
          return;
        }
      }
      const pathname = new URL(route.request().url()).pathname;
      if (pathname.includes("/ai/generation-runs") && listReadAttempts <= 2) {
        prematureRunReads.push(pathname);
      }
      await route.continue();
    });
    await freshPage.goto(`/skills?character_id=${characterId}`);
    await expect(freshPage.getByText("已保存草稿列表读取失败：", {exact: false})).toBeVisible({timeout: 20000});
    await expect(freshPage.locator(".error-text")).toContainText("正式 Canon 起始资料");
    await freshPage.getByRole("button", {name: "重试读取草稿列表", exact: true}).click();
    await expect(freshPage.locator(".combat-current-draft")).toContainText(`修订 7 · ${draftId}`, {timeout: 20000});
    expect(listReadAttempts).toBeGreaterThanOrEqual(3);
    expect(prematureRunReads).toEqual([]);
  } finally {
    await freshContext.close();
  }

  expect(draftReadAttempts).toBeGreaterThanOrEqual(4);
  expect(blockedWrites).toEqual([]);
});
