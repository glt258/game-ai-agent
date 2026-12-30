import {expect, test, type Page} from "@playwright/test";
import {randomUUID} from "node:crypto";
import {readFile} from "node:fs/promises";

async function saveDraft(page: Page, revision: number) {
  await page.getByRole("button", {name: "保存草稿", exact: true}).click();
  await expect(page.getByText(`已保存 · v${revision}`, {exact: true})).toBeVisible();
  await expect(page).toHaveURL(/\/stories\?draft=[^&]+$/);
}

test("reordered scenes and public references survive reload and restoring an older version", async ({page}) => {
  await page.goto("/studio");
  const nav = page.getByRole("navigation", {name: "Studio 工作区"});
  await nav.getByRole("link", {name: "剧情设计", exact: true}).click();
  await expect(page).toHaveURL(/\/stories$/);

  const title = page.getByLabel("剧情标题");
  const brief = page.getByLabel("剧情梗概");
  const scene = page.getByLabel("场景名称");
  const script = page.getByLabel("剧本正文");
  await title.fill("午夜来电");
  await brief.fill("一通来自明天的电话。");
  await scene.fill("回拨");
  await script.fill("电话已经停机。");
  await page.getByRole("button", {name: "添加场景"}).click();
  await scene.fill("铃响");
  await page.getByLabel("任务目标").fill("接起听筒");
  await script.fill("【音效】铃声响起。");
  await page.getByRole("button", {name: "上移场景"}).click();

  // This character is provided by the isolated Playwright API fixture.
  const character = "合成无草稿验收角色";
  await page.getByLabel("设定类型").selectOption("character");
  await page.getByLabel("搜索设定资料").fill(character);
  await page.getByRole("button", {name: `查看 ${character}`, exact: true}).click();
  await expect(page.getByText("有限偏置", {exact: true})).toBeVisible();
  await expect(page.getByRole("link", {name: "新标签页查看完整资料"})).toHaveAttribute("href", /\/canon\//);
  await page.getByRole("button", {name: `绑定 ${character}`, exact: true}).click();
  await saveDraft(page, 1);
  const original = page.url();

  await page.reload();
  await expect(title).toHaveValue("午夜来电");
  await expect(brief).toHaveValue("一通来自明天的电话。");
  await expect(scene).toHaveValue("铃响");
  await expect(page.getByLabel("任务目标")).toHaveValue("接起听筒");
  await expect(script).toHaveValue("【音效】铃声响起。");
  await expect(page.getByRole("button", {name: `解除绑定 ${character}`})).toBeVisible();
  await page.getByRole("button", {name: "下一场"}).click();
  await expect(scene).toHaveValue("回拨");
  await expect(script).toHaveValue("电话已经停机。");
  await script.fill("电话接通了。");
  await saveDraft(page, 2);

  await page.getByRole("button", {name: "版本记录"}).click();
  await page.getByRole("button", {name: /^v1\s+午夜来电/}).click();
  const version = page.getByRole("dialog", {name: "查看版本 v1"});
  await expect(version.getByRole("article")).toContainText("电话已经停机。");
  await version.getByRole("button", {name: "载入此版本"}).click();
  await expect(page.getByText("未保存", {exact: true})).toBeVisible();
  await page.getByRole("button", {name: "下一场"}).click();
  await expect(script).toHaveValue("电话已经停机。");
  await saveDraft(page, 3);
  await expect(page).toHaveURL(original);
  await page.getByRole("button", {name: /^v2\s+午夜来电/}).click();
  await expect(page.getByRole("dialog", {name: "查看版本 v2"})).toContainText("电话接通了。");
});

test("mobile Markdown import saves a separate draft and exports the previewed scenes", async ({page}) => {
  await page.setViewportSize({width: 390, height: 844});
  await page.goto("/stories");
  const originalTitle = `保留原稿-${randomUUID().slice(0, 8)}`;
  await page.getByLabel("剧情标题").fill(originalTitle);
  await saveDraft(page, 1);
  const original = page.url();

  await page.getByRole("button", {name: "导入", exact: true}).click();
  const dialog = page.getByRole("dialog", {name: "导入剧本"});
  const markdown = "# 末班车\n\n空车抵站。\n\n## 站台\n\n任务目标：上车\n\n**司机** 末班了。\n\n## 车厢\n\n【演出】灯灭。";
  await dialog.getByLabel("选择剧本文件").setInputFiles({
    name: "ride.md", mimeType: "text/markdown", buffer: Buffer.from(markdown),
  });
  await dialog.getByRole("button", {name: "导入为新稿"}).click();
  await expect(page).toHaveURL(/\/stories$/);
  await expect(page.getByLabel("剧情梗概")).toHaveValue("空车抵站。");
  await expect(page.getByLabel("任务目标")).toHaveValue("上车");
  await saveDraft(page, 1);
  await expect(page).not.toHaveURL(original);
  await page.getByRole("button", {name: "全篇预览"}).click();
  const preview = page.getByRole("article", {name: "全篇预览"});
  await expect(preview.getByRole("heading", {level: 3})).toHaveText([/站台/, /车厢/]);
  await expect(preview).toContainText("司机 末班了。");
  await expect(preview).toContainText("【演出】灯灭。");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);

  const pending = page.waitForEvent("download");
  await page.getByRole("button", {name: "导出", exact: true}).click();
  const download = await pending;
  expect(download.suggestedFilename()).toBe("末班车.md");
  const exported = await readFile(await download.path(), "utf8");
  expect(exported).toContain("剧情草稿 · 非 Canon");
  expect(exported).toContain("**司机** 末班了。");
  expect(exported).toContain("【演出】灯灭。");

  await page.getByRole("button", {name: "草稿库"}).click();
  const library = page.getByRole("dialog", {name: "剧情草稿库"});
  await library.getByLabel("查找草稿").fill(originalTitle);
  await library.getByRole("button", {name: originalTitle}).click();
  await expect(page).toHaveURL(original);
  await expect(page.getByLabel("剧情标题")).toHaveValue(originalTitle);
});

