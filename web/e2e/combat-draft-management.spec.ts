import {mkdirSync, mkdtempSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {expect, test, type Page} from "@playwright/test";

const FAKE_API = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const CHARACTER_ID = "char_office_006";
const SCREENSHOT_DIR = process.env.COMBAT_E2E_SCREENSHOT_DIR
  ?? mkdtempSync(join(tmpdir(), "game-ai-agent-combat-draft-management-"));

function fakeApi(path: string): string {
  return `${FAKE_API}${path}`;
}

async function capture(page: Page, filename: string) {
  mkdirSync(SCREENSHOT_DIR, {recursive: true});
  await page.screenshot({path: join(SCREENSHOT_DIR, filename)});
}

test("Combat workbench unifies draft, skill, growth, and Design-first flows", async ({page, request, browser}) => {
  test.setTimeout(180_000);
  mkdirSync(SCREENSHOT_DIR, {recursive: true});
  await page.setViewportSize({width: 1440, height: 900});
  const generationSubmissions: string[] = [];
  page.on("request", (browserRequest) => {
    const url = new URL(browserRequest.url());
    if (browserRequest.method() === "POST" && url.pathname === "/api/combat-designer/ai/generation-runs") {
      generationSubmissions.push(url.pathname);
    }
  });

  const draftsResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${CHARACTER_ID}`));
  expect(draftsResponse.ok()).toBeTruthy();
  expect((await draftsResponse.json()).drafts).toHaveLength(0);

  await page.goto(`/skills?character_id=${CHARACTER_ID}&view=overview&from=studio`);
  await expect(page.getByTestId("combat-selected-character")).toBeVisible({timeout: 30_000});
  await expect(page.locator(".v6-b1-review-entry")).toHaveCount(0);
  const moreOperations = page.locator(".header-secondary-actions");
  await moreOperations.locator("summary").click();
  await expect(moreOperations.getByRole("link", {name: "隔离 B1 机制修订"})).toHaveAttribute("href", "/skills/v6-b1-revision");
  await moreOperations.locator("summary").click();
  await expect(page.getByTestId("authoring-draft-list")).toBeVisible();
  await expect(page.locator(".combat-authoring-draft-manager")).toContainText("还没有保存的方案");
  await expect(page.locator(".combat-module-overview")).toBeVisible();
  await expect(page.locator(".combat-legacy-panel")).toBeHidden();
  expect(generationSubmissions).toHaveLength(0);
  expect((await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${CHARACTER_ID}`))).json()).drafts).toHaveLength(0);
  expect(generationSubmissions).toHaveLength(0);
  const emptyViewport = await page.evaluate(() => ({height: document.documentElement.scrollHeight, viewport: innerHeight, width: document.documentElement.scrollWidth, viewportWidth: innerWidth}));
  expect(emptyViewport.height).toBe(emptyViewport.viewport);
  expect(emptyViewport.width).toBeLessThanOrEqual(emptyViewport.viewportWidth);
  await page.setViewportSize({width: 1440, height: 900});
  await expect(page.getByRole("tab", {name: "技能总览"})).toBeVisible();
  await capture(page, "01-mahiru-workbench-1440x900.png");
  const firstViewport = await page.evaluate(() => ({
    documentHeight: document.documentElement.scrollHeight,
    viewportHeight: window.innerHeight,
    documentWidth: document.documentElement.scrollWidth,
    viewportWidth: window.innerWidth,
    mainScrollHeight: document.querySelector<HTMLElement>('.combat-designer-main')?.scrollHeight ?? 0,
    mainClientHeight: document.querySelector<HTMLElement>('.combat-designer-main')?.clientHeight ?? 0,
  }));
  expect(firstViewport.documentHeight).toBe(firstViewport.viewportHeight);
  expect(firstViewport.documentWidth).toBeLessThanOrEqual(firstViewport.viewportWidth);
  expect(firstViewport.mainScrollHeight).toBeGreaterThanOrEqual(firstViewport.mainClientHeight);

  await page.setViewportSize({width: 1920, height: 1080});
  await expect(page.getByRole("tab", {name: "AI 创作"})).toBeVisible();
  await capture(page, "01b-mahiru-workbench-1920x1080.png");
  const wideViewport = await page.evaluate(() => ({height: document.documentElement.scrollHeight, viewport: innerHeight, width: document.documentElement.scrollWidth, viewportWidth: innerWidth}));
  expect(wideViewport.height).toBe(wideViewport.viewport);
  expect(wideViewport.width).toBeLessThanOrEqual(wideViewport.viewportWidth);
  await page.setViewportSize({width: 1440, height: 900});

  await page.getByRole("button", {name: "新建空白草稿"}).click();
  await expect(page.getByTestId("authoring-draft-list").getByRole("button").first()).toBeVisible();
  let listResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${CHARACTER_ID}`));
  let draftItems = (await listResponse.json()).drafts as Array<{draft_id: string; revision: number; draft: Record<string, unknown>}>;
  expect(draftItems).toHaveLength(1);
  const originalDraftId = draftItems[0].draft_id;
  const originalNameRow = page.getByTestId("authoring-draft-list").getByRole("button").first();
  await originalNameRow.click();
  await page.getByRole("button", {name: "重命名"}).click();
  await page.getByLabel("方案名称").fill("真昼·初版");
  await page.getByRole("button", {name: "保存名称"}).click();
  await expect(page.getByTestId("authoring-draft-list")).toContainText("真昼·初版");
  const renamedDraftResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${originalDraftId}`));
  const renamedDraft = await renamedDraftResponse.json() as {revision: number; draft: {display_name: string}};
  expect(renamedDraft.draft.display_name).toBe("真昼·初版");
  await capture(page, "01-mahiru-workbench-1440x900.png");
  const cleanBrowser = await browser.newContext({viewport: {width: 1440, height: 900}});
  const cleanPage = await cleanBrowser.newPage();
  await cleanPage.goto(`/skills?character_id=${CHARACTER_ID}&draft_id=${originalDraftId}&view=overview&from=studio`);
  await expect(cleanPage.getByTestId("authoring-draft-list")).toContainText("真昼·初版", {timeout: 30_000});
  await cleanBrowser.close();

  await page.getByRole("tab", {name: "技能编辑"}).click();
  await expect(page.getByTestId("authoring-skill-editor")).toBeVisible();
  await expect(page.locator(".combat-authoring-skill-editor")).toHaveCount(1);
  await capture(page, "03-mahiru-skill-editor-1440x900.png");
  const slots = page.locator(".combat-slot-list button");
  await expect(slots).toHaveCount(6);
  const qSlotBounds = await slots.filter({hasText: /^Q/}).evaluate((element) => {
    const {top, bottom} = element.getBoundingClientRect();
    return {top, bottom, viewportHeight: window.innerHeight};
  });
  expect(qSlotBounds.top).toBeGreaterThanOrEqual(0);
  expect(qSlotBounds.bottom).toBeLessThanOrEqual(qSlotBounds.viewportHeight);
  await slots.filter({hasText: /^Q/}).click();
  await expect(slots.filter({hasText: /^Q/})).toHaveAttribute("aria-current", "page");
  await expect(page.locator(".combat-authoring-skill-editor")).toHaveCount(1);
  await slots.filter({hasText: /^普通攻击/}).click();
  await expect(slots.filter({hasText: /^普通攻击/})).toHaveAttribute("aria-current", "page");
  await expect(page.locator(".combat-authoring-skill-editor")).toHaveCount(1);
  await slots.filter({hasText: /^Q/}).click();
  await expect(slots.filter({hasText: /^Q/})).toHaveAttribute("aria-current", "page");
  await capture(page, "04-mahiru-q-editor-1440x900.png");
  await page.getByRole("tab", {name: "成长与命座"}).click();
  await expect(page.getByTestId("authoring-growth-workspace")).toBeVisible();
  await capture(page, "05-mahiru-growth-1440x900.png");
  await page.getByRole("tab", {name: "技能总览"}).click();
  await page.setViewportSize({width: 1280, height: 720});
  const compactViewport = await page.evaluate(() => ({height: document.documentElement.scrollHeight, viewport: innerHeight, width: document.documentElement.scrollWidth, viewportWidth: innerWidth}));
  expect(compactViewport.height).toBe(compactViewport.viewport);
  expect(compactViewport.width).toBeLessThanOrEqual(compactViewport.viewportWidth);
  await capture(page, "07-mahiru-workbench-1280x720.png");
  await page.setViewportSize({width: 1440, height: 900});

  await page.getByRole("button", {name: "复制草稿"}).click();
  await expect(page.getByTestId("authoring-draft-list").getByRole("listitem")).toHaveCount(2);
  listResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${CHARACTER_ID}`));
  draftItems = (await listResponse.json()).drafts as typeof draftItems;
  expect(draftItems).toHaveLength(2);
  const copiedDraftId = new URL(page.url()).searchParams.get("draft_id");
  expect(copiedDraftId).toBeTruthy();
  expect(copiedDraftId).not.toBe(originalDraftId);

  await page.getByRole("button", {name: "重命名"}).click();
  await page.getByLabel("方案名称").fill("真昼·全新设计");
  await page.getByRole("button", {name: "保存名称"}).click();
  await expect(page.getByTestId("authoring-draft-list")).toContainText("真昼·全新设计");

  await page.reload();
  await expect(page.getByTestId("authoring-draft-list")).toContainText("真昼·全新设计", {timeout: 30_000});
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(copiedDraftId);
  const persistedCopy = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${copiedDraftId}`))).json() as {draft: {display_name: string}};
  expect(persistedCopy.draft.display_name).toBe("真昼·全新设计");

  const originalRow = page.getByTestId("authoring-draft-list").getByRole("button", {name: /真昼·初版/});
  await originalRow.click();
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(originalDraftId);
  await page.getByRole("button", {name: /真昼·全新设计/}).click();
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(copiedDraftId);

  await page.getByRole("tab", {name: "AI 创作"}).click();
  await expect(page.getByTestId("design-first-start")).toBeVisible();
  await page.getByTestId("plan-only-options").locator("summary").click();
  await expect(page.getByTestId("design-first-generate")).toHaveText("生成完整技能策划", {timeout: 30_000});
  await capture(page, "02-mahiru-ai-creation-1440x900.png");
  const brief = page.getByLabel("Design-first 创作要求");
  await brief.fill("工作模式切换时的未保存内容必须交由策划者决定。 ");
  await page.getByRole("tab", {name: "技能编辑"}).click();
  const modeDiscardDialog = page.getByTestId("unsaved-work-dialog");
  await expect(modeDiscardDialog).toBeVisible();
  await modeDiscardDialog.getByRole("button", {name: "取消"}).click();
  await expect(page.getByRole("tab", {name: "AI 创作"})).toHaveAttribute("aria-selected", "true");
  await expect(brief).toHaveValue("工作模式切换时的未保存内容必须交由策划者决定。 ");
  await page.getByRole("tab", {name: "技能编辑"}).click();
  await page.getByTestId("unsaved-work-dialog").getByRole("button", {name: "放弃修改并继续"}).click();
  await expect(page.getByRole("tab", {name: "技能编辑"})).toHaveAttribute("aria-selected", "true");
  const briefAfterModeDiscard = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${copiedDraftId}`))).json() as {draft: {creative_brief: string}};
  expect(briefAfterModeDiscard.draft.creative_brief).not.toContain("工作模式切换时的未保存内容");
  await page.getByRole("tab", {name: "AI 创作"}).click();
  await brief.fill("本机暂存的未保存要求，用于验证切换前的保护。 ");
  await originalRow.click();
  const saveChangesDialog = page.getByTestId("unsaved-work-dialog");
  await expect(saveChangesDialog).toBeVisible();
  await saveChangesDialog.getByRole("button", {name: "保存并继续"}).click();
  await expect(page.getByTestId("authoring-draft-list").getByRole("button", {name: /真昼·初版/})).toHaveAttribute("aria-current", "page");
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(originalDraftId);
  const briefSavedWithDraft = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${copiedDraftId}`))).json() as {draft: {creative_brief: string}};
  expect(briefSavedWithDraft.draft.creative_brief).toContain("本机暂存的未保存要求");

  const copiedRow = page.getByRole("button", {name: /真昼·全新设计/});
  await copiedRow.click();
  await brief.fill("这次修改会在产品对话框中放弃。 ");
  await originalRow.click();
  const discardChangesDialog = page.getByTestId("unsaved-work-dialog");
  await expect(discardChangesDialog).toBeVisible();
  await discardChangesDialog.getByRole("button", {name: "放弃修改并继续"}).click();
  await expect(page.getByRole("button", {name: /真昼·初版/})).toHaveAttribute("aria-current", "page");
  const briefUnchanged = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${copiedDraftId}`))).json() as {draft: {creative_brief: string}};
  expect(briefUnchanged.draft.creative_brief).toContain("本机暂存的未保存要求");

  await page.getByRole("button", {name: "删除草稿"}).click();
  const originalDeleteDialog = page.getByTestId("delete-draft-dialog");
  await expect(originalDeleteDialog).toContainText("真昼·初版");
  await originalDeleteDialog.getByRole("button", {name: "删除这份草稿"}).click();
  await expect(page.getByTestId("authoring-draft-list").getByRole("listitem")).toHaveCount(1);
  await expect(page.locator(".combat-authoring-draft-manager")).toContainText("真昼·全新设计");
  expect((await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${originalDraftId}`))).status()).toBe(404);

  const copiedRowAfterDelete = page.getByRole("button", {name: /真昼·全新设计/});
  await expect(copiedRowAfterDelete).toHaveAttribute("aria-current", "page");
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(copiedDraftId);
  await page.getByRole("button", {name: "删除草稿"}).click();
  const copiedDeleteDialog = page.getByTestId("delete-draft-dialog");
  await expect(copiedDeleteDialog).toContainText("真昼·全新设计");
  await copiedDeleteDialog.getByRole("button", {name: "删除这份草稿"}).click();
  await expect(page.locator(".combat-authoring-draft-manager")).toContainText("还没有保存的方案");
  expect((await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${CHARACTER_ID}`))).json()).drafts).toHaveLength(0);

  const generationBrief = "从明确的战斗判断和队友互动出发，设计一套可供审核的完整技能组。";
  await brief.fill(generationBrief);
  if (!(await page.getByTestId("design-first-generate").isVisible())) {
    await page.getByTestId("plan-only-options").locator("summary").click();
  }
  await expect(page.getByTestId("design-first-generate")).toBeEnabled({timeout: 30_000});
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("不自动 Repair 或重试");
    await dialog.accept();
  });
  await page.getByTestId("design-first-generate").click();
  await expect(page.getByTestId("design-first-review")).toContainText("Fake Provider 策划方案", {timeout: 45_000});
  expect(generationSubmissions).toHaveLength(1);
  const generatedRunId = new URL(page.url()).searchParams.get("run_id");
  expect(generatedRunId).toBeTruthy();
  const history = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/history?character_id=${CHARACTER_ID}`))).json();
  const historyItem = history.runs.find((item: {run_id: string}) => item.run_id === generatedRunId);
  expect(historyItem?.stage_a_ready).toBe(true);
  const otherCharacterDraftCount = (await (await request.get(fakeApi("/api/combat-designer/authoring-drafts?character_id=char_office_002"))).json()).drafts.length;
  const mismatchedRunContext = await browser.newContext({viewport: {width: 1440, height: 900}});
  const mismatchedRunPage = await mismatchedRunContext.newPage();
  await mismatchedRunPage.goto(`/skills?character_id=char_office_002&run_id=${generatedRunId}&view=review&from=studio`);
  await expect(mismatchedRunPage.getByTestId("design-first-review")).toHaveCount(0);
  await expect(mismatchedRunPage.getByText("Fake Provider 策划方案")).toHaveCount(0);
  expect((await (await request.get(fakeApi("/api/combat-designer/authoring-drafts?character_id=char_office_002"))).json()).drafts).toHaveLength(otherCharacterDraftCount);
  await mismatchedRunContext.close();
  await page.getByRole("tab", {name: "AI 创作"}).click();
  await page.getByTestId("plan-only-options").locator("summary").click();
  await expect(page.getByLabel("选择历史核心玩法")).toContainText(historyItem.core_summary || generationBrief);
  await page.getByRole("tab", {name: "方案审核"}).click();
  await expect(page.getByRole("tab", {name: "方案审核"})).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("design-first-markdown-preview")).toContainText("Fake Provider 策划方案");
  await expect(page.getByTestId("combat-module-review-status")).toHaveCount(0);
  await expect(page.getByTestId("v6-candidate-isolation")).toHaveCount(0);
  await expect(page.getByTestId("v6-review-action-bar")).toHaveCount(0);
  await capture(page, "06-design-first-markdown-review-1440x900.png");

  const originalRenderedContent = await page.getByTestId("design-first-markdown-preview").innerText();
  await page.getByRole("button", {name: "编辑源码"}).click();
  const markdownEditor = page.getByLabel("完整技能策划方案（Markdown）");
  const editedMarkdown = `${originalRenderedContent}\n\n## 刷新恢复验证\n\n人工编辑内容应在刷新后保留。`;
  await markdownEditor.fill(editedMarkdown);

  const desktopLayout = await page.locator(".combat-designer-layout[data-module-view='review']").evaluate((element) => ({
    scrollWidth: element.scrollWidth,
    clientWidth: element.clientWidth,
    mainWidth: element.querySelector<HTMLElement>(".combat-designer-main")?.getBoundingClientRect().width ?? 0,
  }));
  expect(desktopLayout.scrollWidth).toBeLessThanOrEqual(desktopLayout.clientWidth + 1);
  expect(desktopLayout.mainWidth).toBeGreaterThan(750);
  const desktopControlsFit = await page.locator(".combat-design-first-review").evaluate((element) => {
    const bounds = element.getBoundingClientRect();
    return [...element.querySelectorAll("input, select, textarea, button")].every((control) => {
      const controlBounds = control.getBoundingClientRect();
      return controlBounds.width === 0 || (controlBounds.left >= bounds.left - 1 && controlBounds.right <= bounds.right + 1);
    });
  });
  expect(desktopControlsFit).toBeTruthy();
  await page.once("dialog", async (dialog) => dialog.accept());
  await page.reload();
  await expect(page.getByTestId("design-first-markdown-preview")).toContainText("人工编辑内容应在刷新后保留", {timeout: 30_000});
  await expect(page.getByTestId("v6-candidate-isolation")).toHaveCount(0);
  expect(generationSubmissions).toHaveLength(1);
  await capture(page, "08-design-first-refresh-restore-1440x900.png");

  await page.setViewportSize({width: 1920, height: 1080});
  const fullDesktop = await page.evaluate(() => ({height: document.documentElement.scrollHeight, viewport: innerHeight, width: document.documentElement.scrollWidth, viewportWidth: innerWidth}));
  expect(fullDesktop.height).toBe(fullDesktop.viewport);
  expect(fullDesktop.width).toBeLessThanOrEqual(fullDesktop.viewportWidth);
  await capture(page, "06b-design-first-review-1920x1080.png");

  await page.setViewportSize({width: 1280, height: 720});
  await expect(page.getByTestId("design-first-review")).toBeVisible();
  const compactLayout = await page.locator(".combat-designer-layout[data-module-view='review']").evaluate((element) => ({
    scrollWidth: element.scrollWidth,
    clientWidth: element.clientWidth,
    layoutColumns: getComputedStyle(element).gridTemplateColumns,
  }));
  expect(compactLayout.scrollWidth).toBeLessThanOrEqual(compactLayout.clientWidth + 1);
  const compactDocument = await page.evaluate(() => ({height: document.documentElement.scrollHeight, viewport: innerHeight, width: document.documentElement.scrollWidth, viewportWidth: innerWidth}));
  expect(compactDocument.height).toBe(compactDocument.viewport);
  expect(compactDocument.width).toBeLessThanOrEqual(compactDocument.viewportWidth);
  await capture(page, "06c-design-first-review-1280x720.png");

  await page.getByRole("button", {name: "另存为新草稿"}).click();
  await expect(page.getByTestId("design-first-review")).toContainText("策划稿已保存", {timeout: 30_000});
  listResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${CHARACTER_ID}`));
  draftItems = (await listResponse.json()).drafts as typeof draftItems;
  expect(draftItems).toHaveLength(1);
  const savedDraftId = new URL(page.url()).searchParams.get("draft_id");
  const savedDraft = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${savedDraftId}`))).json();
  expect(savedDraft.draft.creative_brief).toContain("Fake Provider 策划方案");
  const savedDisplayName = page.getByTestId("authoring-draft-list").getByRole("button").first();
  await expect(savedDisplayName).toContainText("方案");
  await expect(savedDisplayName).toHaveAttribute("aria-current", "page");
  const runId = generatedRunId;
  expect(runId).toBeTruthy();

  await expect(page.getByRole("button", {name: "删除草稿"})).toBeEnabled({timeout: 10_000});
  const finalDeleteResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "DELETE"
    && new URL(response.url()).pathname === `/api/combat-designer/authoring-drafts/${savedDraftId}`,
  );
  await page.getByRole("button", {name: "删除草稿"}).click();
  const finalDeleteDialog = page.getByTestId("delete-draft-dialog");
  await expect(finalDeleteDialog).toContainText("方案");
  await finalDeleteDialog.getByRole("button", {name: "删除这份草稿"}).click();
  const finalDeleteResponse = await finalDeleteResponsePromise;
  expect(finalDeleteResponse.status(), await finalDeleteResponse.text()).toBe(200);
  await expect(page.locator(".combat-authoring-draft-manager")).toContainText("还没有保存的方案");
  expect((await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).status()).toBe(200);
  expect((await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts?character_id=${CHARACTER_ID}`))).json()).drafts).toHaveLength(0);

  await page.goto("/skills?character_id=char_office_002&view=skill_editor&from=studio");
  await expect(page.getByTestId("combat-selected-character")).toContainText("西洛", {timeout: 30_000});
  await expect(page.getByRole("tab", {name: "技能编辑"})).toBeVisible();
  await page.getByRole("tab", {name: "技能编辑"}).click();
  await expect(page.locator(".combat-slot-list button")).toHaveCount(6);
  await expect(page.locator(".combat-skill-editor-card")).toHaveCount(1);
  await capture(page, "09-xiluo-legacy-skill-editor-1440x900.png");
});
