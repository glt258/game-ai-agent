import {mkdirSync} from "node:fs";
import {resolve} from "node:path";

import {expect, test} from "@playwright/test";

const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";
const originalRevision = 22;

test.describe.configure({mode: "serial"});

function screenshotPath(filename: string): string {
  const directory = resolve(process.env.WEB_UX_EVIDENCE_DIR ?? "test-results/ux-simplification");
  mkdirSync(directory, {recursive: true});
  return resolve(directory, filename);
}

test("historical draft diagnostics group by cause, locate fields and save one catalog value", async ({page}) => {
  test.setTimeout(120_000);
  const writeRequests: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/") && request.method() !== "GET") {
      writeRequests.push(`${request.method()} ${url.pathname}`);
    }
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}`);
  const currentDraft = page.locator(`[data-draft-id="${draftId}"]`);
  await expect(currentDraft).toBeVisible({timeout: 30_000});
  await expect(page.locator(".combat-authoring-revision")).toContainText(`修订 ${originalRevision}`);

  const diagnosis = page.getByLabel("当前草稿问题");
  const sourceGroup = page.getByTestId("diagnostic-group-mechanism-source");
  const numericGroup = page.getByTestId("diagnostic-group-numeric-targets");
  await expect(diagnosis).toContainText("待处理 10 项");
  await expect(sourceGroup).toContainText("7 条诊断");
  await expect(numericGroup).toContainText("3 条后端诊断关联到 6 个独立目录目标");
  await expect(diagnosis.getByText("查看字段", {exact: true})).toHaveCount(0);
  await expect(diagnosis.getByText("AI 修复此问题", {exact: true})).toHaveCount(0);
  await expect(sourceGroup.locator("button")).toHaveCount(9);
  await expect(numericGroup.locator(".combat-authoring-numeric-issue > header > button")).toHaveCount(3);
  await expect(numericGroup.getByRole("button", {name: "保存并重新检查", exact: true})).toHaveCount(1);
  await sourceGroup.screenshot({path: screenshotPath("revision22-mechanism-source-group.png")});
  await numericGroup.screenshot({path: screenshotPath("revision22-numeric-targets.png")});

  const skillRoutes = [
    ["basic_attack", "普通攻击"],
    ["passive", "被动"],
    ["e", "E"],
    ["q", "Q"],
    ["support", "Support"],
    ["r", "R"],
  ] as const;
  for (const [slot, label] of skillRoutes) {
    await sourceGroup.getByRole("button", {name: new RegExp(`^前往 ${label}`)}).click();
    const actionField = page.locator(`[data-diagnostic-path="skills.${slot}.actions"]`);
    expect(await actionField.evaluate((element) => element.classList.contains("combat-diagnostic-highlight"))).toBe(true);
    await expect(actionField).toBeVisible();
    await expect(actionField).toBeFocused();
    await expect(page.getByTestId("typed-mechanic-source-missing")).toBeVisible();
    await expect(page.locator("[data-product-step=skills]")).toHaveAttribute("aria-current", "step");
    await expect(page.locator(".combat-authoring-revision")).toContainText(`修订 ${originalRevision}`);
  }

  const stateRoutes = sourceGroup.getByRole("button", {name: /前往.*来源确认/});
  await expect(stateRoutes).toHaveCount(3);
  for (let index = 0; index < await stateRoutes.count(); index += 1) {
    await stateRoutes.nth(index).click();
    const stateEditor = page.locator(".combat-state-issue-editor");
    await expect(stateEditor).toBeVisible();
    expect(await stateEditor.evaluate((element) => element.contains(document.activeElement))).toBeTruthy();
    if (index > 0) await expect(stateEditor).toContainText("当前页面没有建立 Typed State 的手动入口");
    await expect(page.locator(".combat-authoring-revision")).toContainText(`修订 ${originalRevision}`);
  }

  const targetIds = [
    "constellation_c2_hit",
    "constellation_c6_end",
    "constellation_c6_hit",
    "damage_e_main_3",
    "damage_q_main_1_per_resource",
    "resource_sample_stack_cap",
  ];
  for (const targetId of targetIds) {
    await expect(page.getByTestId(`numeric-target-${targetId}`)).toBeVisible();
  }
  const numericIssueTargets = [
    ["numeric-values-e-damage", "constellation_c2_hit"],
    ["numeric-values-q-damage", "constellation_c6_end"],
    ["numeric-values-resource-sample-stack-cap", "resource_sample_stack_cap"],
  ] as const;
  for (const [issueId, firstTargetId] of numericIssueTargets) {
    await page.getByTestId(`numeric-diagnostic-${issueId}`).getByRole("button").click();
    await expect(page.getByTestId(`numeric-target-${firstTargetId}`).getByRole("spinbutton")).toBeFocused();
    await expect(page.locator(".combat-authoring-revision")).toContainText(`修订 ${originalRevision}`);
  }
  const existingNumeric = await page.request.get(`/api/combat-designer/authoring-drafts/${draftId}`);
  expect(existingNumeric.status()).toBe(200);
  const before = await existingNumeric.json();
  expect(before.revision).toBe(originalRevision);
  expect(before.draft.numeric.values).toHaveLength(1);
  expect(before.draft.numeric.values[0]).toMatchObject({authoring_id: "c5_q_per_stack_extra", value: "12.0"});
  expect(writeRequests).toEqual([]);

  await page.locator('[data-product-step="numbers"]').click();
  const proposalRootCauses = page.getByTestId("numeric-task-root-cause-groups");
  await expect(proposalRootCauses).toBeVisible();
  await expect(proposalRootCauses).toContainText("机制来源或参数绑定尚未确认 · 36 项");
  await expect(proposalRootCauses).toContainText("数值引用的设计来源已变化 · 1 项");
  await expect(proposalRootCauses).toContainText("资源容量数值尚未填写 · 1 项");
  await proposalRootCauses.getByText(/原始字段诊断与技术路径（36 项）/).click();
  await expect(proposalRootCauses).toContainText("NUMERIC_TARGET_UNKNOWN");

  await page.getByTestId("numeric-target-damage_e_main_3").getByRole("spinbutton").fill("91.2");
  for (const targetId of targetIds.filter((id) => id !== "damage_e_main_3")) {
    await expect(page.getByTestId(`numeric-target-${targetId}`).getByRole("spinbutton")).toHaveValue("");
  }
  await expect(page.getByRole("button", {name: "保存并重新检查", exact: true})).toBeEnabled();
  await page.getByRole("button", {name: "保存并重新检查", exact: true}).click();
  await expect(page.locator(".combat-authoring-revision")).toContainText(`修订 ${originalRevision + 1}`, {timeout: 30_000});
  await expect(page.locator(".combat-authoring-feedback")).toContainText("草稿已保存");

  const savedResponse = await page.request.get(`/api/combat-designer/authoring-drafts/${draftId}`);
  expect(savedResponse.status()).toBe(200);
  const saved = await savedResponse.json();
  expect(saved.revision).toBe(originalRevision + 1);
  const savedValue = saved.draft.numeric.values.find((entry: {target_id?: string}) => entry.target_id === "damage_e_main_3");
  expect(savedValue).toMatchObject({authoring_id: "damage_e_main_3", target_id: "damage_e_main_3", value: "91.2"});
  expect(saved.draft.numeric.values.find((entry: {authoring_id: string}) => entry.authoring_id === "c5_q_per_stack_extra")).toMatchObject({value: "12.0"});
  expect(saved.numeric_target_catalog.gaps.some((gap: {rule_code: string}) => gap.rule_code === "TYPED_MECHANIC_SOURCE_MISSING")).toBe(true);
  expect(writeRequests).toHaveLength(1);
  expect(writeRequests[0]).toContain("PUT /api/combat-designer/ai/generation-runs/");
  expect(writeRequests.some((request) => request.includes("propose-"))).toBe(false);

  await page.reload();
  await expect(page.locator(".combat-authoring-revision")).toContainText(`修订 ${originalRevision + 1}`, {timeout: 30_000});
  await page.locator('[data-product-step="numbers"]').click();
  await page.locator(".combat-numeric-group-selector button").filter({hasText: "E"}).first().click();
  await page.locator(".combat-numeric-parameter-selector button").filter({hasText: savedValue.label}).first().click();
  await expect(page.getByLabel(`数值 ${savedValue.label}`)).toHaveValue("91.2");
  await page.locator(".combat-numeric-focus").screenshot({path: screenshotPath("revision23-saved-numeric-target.png")});
});

test("My Works keeps same-character draft revisions separate and resumes the saved value", async ({page}) => {
  test.setTimeout(90_000);
  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}`);
  await expect(page.locator(`[data-draft-id="${draftId}"]`)).toBeVisible({timeout: 30_000});
  await expect(page.locator(".combat-authoring-revision")).toContainText("修订 23");

  await page.getByLabel("主要导航").getByRole("link", {name: "我的作品", exact: true}).click();
  await expect(page.getByTestId("my-works-page")).toBeVisible();
  const targetEntry = page.locator('[data-testid="my-work-entry"][data-kind="combat-authoring"]')
    .filter({has: page.locator(`a[href*="draft_id=${draftId}"]`)});
  const targetGroup = page.getByTestId("my-work-group").filter({has: targetEntry});
  await expect(targetGroup).toHaveCount(1);

  const sameCharacterDrafts = targetGroup.locator('[data-testid="my-work-entry"][data-kind="combat-authoring"]');
  await expect(sameCharacterDrafts).toHaveCount(3);
  const draftLinks = await sameCharacterDrafts.locator("a").evaluateAll((links) => links.map((link) => (link as HTMLAnchorElement).href));
  expect(new Set(draftLinks).size).toBe(3);
  expect(draftLinks.some((href) => href.includes(`draft_id=${draftId}`))).toBe(true);

  const displayedRevisions: string[] = [];
  for (let index = 0; index < await sameCharacterDrafts.count(); index += 1) {
    const card = sameCharacterDrafts.nth(index);
    await card.locator("details summary").click();
    const revision = /revision\s+(\d+)/i.exec(await card.innerText());
    expect(revision, "each saved draft keeps its own revision in technical details").not.toBeNull();
    displayedRevisions.push(revision![1]);
  }
  expect(new Set(displayedRevisions).size).toBe(3);
  const workKinds = await page.getByTestId("my-work-entry").evaluateAll((entries) => entries.map((entry) => (entry as HTMLElement).dataset.kind));
  expect(workKinds).not.toContain("reference");
  expect(workKinds).toContain("combat-authoring");
  await targetGroup.screenshot({path: screenshotPath("my-works-revisions-after-recovery.png")});

  await targetEntry.getByRole("link", {name: /继续编辑/}).click();
  await expect.poll(() => new URL(page.url()).searchParams.get("draft_id"), {timeout: 30_000}).toBe(draftId);
  await expect(page.locator(`[data-draft-id="${draftId}"]`)).toBeVisible({timeout: 30_000});
  await expect(page.locator(".combat-authoring-revision")).toContainText("修订 23");
  await page.locator('[data-product-step="numbers"]').click();
  await page.locator(".combat-numeric-group-selector button").filter({hasText: "E"}).first().click();
  await page.locator(".combat-numeric-parameter-selector button").filter({hasText: "合成技能-e"}).first().click();
  await expect(page.getByLabel(/数值 .*damage_e_main_3|数值 .*合成技能-e/)).toHaveValue("91.2");
});