test("a stale tab can save a copy after a conflict without overwriting the newer draft", async ({page, context}) => {
  await page.goto("/stories");
  await page.getByLabel("剧情标题").fill("两种结局");
  await saveDraft(page, 1);
  const other = await context.newPage();
  await other.goto(page.url());
  await expect(other.getByText("已保存 · v1", {exact: true})).toBeVisible();
  await page.getByLabel("剧本正文").fill("她留下了。");
  await saveDraft(page, 2);

  const script = other.getByLabel("剧本正文");
  await script.fill("她走了。");
  const save = other.waitForResponse((response) =>
    response.request().method() === "PUT" && response.url().includes("/api/story-drafts/"));
  await other.getByRole("button", {name: "保存草稿"}).click();
  expect((await save).status()).toBe(409);
  await expect(script).toHaveValue("她走了。");
  await other.getByRole("alert").getByRole("button", {name: "另存为新稿"}).click();
  await expect(other.getByText("已保存 · v1", {exact: true})).toBeVisible();
  await expect(other).not.toHaveURL(page.url());
  await other.reload();
  await expect(script).toHaveValue("她走了。");
  await page.reload();
  await expect(page.getByLabel("剧本正文")).toHaveValue("她留下了。");
});

test("an imported revision preserves bound references and only commits on explicit save", async ({page}) => {
  await page.goto("/stories");
  await page.getByLabel("剧情标题").fill("初稿");
  await page.getByLabel("剧本正文").fill("最初的台词");
  const character = "合成无草稿验收角色";
  await page.getByLabel("搜索设定资料").fill(character);
  await page.getByRole("button", {name: `绑定 ${character}`, exact: true}).click();
  await saveDraft(page, 1);
  const original = page.url();
  await page.getByLabel("剧本正文").fill("保留中的改动");
  await page.getByRole("button", {name: "导入", exact: true}).click();
  await page.getByLabel("待导入的剧本").fill("# 修订稿\n\n## 重写\n\n修改后的台词");
  const revise = page.getByRole("button", {name: "导入为当前稿修订"});
  page.once("dialog", (dialog) => dialog.dismiss());
  await revise.click();
  await expect(page.getByLabel("剧本正文")).toHaveValue("保留中的改动");
  page.once("dialog", (dialog) => dialog.accept());
  await revise.click();
  await expect(page.getByRole("article")).toContainText("修改后的台词");
  await expect(page.getByText("未保存", {exact: true})).toBeVisible();
  await expect(page.getByRole("button", {name: `解除绑定 ${character}`})).toBeVisible();
  await page.keyboard.press("Control+s");
  await expect(page.getByText("已保存 · v2", {exact: true})).toBeVisible();
  await expect(page).toHaveURL(original);
  await page.getByRole("button", {name: "版本记录"}).click();
  await page.getByRole("button", {name: /^v1\s+初稿/}).click();
  await expect(page.getByRole("dialog")).toContainText("最初的台词");
});

test("a committed save awaiting recovery keeps export available and prevents duplicate writes", async ({page}) => {
  let posts = 0;
  await page.route("**/api/story-drafts", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    posts++;
    await route.fulfill({status: 503, json: {error: {
      code: "PERSISTENCE_COMMITTED_RECOVERY_PENDING", message: "Committed", stage: "persistence",
      retryable: false, details: {}, audit: null,
    }}});
  });
  await page.goto("/stories");
  await page.getByLabel("剧本正文").fill("备份内容");
  const save = page.getByRole("button", {name: "保存草稿"});
  await save.click();
  await expect(page.getByRole("alert").filter({hasText: "草稿已经写入"})).toBeVisible();
  await expect(save).toBeDisabled();
  await page.keyboard.press("Control+s");
  const pending = page.waitForEvent("download");
  await page.getByRole("button", {name: "导出", exact: true}).click();
  const backup = await pending;
  expect(await readFile(await backup.path(), "utf8")).toContain("备份内容");
  expect(posts).toBe(1);
});
