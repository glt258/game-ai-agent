import {expect, test} from "@playwright/test";

test("training controls keep native keyboard navigation and shortcuts", async ({page}) => {
  await page.goto("/combat-sandbox");
  const pause = page.getByRole("button", {name: "暂停", exact: true});
  await expect(pause).toBeEnabled({timeout: 10_000});
  const sentInputs: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/inputs")) sentInputs.push(request.postDataJSON().action);
  });
  await pause.focus();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", {name: "重置训练"})).toBeFocused();
  await page.keyboard.press("Control+f");
  await pause.focus();
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", {name: "继续", exact: true})).toBeVisible();
  expect(sentInputs).toEqual([]);
});

test("keyboard actions settle in the shared engine and complete a P06 double beat", async ({page}) => {
  await page.goto("/combat-sandbox");
  await expect(page.getByTestId("combat-arena")).toBeVisible();
  await expect(page.getByRole("status")).toContainText("战斗已开始", {timeout: 10_000});
  await page.locator('select[aria-label="主角E充能方案"]').selectOption("B");
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await expect(page.locator('select[aria-label="主角E充能方案"]')).toHaveValue("B");
  await expect(page.getByRole("status")).toContainText("战斗已开始", {timeout: 5_000});

  await page.keyboard.down("d");
  await page.waitForTimeout(2_600);
  await page.keyboard.up("d");
  for (let index = 0; index < 7; index += 1) {
    await page.keyboard.press("j");
  }
  await expect.poll(async () => {
    const text = await page.getByTestId("support-meter").innerText();
    return Number(text.match(/([\d.]+)\s*\/\s*100/)?.[1] ?? 0);
  }, {timeout: 9_000}).toBe(100);

  await page.keyboard.press("q");
  await page.keyboard.press("2");
  await expect(page.getByTestId("current-actor")).toContainText("塞维琳", {timeout: 2_000});
  await page.keyboard.down("d");
  await page.waitForTimeout(2_600);
  await page.keyboard.up("d");
  await page.keyboard.press("e");
  await expect(page.locator('[data-metric="后台追击"]')).toContainText("100%", {timeout: 2_000});
  await expect(page.getByTestId("skill-status")).not.toContainText("无有效标记", {timeout: 2_000});
  await page.keyboard.down("q");
  await page.waitForTimeout(320);
  await page.keyboard.up("q");
  await expect(page.getByTestId("skill-status")).toContainText("稳轴", {timeout: 2_000});

  await page.keyboard.press("1");
  await expect(page.getByTestId("current-actor")).toContainText("主角", {timeout: 2_000});
  await page.keyboard.press("e");
  await page.keyboard.press("Shift+3");
  await page.keyboard.press("f");
  await expect(page.locator('[data-metric="双拍完成"]')).toContainText("100%", {timeout: 3_000});
  const logSummary = page.locator("summary").filter({hasText: "战斗记录"});
  await logSummary.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("combat-log")).toContainText("双拍：第二拍");
  await expect.poll(async () => {
    const total = await page.locator('[data-metric="总伤害"] strong').innerText();
    return Number(total.replaceAll(",", ""));
  }).toBeGreaterThan(0);
});

test("Space responds to an active enemy telegraph through the engine", async ({page}) => {
  await page.goto("/combat-sandbox");
  await expect(page.getByRole("status")).toContainText("战斗已开始", {timeout: 10_000});
  await page.locator('select[aria-label="训练目标"]').selectOption("attack");
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await expect(page.getByRole("status")).toContainText("战斗已开始", {timeout: 5_000});
  const logSummary = page.getByText("战斗记录");
  await logSummary.focus();
  await page.keyboard.press("Enter");
  const log = page.getByTestId("combat-log");
  await expect(log).toContainText("敌人预警", {timeout: 12_000});
  await page.getByTestId("combat-arena").focus();
  await page.keyboard.press("Space");
  await expect(log).toContainText("敌人攻击落空", {timeout: 2_000});
  await expect(page.getByTestId("combat-metrics")).toContainText("闪避成功");
});
