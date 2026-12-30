import {mkdirSync, writeFileSync} from "node:fs";
import {resolve} from "node:path";
import {expect, test, type BrowserContext} from "@playwright/test";

const api = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const evidence = process.env.COMBAT_DESIGNER_EVIDENCE_DIR ?? "test-results/new-character-p1";
async function configureFakeSettings(context: BrowserContext) {
  await context.route("**/api/settings/llm", (route) => route.fulfill({
    status: 200, contentType: "application/json", body: JSON.stringify({
      schema_version: "web-llm-provider-settings/0.1", configuration_source: "user_settings",
      configuration_status: "ready", provider: "deepseek", model: "fake-model",
      base_url: "https://api.deepseek.com", error_code: null,
      api_key_configured: true, api_key_masked: "••••••••", credential_source: "user_settings", providers: [],
    }),
  }));
}

test("new character reopens the exact V6 candidate in a clean session and saves reviewed values and relations", async ({browser, request}) => {
  test.setTimeout(120_000);
  mkdirSync(evidence, {recursive: true});
  const firstContext = await browser.newContext({viewport: {width: 1440, height: 1000}});
  await configureFakeSettings(firstContext);
  const first = await firstContext.newPage();
  await first.goto("http://127.0.0.1:3100/skills?character_id=char_launch_001");
  await expect(first.getByLabel("选择世界观角色")).toHaveValue("char_launch_001", {timeout: 30_000});
  await expect(first.getByTestId("combat-ai-candidate-state")).toHaveText("无待审核候选", {timeout: 30_000});
  let emptyCandidateLookupCount = 0;
  let markEmptyLookupStarted!: () => void;
  let releaseEmptyLookup!: () => void;
  const emptyLookupStarted = new Promise<void>((resolveStarted) => { markEmptyLookupStarted = resolveStarted; });
  const emptyLookupGate = new Promise<void>((resolveGate) => { releaseEmptyLookup = resolveGate; });
  await first.route("**/ai/generation-runs/latest**", async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get("generation_contract") === "combat_designer_v6_unified" && emptyCandidateLookupCount === 0) {
      emptyCandidateLookupCount += 1;
      markEmptyLookupStarted();
      await emptyLookupGate;
    }
    await route.continue();
  });
  const createRoleClick = first.getByRole("button", {name: "新建角色草稿"}).click();
  await emptyLookupStarted;
  await expect(first.getByTestId("combat-ai-candidate-state")).toHaveText("正在读取 AI 方案");
  await first.screenshot({path: resolve(evidence, "new-role-no-candidate-loading.png")});
  releaseEmptyLookup();
  await createRoleClick;
  await expect(first.getByText("空白角色草稿已保存；可填写角色需求并启动 AI 创作。不会写入正式 Canon。")).toBeVisible();
  expect(emptyCandidateLookupCount).toBe(1);
  await expect(first.getByTestId("combat-ai-candidate-state")).toHaveText("无待审核候选");
  await expect(first.getByTestId("persisted-v6-candidate")).toHaveCount(0);
  const characterId = new URL(first.url()).searchParams.get("character_id")!;
  await first.getByLabel("角色战斗设计要求").fill("NEW_CHARACTER_P1：以霜势资源循环为核心，普攻与E积累，Q兑现，Support协奏；命座分别影响普攻、资源、护印、治疗、冷却和支援。" );
  const started = first.waitForResponse((response) => response.request().method() === "POST" && new URL(response.url()).pathname.endsWith("/ai/generation-runs"));
  first.once("dialog", (dialog) => dialog.accept());
  await expect(first.getByRole("button", {name: "生成完整技能方案", exact: true})).toBeEnabled();
  await first.getByRole("button", {name: "生成完整技能方案", exact: true}).click();
  const accepted = await started;
  expect(accepted.status()).toBe(202);
  const runId = (await accepted.json()).run_id;
  const runUrl = `${api}/api/combat-designer/ai/generation-runs/${runId}`;
  await expect.poll(async () => (await (await request.get(runUrl)).json()).status, {timeout: 40_000}).not.toMatch(/QUEUED|RUNNING/);
  const run = await (await request.get(runUrl)).json();
  writeFileSync(resolve(evidence, "new-character-run.json"), JSON.stringify(run, null, 2));
  expect(run.status, JSON.stringify(run.error)).toBe("SUCCEEDED");
  await expect(first.getByTestId("v6-candidate-acceptance")).toBeVisible({timeout: 30_000});
  await expect(first.getByTestId("combat-ai-candidate-state")).toHaveText("正在审核 AI 方案");
  const numericRows = first.locator('[data-testid^="v6-numeric-row-"]');
  await expect(numericRows).toHaveCount(run.integrated_numeric_design.initial.proposal.values.length);
  for (const value of run.integrated_numeric_design.initial.proposal.values) {
    const row = first.getByTestId(`v6-numeric-row-${value.target_id ?? value.authoring_id}`);
    const heading = await row.locator("th").innerText();
    expect(heading).not.toMatch(/basic_attack|cooldown_seconds|action_time_seconds|resource_frost|main resource/);
    await expect(row.getByRole("spinbutton")).toHaveValue(String(value.value));
  }
  await first.getByTestId("v6-numeric-row-skill_basic_attack_action_time_seconds").scrollIntoViewIfNeeded();
  await numericRows.first().locator("xpath=ancestor::fieldset[1]").screenshot({path: resolve(evidence, "new-character-numeric-review.png")});
  const relations = first.getByTestId("v6-constellation-relations");
  const relationLabels: Record<string, string[]> = {
    C1: ["普通攻击", "普攻回响伤害倍率"],
    C2: ["E 技能", "霜势"],
    C3: ["等级增加 3 级", "普通攻击", "Q 技能"],
    C4: ["独立状态", "护印疗愈量"],
    C5: ["Q 技能", "E 技能", "减冷却秒数"],
    C6: ["支援切入时", "Support 技能", "触发上限设为 2"],
  };
  for (const identity of ["C1", "C2", "C3", "C4", "C5", "C6"]) {
    const relation = relations.getByTestId(`v6-constellation-relation-${identity}`);
    await expect(relation).toContainText("触发：");
    await expect(relation).not.toContainText("机制关联尚未确定");
    await expect(relation).not.toContainText("基础规则缺失");
    await expect(relation).toContainText("实际效果：");
    for (const label of relationLabels[identity]) await expect(relation).toContainText(label);
    expect(await relation.locator("details").count()).toBeGreaterThan(1);
  }
  await relations.scrollIntoViewIfNeeded();
  await relations.screenshot({path: resolve(evidence, "new-character-constellation-relations.png")});
  const c2 = relations.getByTestId("v6-constellation-relation-C2");
  await c2.getByText("查看关联：E 技能", {exact: true}).click();
  await c2.getByRole("button", {name: "定位关联技能", exact: true}).click();
  await expect(first.getByTestId("v6-skill-review-e")).toBeInViewport();
  await c2.getByText("查看关联：E 的霜势获取量", {exact: true}).click();
  await c2.getByRole("button", {name: "定位关联数值", exact: true}).click();
  await expect(first.getByTestId("v6-numeric-row-mechanic_review_resource_gain")).toBeInViewport();
  const beforeSession = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {params: {character_id: characterId, run_id: runId}})).json();
  await firstContext.close();

  const switchContext = await browser.newContext();
  await configureFakeSettings(switchContext);
  const switchPage = await switchContext.newPage();
  let releaseLateLookup!: () => void;
  let markLateLookupStarted!: () => void;
  let markLateLookupFinished!: () => void;
  const lateLookupGate = new Promise<void>((resolveGate) => { releaseLateLookup = resolveGate; });
  const lateLookupStarted = new Promise<void>((resolveStarted) => { markLateLookupStarted = resolveStarted; });
  const lateLookupFinished = new Promise<void>((resolveFinished) => { markLateLookupFinished = resolveFinished; });
  await switchPage.route("**/ai/generation-runs/latest**", async (route) => {
    const url = new URL(route.request().url());
    const isSelectedRoleV6Lookup = url.searchParams.get("character_id") === characterId
      && url.searchParams.get("generation_contract") === "combat_designer_v6_unified";
    if (isSelectedRoleV6Lookup) {
      markLateLookupStarted();
      await lateLookupGate;
      await route.continue();
      markLateLookupFinished();
      return;
    }
    await route.continue();
  });
  await switchPage.goto(`http://127.0.0.1:3100/skills?character_id=${characterId}&view=overview`);
  await lateLookupStarted;
  await expect(switchPage.getByTestId("combat-ai-candidate-state")).toHaveText("正在读取 AI 方案");
  await expect(switchPage.getByLabel("选择世界观角色")).toBeVisible();
  await switchPage.screenshot({path: resolve(evidence, "candidate-lookup-held-before-role-switch.png")});
  const beforeRoleSwitch = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {params: {character_id: characterId, run_id: runId}})).json();
  await switchPage.getByLabel("选择世界观角色").selectOption("char_launch_001");
  await expect(switchPage.getByTestId("combat-character-context")).toHaveAttribute("data-character-id", "char_launch_001", {timeout: 30_000});
  await expect(switchPage.getByTestId("combat-ai-candidate-state")).toHaveText("无待审核候选", {timeout: 30_000});
  releaseLateLookup();
  await lateLookupFinished;
  await expect(switchPage.getByTestId("combat-character-context")).toHaveAttribute("data-character-id", "char_launch_001");
  await expect(switchPage.getByTestId("combat-ai-candidate-state")).toHaveText("无待审核候选");
  await expect(switchPage.getByTestId("persisted-v6-candidate")).toHaveCount(0);
  await switchPage.screenshot({path: resolve(evidence, "role-switch-after-late-candidate-response.png")});
  const afterRoleSwitch = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {params: {character_id: characterId, run_id: runId}})).json();
  expect(afterRoleSwitch.drafts).toEqual(beforeRoleSwitch.drafts);
  expect(afterRoleSwitch.run.audits).toEqual(beforeRoleSwitch.run.audits);
  expect(afterRoleSwitch.run.revision).toBe(beforeRoleSwitch.run.revision);
  await switchContext.close();

  const freshContext = await browser.newContext({viewport: {width: 1440, height: 1000}});
  await configureFakeSettings(freshContext);
  const page = await freshContext.newPage();
  let delayedDiscoveryCount = 0;
  await page.route("**/ai/generation-runs/latest**", async (route) => {
    const url = new URL(route.request().url());
    const isV6Lookup = url.searchParams.get("generation_contract") === "combat_designer_v6_unified";
    if (isV6Lookup && delayedDiscoveryCount === 0) {
      delayedDiscoveryCount += 1;
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 1800));
    }
    const response = await route.fetch();
    await route.fulfill({response});
  });
  // This is the actual All Studio role-workbench Combat module entry URL.
  await page.goto(`http://127.0.0.1:3100/skills?character_id=${characterId}&view=overview&from=studio`);
  expect(await page.evaluate(() => sessionStorage.getItem(`combat-skillkit-generation:${new URL(location.href).searchParams.get("character_id")}`))).toBeNull();
  await expect.poll(() => delayedDiscoveryCount).toBe(1);
  await expect(page.getByTestId("combat-ai-candidate-state")).not.toHaveText("无待审核候选");
  const recovery = page.getByTestId("persisted-v6-candidate");
  await expect(recovery).toContainText("有一份待审核的 AI 技能方案", {timeout: 30_000});
  await expect(recovery).toContainText(runId);
  await expect(recovery).toContainText("方案摘要：");
  await expect(page.getByTestId("combat-ai-candidate-state")).toHaveText("AI 方案待审核");
  await expect(page.getByTestId("overview-ai-candidate-state")).toContainText("AI 方案待审核");
  await expect(page.getByTestId("current-work-status")).toContainText("等待你继续审核");
  await expect(page.getByTestId("current-draft-work-status")).toContainText("当前 Draft 尚未采纳");
  await expect(page.getByTestId("combat-module-overview")).not.toContainText("0/5 个必需技能已生成");
  await expect(page.getByTestId("current-draft-skill-summary")).not.toHaveAttribute("open", "");
  await page.screenshot({path: resolve(evidence, "fresh-session-pending-entry.png")});
  const afterDiscovery = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {params: {character_id: characterId, run_id: runId}})).json();
  expect(afterDiscovery.drafts).toEqual(beforeSession.drafts);
  expect(afterDiscovery.run.audits).toEqual(beforeSession.run.audits);
  expect(afterDiscovery.run.revision).toBe(beforeSession.run.revision);

  await recovery.getByRole("button", {name: "继续审核"}).click();
  const review = page.getByTestId("v6-candidate-acceptance");
  await expect(review).toBeVisible();
  await expect(page.getByTestId("combat-ai-candidate-state")).toHaveText("正在审核 AI 方案");
  await expect(review.getByTestId("v6-constellation-relations")).toContainText("护印疗愈");
  await expect(page.getByTestId("v6-skill-review-basic_attack")).toBeVisible();
  await page.screenshot({path: resolve(evidence, "fresh-session-resumed-review.png")});
  const editedTarget = "skill_basic_attack_action_time_seconds";
  await review.getByTestId(`v6-numeric-row-${editedTarget}`).getByRole("spinbutton").fill("12.5");
  await review.getByTestId("v6-check-impact").click();
  const impact = page.getByTestId("v6-candidate-impact");
  await expect(impact).not.toContainText("阻止保存");
  await review.getByTestId("v6-save-draft").click();
  await expect(page.getByTestId("v6-candidate-saved")).toContainText("revision 1", {timeout: 30_000});
  await expect(page.getByTestId("combat-ai-candidate-state")).toHaveText("AI 方案已采纳到 Draft");
  await expect(page.getByTestId("persisted-v6-candidate")).toContainText("AI 方案已采纳到 Draft");
  const saved = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {params: {character_id: characterId, run_id: runId}})).json();
  expect(saved.integrity_check).toBe("ok");
  const draft = saved.drafts.find((item: {schema_version: string}) => item.schema_version === "combat_authoring_draft_v1");
  expect(draft.payload.numeric.values.find((value: {target_id: string}) => value.target_id === editedTarget).value).toBe("12.5");
  expect(draft.payload.numeric.constellations.map((value: {mechanic_modifiers: unknown}) => value.mechanic_modifiers))
    .toEqual(run.integrated_numeric_design.initial.proposal.constellations.map((value: {mechanic_modifiers: unknown}) => value.mechanic_modifiers));
  expect(draft.payload.finalization.status).toBe("IN_PROGRESS");
  await page.reload();
  await expect(page.getByTestId("combat-character-context")).toContainText("revision 1", {timeout: 30_000});
  await expect(page.getByTestId(`v6-numeric-row-${editedTarget}`)).toContainText("12.5");
  await expect(page.getByTestId("combat-ai-candidate-state")).toHaveText("AI 方案已采纳到 Draft");
  const appliedReviewStatus = page.getByTestId("combat-module-review-status");
  await expect(appliedReviewStatus).toContainText("已采纳的 AI 方案");
  await expect(appliedReviewStatus).not.toContainText(/待接受候选|仍与 Draft 分离|尚未采纳/);
  await expect(page.getByTestId("v6-candidate-acceptance")).toHaveCount(0);
  await expect(page.getByTestId("v6-save-draft")).toHaveCount(0);
  await expect(page.getByText("AI 建议 · 未确认", {exact: true})).toHaveCount(0);
  await expect(page.getByText("审核状态：生成候选，尚未采纳", {exact: true})).toHaveCount(0);
  const history = page.getByTestId("v6-candidate-history");
  await expect(history).toBeVisible();
  await expect(history.getByTestId(`v6-numeric-row-${editedTarget}`)).toContainText("12.5");
  await expect(history.getByTestId("v6-candidate-acceptance-audit")).toHaveCount(1);
  await history.scrollIntoViewIfNeeded();
  await page.screenshot({path: resolve(evidence, "applied-candidate-history-read-only.png")});
  await history.getByTestId("v6-candidate-acceptance-audit").locator("summary").first().click();
  await expect(history.getByTestId("v6-acceptance-audit-0")).toContainText("完整采纳");
  await page.screenshot({path: resolve(evidence, "applied-candidate-history-audit.png")});
  await expect(page.getByRole("button", {name: "查看原方案与审计"})).toBeVisible();
  await page.getByRole("button", {name: "查看原方案与审计"}).click();
  await expect(page.getByTestId("v6-candidate-history")).toBeVisible();
  await expect(page.getByTestId("v6-save-draft")).toHaveCount(0);
  for (const [identity, labels] of Object.entries(relationLabels)) {
    const relation = page.getByTestId(`v6-constellation-relation-${identity}`);
    for (const label of labels) await expect(relation).toContainText(label);
  }
  await page.screenshot({path: resolve(evidence, "saved-and-refreshed.png")});
  writeFileSync(resolve(evidence, "sqlite-persistence.json"), JSON.stringify(saved, null, 2));
  await page.goto("http://127.0.0.1:3100/skills?character_id=char_launch_001&view=overview&from=studio");
  await expect(page.getByTestId("combat-character-context")).toHaveAttribute("data-character-id", "char_launch_001", {timeout: 30_000});
  await expect(page.getByTestId("combat-ai-candidate-state")).toHaveText("无待审核候选", {timeout: 30_000});
  await expect(page.getByTestId("persisted-v6-candidate")).toHaveCount(0);
  await freshContext.close();
});
