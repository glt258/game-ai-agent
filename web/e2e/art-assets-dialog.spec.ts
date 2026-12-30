import {expect, test} from "@playwright/test";

test("upload protects edits on dismissal and restores focus after discarding", async ({page}) => {
  const role = {character_id: "studio-test-role", character_kind: "canon", display_name: "示例角色", summary: "", pending_count: 0};
  const types = [{id: "formal_illustration", label: "正式立绘"}];
  await page.route("**/api/art-assets/characters", (route) => route.fulfill({
    json: {characters: [role], total: 1, asset_types: types},
  }));
  await page.route(/\/api\/art-assets\?/, (route) => route.fulfill({
    json: {...role, assets: [], asset_types: types},
  }));
  await page.goto("/art-assets");
  const trigger = page.getByRole("button", {name: /提交新资产/}).first();
  await trigger.click();
  const dialog = page.getByRole("dialog", {name: "提交角色美术资产"});
  await expect(dialog.getByRole("button", {name: "关闭上传窗口"})).toBeFocused();
  const notes = dialog.getByLabel(/设计备注/);
  await notes.fill("保留修改");
  page.once("dialog", (confirmation) => confirmation.dismiss());
  await page.keyboard.press("Escape");
  await expect(notes).toHaveValue("保留修改");
  page.once("dialog", (confirmation) => confirmation.accept());
  await dialog.getByRole("button", {name: "取消"}).click();
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
});
