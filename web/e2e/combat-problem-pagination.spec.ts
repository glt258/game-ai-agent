import {mkdirSync, writeFileSync} from "node:fs";
import {resolve} from "node:path";
import {expect, test} from "@playwright/test";

const api = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";
const evidenceDir = process.env.COMBAT_DESIGNER_EVIDENCE_DIR
  ?? "D:/workreport/game-ai-agent--9d9b69fa/COMBAT_DESIGNER_PAGINATED_UX_CORRECTION/evidence";

test("r26 problem handling paginates root causes and restores nested route context", async ({page, request}) => {
  test.setTimeout(120_000);
  mkdirSync(evidenceDir, {recursive: true});
  const draftUrl = `${api}/api/combat-designer/authoring-drafts/${draftId}`;
  const before = await (await request.get(draftUrl)).json();
  expect(before.revision).toBeGreaterThanOrEqual(26);
  const providerCallsBefore = await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json();

  await page.setViewportSize({width: 1280, height: 900});
  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=repair&from=studio`);
  await expect(page.getByTestId("combat-character-context")).toContainText(`revision ${before.revision}`, {timeout: 30_000});
  const problemView = page.getByTestId("combat-problem-view");
  await expect(problemView).toBeVisible({timeout: 30_000});
  const allCategories = problemView.getByTestId("combat-problem-category");
  const draftCategories = problemView.locator('[data-testid="combat-problem-category"][data-group-id^="draft:"]');
  const currentGroup = problemView.getByTestId("combat-current-draft-problem-group");
  const categoriesPanel = problemView.getByTestId("combat-problem-categories");
  const detail = problemView.getByTestId("combat-problem-detail");
  const detailContent = detail.getByTestId("combat-problem-detail-content");
  const pager = detail.getByTestId("combat-problem-pager");
  const expectPagerInRightViewport = async (width: number, height: number) => {
    const [categoryBox, detailBox, contentBox, pagerBox] = await Promise.all([
      categoriesPanel.boundingBox(),
      detail.boundingBox(),
      detailContent.boundingBox(),
      pager.boundingBox(),
    ]);
    expect(categoryBox).not.toBeNull();
    expect(detailBox).not.toBeNull();
    expect(contentBox).not.toBeNull();
    expect(pagerBox).not.toBeNull();
    expect(pagerBox!.x).toBeGreaterThanOrEqual(detailBox!.x);
    expect(pagerBox!.x + pagerBox!.width).toBeLessThanOrEqual(detailBox!.x + detailBox!.width + 1);
    expect(pagerBox!.y + pagerBox!.height).toBeLessThanOrEqual(height + 1);
    expect(contentBox!.y + contentBox!.height).toBeLessThanOrEqual(pagerBox!.y + 1);
    expect(await pager.evaluate((element) => element.parentElement?.dataset.testid)).toBe("combat-problem-detail");
    expect(await pager.evaluate((element) => getComputedStyle(element).position)).toBe("sticky");
    await expect(pager.getByRole("button", {name: "上一组"})).toBeVisible();
    await expect(pager.getByRole("button", {name: "下一组"})).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    return {
      footer: {x: pagerBox!.x, y: pagerBox!.y, width: pagerBox!.width, height: pagerBox!.height},
      detail: {x: detailBox!.x, y: detailBox!.y, width: detailBox!.width, height: detailBox!.height},
      detailContent: {x: contentBox!.x, y: contentBox!.y, width: contentBox!.width, height: contentBox!.height},
      position: "sticky",
      viewport: {width, height},
    };
  };
  const issueCount = before.validation.issues.length as number;
  await expect.poll(() => draftCategories.count(), {timeout: 30_000}).toBeGreaterThan(1);
  const draftGroupCount = await draftCategories.count();
  const totalCategoryCount = await allCategories.count();
  const categoryText = (await allCategories.allTextContents()).join(" ");
  expect(issueCount).toBeGreaterThan(1);
  expect(draftGroupCount).toBeGreaterThan(1);
  expect(draftGroupCount).toBeLessThanOrEqual(issueCount);
  if (before.revision === 26) expect(totalCategoryCount).toBe(12);
  else expect(totalCategoryCount).toBeGreaterThanOrEqual(draftGroupCount);
  expect(categoryText).not.toContain("resource_sample_stack_cap");
  expect(categoryText).not.toContain("state_recovered_state_2_duration_seconds");
  await expect(currentGroup).toHaveCount(1);
  await expect(currentGroup.locator("details[open]")).toHaveCount(0);
  await expect(currentGroup.locator("details > summary")).toContainText("原始校验诊断");
  const pagerLayout1280 = await expectPagerInRightViewport(1280, 900);
  await expect(pager.getByRole("button", {name: "让 AI 设计缺失数值", exact: true})).toBeVisible();

  const shortCategory = draftCategories.filter({hasText: /采样容量上限/});
  await expect(shortCategory).toHaveCount(1);
  await shortCategory.click();
  await expect(currentGroup).toContainText("采样容量上限");
  await expectPagerInRightViewport(1280, 900);
  await page.screenshot({path: resolve(evidenceDir, "layout-short-group-1280.png"), fullPage: false});
  const shortSummary = currentGroup.locator("details > summary");
  await shortSummary.scrollIntoViewIfNeeded();
  const shortSummaryBox = await shortSummary.boundingBox();
  expect(shortSummaryBox).not.toBeNull();
  await page.mouse.click(
    shortSummaryBox!.x + shortSummaryBox!.width / 2,
    shortSummaryBox!.y + shortSummaryBox!.height / 2,
  );
  await expect(currentGroup.locator("details[open]")).toHaveCount(1);
  await detailContent.evaluate((element) => { element.scrollTop = element.scrollHeight; });
  await expectPagerInRightViewport(1280, 900);
  const shortRawItem = currentGroup.locator(".combat-problem-item").last();
  const [shortRawBox, shortContentBox, shortPagerBox] = await Promise.all([
    shortRawItem.boundingBox(),
    detailContent.boundingBox(),
    pager.boundingBox(),
  ]);
  expect(shortRawBox).not.toBeNull();
  expect(shortContentBox).not.toBeNull();
  expect(shortPagerBox).not.toBeNull();
  expect(shortRawBox!.y + shortRawBox!.height).toBeLessThanOrEqual(shortContentBox!.y + shortContentBox!.height + 0.5);
  expect(shortContentBox!.y + shortContentBox!.height).toBeLessThanOrEqual(shortPagerBox!.y + 0.5);
  await page.screenshot({path: resolve(evidenceDir, "layout-short-group-details-open-1280.png"), fullPage: false});
  await currentGroup.locator("details > summary").click();
  await expect(currentGroup.locator("details[open]")).toHaveCount(0);

  await page.getByRole("tab", {name: "设计要求"}).click();
  const brief = page.getByLabel("角色战斗设计要求");
  await expect(brief).toBeEnabled();
  const unsavedBrief = "隔离分页验收：切换嵌套问题页后保留这条本机暂存要求。";
  await brief.fill(unsavedBrief);
  await expect(page.locator(".combat-save-state")).toContainText("本机暂存 · 未写入 Draft");
  await page.getByRole("tab", {name: "问题处理"}).click();
  await page.getByRole("tab", {name: "设计要求"}).click();
  await expect(brief).toHaveValue(unsavedBrief);
  await page.getByRole("tab", {name: "问题处理"}).click();

  const groupIds = await draftCategories.evaluateAll((buttons) => buttons.map((button) => button.getAttribute("data-group-id")));
  for (const [index, groupId] of groupIds.entries()) {
    if (!groupId) throw new Error(`Draft issue category ${index + 1} did not have a persisted route identity.`);
    await draftCategories.nth(index).click();
    await expect(currentGroup).toHaveCount(1);
    await expect(currentGroup).toHaveAttribute("data-group-id", groupId.replace(/^draft:/, ""));
    expect(new URL(page.url()).searchParams.get("focus")).toBe(groupId);
    await expect(currentGroup.locator("details > summary")).toBeVisible();
  }

  const firstCategory = draftCategories.first();
  await firstCategory.click();
  const firstGroupId = await firstCategory.getAttribute("data-group-id");
  const firstRenderedGroupId = await currentGroup.getAttribute("data-group-id");
  expect(firstGroupId).toBe(`draft:${firstRenderedGroupId}`);
  await page.getByTestId("combat-problem-pager").getByRole("button", {name: "下一组"}).click();
  const nextGroupId = new URL(page.url()).searchParams.get("focus");
  expect(nextGroupId).not.toBe(firstGroupId);
  await page.goBack();
  await expect(currentGroup).toHaveAttribute("data-group-id", firstRenderedGroupId ?? "");
  expect(new URL(page.url()).searchParams.get("focus")).toBe(firstGroupId);
  await page.goForward();
  expect(new URL(page.url()).searchParams.get("focus")).toBe(nextGroupId);
  await page.reload();
  await expect(page.getByTestId("combat-character-context")).toContainText(`revision ${before.revision}`, {timeout: 30_000});
  await expect(problemView).toBeVisible({timeout: 30_000});
  await expect(currentGroup).toHaveCount(1, {timeout: 30_000});
  await expect(currentGroup).toHaveAttribute("data-group-id", (nextGroupId ?? "").replace(/^draft:/, ""), {timeout: 30_000});

  await page.setViewportSize({width: 1280, height: 900});
  await page.screenshot({path: resolve(evidenceDir, "problem-handling-selected-group-1280.png"), fullPage: true});
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1280);

  let numericCategory: ReturnType<typeof draftCategories.nth> | null = null;
  const categoryCount = await draftCategories.count();
  for (let index = 0; index < categoryCount; index += 1) {
    const category = draftCategories.nth(index);
    await category.click();
    if (await page.getByTestId("combat-problem-pager").getByRole("button", {name: "让 AI 设计缺失数值", exact: true}).count()) {
      numericCategory = category;
      break;
    }
  }
  expect(numericCategory, "the selected numeric-gap group must keep its V6 entry").not.toBeNull();
  const numericGroupId = await numericCategory!.getAttribute("data-group-id");
  await page.setViewportSize({width: 1440, height: 1000});
  const pagerLayout1440 = await expectPagerInRightViewport(1440, 1000);
  await expect(pager.getByRole("button", {name: "让 AI 设计缺失数值", exact: true})).toBeVisible();
  await page.screenshot({path: resolve(evidenceDir, "problem-handling-numeric-group-1440.png"), fullPage: true});

  await page.getByTestId("combat-problem-pager").getByRole("button", {name: "让 AI 设计缺失数值", exact: true}).click();
  expect(new URL(page.url()).searchParams.get("view")).toBe("generation");
  expect(new URL(page.url()).searchParams.get("character_id")).toBe(characterId);
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(draftId);
  await expect(page.getByTestId("combat-generation-start")).toBeVisible();
  await page.goBack();
  await expect(problemView).toBeVisible();
  expect(new URL(page.url()).searchParams.get("focus")).toBe(numericGroupId);
  await expect(currentGroup).toHaveAttribute("data-group-id", (numericGroupId ?? "").replace(/^draft:/, ""), {timeout: 30_000});

  const selectedAction = page.getByTestId("combat-problem-pager").getByRole("button", {name: "打开当前问题"});
  await expect(selectedAction).toBeEnabled({timeout: 30_000});
  const scrollMetrics = await page.evaluate(() => ({
    max: Math.max(0, document.documentElement.scrollHeight - window.innerHeight),
  }));
  await page.evaluate((max) => window.scrollTo(0, Math.min(max, 180)), scrollMetrics.max);
  await selectedAction.scrollIntoViewIfNeeded();
  const returnScrollY = await page.evaluate(() => window.scrollY);
  const stateBeforeReview = await page.evaluate(() => window.history.state?.combatDesignerScrollY);
  await selectedAction.click();
  expect(new URL(page.url()).searchParams.get("view")).toBe("review");
  const stateOnReview = await page.evaluate(() => window.history.state?.combatDesignerScrollY);
  expect(new URL(page.url()).searchParams.get("character_id")).toBe(characterId);
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(draftId);
  await page.goBack();
  await expect(problemView).toBeVisible();
  expect(new URL(page.url()).searchParams.get("focus")).toBe(numericGroupId);
  await expect(currentGroup).toHaveAttribute("data-group-id", (numericGroupId ?? "").replace(/^draft:/, ""));
  const restoredScrollY = await page.evaluate(() => window.scrollY);
  const stateAfterBack = await page.evaluate(() => window.history.state?.combatDesignerScrollY);
  const scrollAfterBackMetrics = await page.evaluate(() => ({
    max: Math.max(0, document.documentElement.scrollHeight - window.innerHeight),
    restoration: window.history.scrollRestoration,
  }));
  await page.screenshot({path: resolve(evidenceDir, "problem-handling-after-return-scroll-1440.png"), fullPage: true});
  expect(Math.abs(restoredScrollY - returnScrollY)).toBeLessThanOrEqual(3);

  await page.goForward();
  await expect(page.getByTestId("combat-module-review-status")).toBeVisible();
  const reviewIssueButton = page.getByRole("button", {name: /查看.*相关问题|查看问题与修复入口/});
  await reviewIssueButton.click();
  await expect(problemView).toBeVisible();
  expect(new URL(page.url()).searchParams.get("view")).toBe("repair");
  expect(new URL(page.url()).searchParams.get("character_id")).toBe(characterId);
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(draftId);
  await expect(currentGroup).toHaveCount(1);

  const after = await (await request.get(draftUrl)).json();
  expect(after.revision).toBe(before.revision);
  expect(after.draft).toEqual(before.draft);
  const providerCallsAfter = await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json();
  expect(providerCallsAfter.calls).toBe(providerCallsBefore.calls);
  const sqlite = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {
    params: {character_id: characterId, run_id: before.draft.run_id},
  })).json();
  expect(sqlite.integrity_check).toBe("ok");
  writeFileSync(resolve(evidenceDir, "pagination-runtime-evidence.json"), JSON.stringify({
    draft_id: draftId,
    revision_before: before.revision,
    revision_after: after.revision,
    validation_issue_count: issueCount,
    visible_draft_root_cause_groups: draftGroupCount,
    total_problem_navigation_groups: totalCategoryCount,
    provider_calls_before: providerCallsBefore.calls,
    provider_calls_after: providerCallsAfter.calls,
    sqlite_integrity_check: sqlite.integrity_check,
    selected_numeric_group: numericGroupId,
    pager_layout: {"1280x900": pagerLayout1280, "1440x1000": pagerLayout1440},
    scroll_restore: {
      saved_scroll_y: returnScrollY,
      restored_scroll_y: restoredScrollY,
      max_scroll_before_review: scrollMetrics.max,
      max_scroll_after_return: scrollAfterBackMetrics.max,
      history_state_before_review: stateBeforeReview,
      history_state_on_review: stateOnReview,
      history_state_after_return: stateAfterBack,
      history_scroll_restoration: scrollAfterBackMetrics.restoration,
    },
  }, null, 2), "utf8");
});
