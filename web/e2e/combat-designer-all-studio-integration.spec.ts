import {createHash} from "node:crypto";
import {mkdirSync} from "node:fs";
import {dirname, resolve} from "node:path";
import {expect, test} from "@playwright/test";

const FAKE_API = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";

function fakeApi(path: string): string {
  return `${FAKE_API}${path}`;
}

function sha256Json(value: unknown): string {
  return createHash("sha256").update(JSON.stringify(value) ?? "null", "utf8").digest("hex");
}

function screenshotPath(filename: string): string {
  const output = resolve(process.env.COMBAT_DESIGNER_EVIDENCE_DIR ?? "test-results", filename);
  mkdirSync(dirname(output), {recursive: true});
  return output;
}

function acceptProviderConsent(page: import("@playwright/test").Page, verify?: (message: string) => void) {
  page.once("dialog", async (dialog) => {
    verify?.(dialog.message());
    await dialog.accept();
  });
}

test.beforeEach(async ({page}) => {
  await page.route("**/api/**", async (route) => {
    const incoming = new URL(route.request().url());
    const response = await route.fetch({url: fakeApi(`${incoming.pathname}${incoming.search}`)});
    await route.fulfill({response});
  });
  await page.route("**/api/settings/llm", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      schema_version: "web-llm-provider-settings/0.1",
      configuration_source: "user_settings",
      configuration_status: "ready",
      provider: "deepseek",
      model: "fake-provider",
      base_url: "http://127.0.0.1/fake-provider",
      api_key_configured: true,
      api_key_masked: "••••••••",
      credential_source: "user_settings",
      error_code: null,
      providers: [],
    }),
  }));
});

test.afterEach(async ({page}) => {
  await page.unrouteAll({behavior: "ignoreErrors"});
});

