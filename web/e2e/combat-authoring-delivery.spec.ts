import {expect, test} from "@playwright/test";

test("offline Stage B draft survives API save and browser reload", async ({page, request}) => {
  const start = await request.post("/api/combat-designer/ai/generation-runs", {
    data: {character_id: "char_office_006", brief: "离线模拟角色的技能设计", scope: ["all"]},
  });
  expect(start.status()).toBe(202);
  const run = await start.json();
  await expect.poll(async () => {
    const response = await request.get(`/api/combat-designer/ai/generation-runs/${run.run_id}`);
    return (await response.json()).status;
  }, {timeout: 20000}).toBe("SUCCEEDED");
  await page.goto("/skills?character_id=char_office_006");
  await page.locator("details.combat-authoring-container > summary").click();
  const panel = page.getByLabel("可编辑创作草稿");
  await expect(panel).toBeVisible({timeout: 20000});
  await expect(panel).toContainText("机制有缺口");
  await panel.locator(".combat-authoring-skill-card").nth(4).locator("summary").click();
  const description = panel.getByLabel("Support创作描述");
  await description.fill("浏览器编辑后的支援设计");
  await panel.getByRole("button", {name: "保存创作草稿"}).click();
  await expect(panel.getByRole("status")).toContainText("已保存");
  await page.reload();
  await page.locator("details.combat-authoring-container > summary").click();
  const reloadedPanel = page.getByLabel("可编辑创作草稿");
  await reloadedPanel.locator(".combat-authoring-skill-card").nth(4).locator("summary").click();
  await expect(reloadedPanel.getByLabel("Support创作描述")).toHaveValue("浏览器编辑后的支援设计", {timeout: 20000});
  const loaded = await request.get(`/api/combat-designer/ai/generation-runs/${run.run_id}/authoring-draft`);
  expect((await loaded.json()).draft.skills.support.description).toBe("浏览器编辑后的支援设计");
});