test("primary navigation owns settings and low-frequency PDF export stays available in secondary actions", async ({page}) => {
  test.setTimeout(90_000);
  const writes: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/") && request.method() !== "GET") writes.push(`${request.method()} ${url.pathname}`);
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}`);
  await expect(page.locator(`[data-draft-id="${draftId}"]`)).toBeVisible({timeout: 30_000});
  const primaryNavigation = page.getByLabel("主要导航");
  await expect(primaryNavigation.getByRole("link", {name: "我的作品", exact: true})).toHaveCount(1);
  await expect(primaryNavigation.getByRole("link", {name: "模型设置", exact: true})).toHaveCount(1);

  const designerActions = page.locator(".combat-designer-header-actions");
  await expect(designerActions.getByRole("link", {name: "我的作品", exact: true})).toHaveCount(0);
  await expect(designerActions.getByRole("button", {name: "导出 PDF", exact: true})).toHaveCount(0);
  await expect(designerActions.getByRole("button", {name: "新建角色草稿", exact: true})).toHaveCount(1);
  const combatMore = designerActions.locator("details.header-secondary-actions");
  await combatMore.locator("summary").click();
  const exportButton = combatMore.getByRole("button", {name: "导出 PDF", exact: true});
  await expect(exportButton).toBeVisible();
  await exportButton.click();
  const pdfDialog = page.getByRole("dialog", {name: "导出 PDF"});
  await expect(pdfDialog).toBeVisible();
  await pdfDialog.getByRole("button", {name: "关闭", exact: true}).click();

  await primaryNavigation.getByRole("link", {name: "模型设置", exact: true}).click();
  await expect(page).toHaveURL(/\/studio\/settings$/);
  await expect(page.getByRole("heading", {name: "模型 / API 设置"})).toBeVisible();
  await page.getByLabel("主要导航").getByRole("link", {name: "角色设计", exact: true}).click();
  await expect(page.locator(".role-create-button")).toHaveCount(1);
  await expect(page.getByLabel("主要导航").getByRole("link", {name: "模型设置", exact: true})).toHaveCount(1);
  await expect(page.locator(".workbench-topbar-actions").getByRole("link", {name: "我的作品", exact: true})).toHaveCount(0);
  await expect(page.locator(".workbench-topbar-actions").getByRole("link", {name: "模型设置", exact: true})).toHaveCount(0);
  expect(writes).toEqual([]);
});