test("Studio role entry keeps its identity and the five views retain staged design requirements", async ({page}) => {
  await page.goto("/studio?canon_character=char_office_006");
  const studioEntry = page.getByRole("link", {name: "打开战斗技能设计台"});
  await expect(studioEntry).toBeVisible({timeout: 20_000});
  await expect(studioEntry).toHaveAttribute("href", /character_id=char_office_006.*view=overview.*from=studio/);
  await studioEntry.click();

  const context = page.getByTestId("combat-character-context");
  await expect(context).toHaveAttribute("data-character-id", "char_office_006", {timeout: 30_000});
  await expect(page.getByTestId("combat-module-overview")).toBeVisible();
  let url = new URL(page.url());
  expect(url.searchParams.get("character_id")).toBe("char_office_006");
  expect(url.searchParams.get("from")).toBe("studio");
  expect(url.searchParams.get("view")).toBe("overview");
  await page.setViewportSize({width: 1440, height: 900});
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({path: screenshotPath("combat-designer-all-studio-overview.png"), fullPage: true});
  await page.setViewportSize({width: 1280, height: 800});
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({path: screenshotPath("combat-designer-all-studio-overview-1280x800.png"), fullPage: true});
  await page.setViewportSize({width: 390, height: 844});
  await expect(page.getByTestId("combat-module-overview")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
    .toBe(true);
  await page.screenshot({path: screenshotPath("combat-designer-all-studio-overview-mobile.png"), fullPage: true});
  await page.setViewportSize({width: 1440, height: 900});

  await page.getByRole("tab", {name: "设计要求"}).click();
  const brief = page.getByLabel("角色战斗设计要求");
  await expect(brief).toBeVisible();
  const stagedBrief = "隔离工作台验收：要求说明在模块切换后继续保留，并明确标记尚未写入 Draft。";
  await brief.fill(stagedBrief);
  await expect(page.locator(".combat-save-state")).toContainText("本机暂存 · 未写入 Draft");

  await page.getByRole("tab", {name: "AI 生成"}).click();
  await expect(page.getByTestId("combat-generation-start")).toBeVisible();
  await expect(page.locator(".combat-save-state")).toContainText("本机暂存 · 未写入 Draft");
  url = new URL(page.url());
  expect(url.searchParams.get("character_id")).toBe("char_office_006");
  expect(url.searchParams.get("view")).toBe("generation");
  expect(url.searchParams.get("from")).toBe("studio");

  await page.getByRole("tab", {name: "方案审核"}).click();
  await expect(page.getByTestId("combat-module-review-status")).toBeVisible();
  await expect(page.locator(".combat-save-state")).toContainText("本机暂存 · 未写入 Draft");
  await page.reload();
  await expect(page.getByTestId("combat-module-review-status")).toBeVisible({timeout: 30_000});
  url = new URL(page.url());
  expect(url.searchParams.get("character_id")).toBe("char_office_006");
  expect(url.searchParams.get("view")).toBe("review");
  expect(url.searchParams.get("from")).toBe("studio");

  await page.getByRole("tab", {name: "问题处理"}).click();
  await expect(page.getByTestId("combat-problem-view")).toBeVisible();
  await expect(page.getByTestId("combat-problem-view")).toContainText("Runtime 验证与 Canon 发布仍是独立状态");
  await page.goBack();
  await expect(page.getByTestId("combat-module-review-status")).toBeVisible();
  await page.goForward();
  await expect(page.getByTestId("combat-problem-view")).toBeVisible();
});

test("repair issue return restores the original skill and focus path", async ({page, request}) => {
  const fixtureResponse = await request.get(fakeApi("/__test__/mechanic-recovery/fixture"));
  expect(fixtureResponse.ok()).toBeTruthy();
  const fixture = await fixtureResponse.json() as {character_id: string; draft_id: string};
  const draftResponse = await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${fixture.draft_id}`));
  expect(draftResponse.ok()).toBeTruthy();
  const draft = await draftResponse.json();
  const issue = draft.validation.issues.find((item: {field_path: string}) => item.field_path.startsWith("skills."));
  expect(issue, JSON.stringify(draft.validation.issues)).toBeTruthy();
  const slot = issue.field_path.match(/^skills\.(basic_attack|passive|e|q|support|r)/)?.[1];
  expect(slot).toBeTruthy();
  const querySkill = ({basic_attack: "sk-basic", passive: "sk-passive", e: "sk-e", q: "sk-q", support: "sk-support", r: "sk-r"} as Record<string, string>)[slot];

  await page.goto(`/skills?character_id=${encodeURIComponent(fixture.character_id)}&draft_id=${encodeURIComponent(fixture.draft_id)}&view=repair&skill=${querySkill}&focus=${encodeURIComponent(issue.field_path)}&from=studio`);
  await expect(page.getByTestId("combat-problem-view")).toBeVisible({timeout: 30_000});
  const issueGroupCount = await page.getByTestId("combat-current-draft-problem-group").count();
  expect(issueGroupCount).toBeLessThan(draft.validation.issues.length);
  const issueCard = page.locator(`[data-issue-path="${issue.field_path}"]`);
  const issueGroup = page.getByTestId("combat-current-draft-problem-group").filter({has: issueCard});
  await expect(issueGroup).toBeVisible();
  await expect(issueGroup).toContainText("原始校验诊断");
  await page.screenshot({path: screenshotPath("combat-designer-old-draft-problems.png"), fullPage: true});
  await issueGroup.locator("details > summary").click();
  await expect(issueCard).toBeVisible();
  await issueCard.getByRole("button", {name: "定位此项"}).click();

  const url = new URL(page.url());
  expect(url.searchParams.get("view")).toBe("review");
  expect(url.searchParams.get("skill")).toBe(querySkill);
  expect(url.searchParams.get("focus")).toBe(issue.field_path);
  const targetPath = issue.field_path === `skills.${slot}` ? `skills.${slot}.name` : issue.field_path;
  const target = page.locator(`[data-diagnostic-path="${targetPath}"]`).first();
  await expect(target).toBeVisible();
  await expect(target).toBeFocused();
});
