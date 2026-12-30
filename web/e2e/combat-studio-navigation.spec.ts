import {expect, test} from "@playwright/test";

test("keyboard users can explore combat tabs before activating one", async ({page}) => {
  await page.goto("/skills?view=overview");
  const tabList = page.getByTestId("combat-module-tabs");
  const tabs = tabList.getByRole("tab");
  const overview = tabList.getByRole("tab", {name: "技能总览"});
  const next = tabs.nth(1);
  const last = tabs.last();

  await expect(overview).toHaveAttribute("aria-selected", "true");
  await expect(tabList.locator('[role="tab"][tabindex="0"]')).toHaveCount(1);
  await overview.focus();
  await page.keyboard.press("ArrowLeft");
  await expect(last).toBeFocused();
  await page.keyboard.press("Home");
  await expect(overview).toBeFocused();
  await page.keyboard.press("End");
  await expect(last).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await expect(overview).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await expect(next).toBeFocused();
  await expect(overview).toHaveAttribute("aria-selected", "true");

  await page.keyboard.press("Enter");
  await expect(next).toHaveAttribute("aria-selected", "true");
  await expect(next).toHaveAttribute("tabindex", "0");
  expect(new URL(page.url()).searchParams.get("view")).toBe(await next.getAttribute("data-view"));
});

test("short narrow combat view scrolls the creation input into reach", async ({page}) => {
  await page.setViewportSize({width: 390, height: 600});
  await page.goto("/skills?view=overview");
  await page.getByRole("tab", {name: "AI 创作", exact: true}).click();
  const brief = page.getByRole("textbox", {name: "Design-first 创作要求", exact: true});
  await brief.scrollIntoViewIfNeeded();
  await expect(brief).toBeInViewport({ratio: 1});
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(0);
  await brief.fill("用于验证窄屏滚动的技能设计描述。");
  await expect(brief).toHaveValue("用于验证窄屏滚动的技能设计描述。");
});

test("published and retired designs are visible before creating a duplicate draft", async ({page}) => {
  await page.route("**/api/combat-designer/characters", async (route) => {
    const response = await route.fetch();
    const roster = await response.json();
    roster.characters = roster.characters.map((item: object, index: number) => ({
      ...item,
      skill_design_status: index === 0 ? "CANON_FINALIZED" : index === 1 ? "REDESIGN_REQUIRED" : "NOT_FINALIZED",
    }));
    await route.fulfill({response, json: roster});
  });
  let creates = 0;
  await page.route("**/api/combat-designer/authoring-drafts", async (route) => {
    if (route.request().method() === "POST") {
      creates += 1;
      await route.abort();
    } else await route.continue();
  });
  await page.goto("/skills?view=overview");
  const picker = page.getByRole("combobox", {name: "选择世界观角色"});
  await expect(page.getByTestId("combat-skill-design-status")).toContainText("正式策划已定稿");
  if (!await picker.isVisible()) await page.getByRole("button", {name: "切换角色或草稿"}).click();
  await expect(picker.locator('optgroup[label="正式策划已定稿（1）"] option')).toHaveCount(1);
  await expect(picker.locator('optgroup[label="旧版已定稿 · 当前待重设计（1）"] option')).toHaveCount(1);
  const confirmation = page.waitForEvent("dialog").then(async (dialog) => {
    const prompt = dialog.message();
    await dialog.dismiss();
    return prompt;
  });
  await page.getByRole("button", {name: "新建空白草稿"}).click();
  expect(await confirmation).toContain("正式策划已定稿");
  expect(creates).toBe(0);
  await picker.selectOption(await picker.locator('optgroup[label="旧版已定稿 · 当前待重设计（1）"] option').getAttribute("value") ?? "");
  await expect(page.getByTestId("combat-skill-design-status")).toContainText("当前待重设计");
});
