import {mkdirSync, writeFileSync} from "node:fs";
import {resolve} from "node:path";
import {expect, test, type Locator} from "@playwright/test";

const api = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";
const evidenceDir = process.env.COMBAT_DESIGNER_EVIDENCE_DIR
  ?? "D:/workreport/game-ai-agent--9d9b69fa/combat-designer-actual-authoring";

test("C5 and non-C5 decision diagnostics use source metadata and real skill navigation", async ({page, request}) => {
  test.setTimeout(90_000);
  mkdirSync(evidenceDir, {recursive: true});
  const draftUrl = `${api}/api/combat-designer/authoring-drafts/${draftId}`;
  const before = await (await request.get(draftUrl)).json();
  expect(before.revision).toBe(26);

  const changedDraft = structuredClone(before.draft);
  changedDraft.numeric.constellations[1].effect += " 隔离验收：C2 来源文本变化。";
  changedDraft.numeric.constellations[4].effect += " 隔离验收：C5 来源文本变化。";
  const template = structuredClone(changedDraft.numeric.values[0]);
  changedDraft.numeric.values.push({
    ...template,
    authoring_id: "c2_extra_throw_mult",
    target_id: "constellation_c2_hit",
    target_fingerprint: "f".repeat(64),
    label: "二命 E 额外倍率",
    value: "7.0",
    unit: "%ATK",
  });
  const c6Target = before.numeric_target_catalog.targets.find(
    (target: {key: string; unit: string}) => target.key === "constellation_c6_hit",
  );
  expect(c6Target).toBeTruthy();
  changedDraft.numeric.values.push({
    ...template,
    authoring_id: "c6_loading_test_hit",
    target_id: "constellation_c6_hit",
    target_fingerprint: "f".repeat(64),
    label: "六命命中倍率",
    value: "8.0",
    unit: c6Target.unit,
  });
  const saved = await request.put(draftUrl, {
    data: {expected_revision: before.revision, draft: changedDraft},
  });
  expect(saved.status(), await saved.text()).toBe(200);
  const current = await saved.json();
  expect(current.revision).toBe(27);
  writeFileSync(resolve(evidenceDir, "after-decision-validation-issues.json"), JSON.stringify(current.validation.issues, null, 2), "utf8");
  const c5Issue = current.validation.issues.find(
    (item: {authoring_id?: string}) => item.authoring_id === "c5_q_per_stack_extra",
  );
  expect(c5Issue).toMatchObject({
    decision_status: "SOURCE_MISMATCH",
    decision_constellation_id: "C5",
    decision_skill_slot: "q",
  });
  const c2Issue = current.validation.issues.find(
    (item: {authoring_id?: string}) => item.authoring_id === "c2_extra_throw_mult",
  );
  expect(c2Issue).toMatchObject({
    decision_id: "5A",
    decision_status: "SOURCE_MISMATCH",
    decision_constellation_id: "C2",
    decision_skill_slot: "e",
  });
  const c6Issue = current.validation.issues.find(
    (item: {authoring_id?: string}) => item.authoring_id === "c6_loading_test_hit",
  );
  expect(c6Issue).toMatchObject({
    target_id: "constellation_c6_hit",
    source_path: "numeric.constellations.C6.effect",
  });

  const providerCallsBefore = await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json();
  await page.setViewportSize({width: 1280, height: 900});
  const c2FocusPath = c2Issue.source_path ?? c2Issue.field_path;
  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=repair&skill=sk-e&focus=${encodeURIComponent(c2FocusPath)}&from=studio`);
  await expect(page.getByTestId("combat-character-context")).toContainText("revision 27", {timeout: 30_000});
  const problemView = page.getByTestId("combat-problem-view");
  await expect(problemView).toBeVisible({timeout: 30_000});

  const categories = problemView.getByTestId("combat-problem-category");
  const groups = problemView.getByTestId("combat-current-draft-problem-group");
  const detailContent = problemView.getByTestId("combat-problem-detail-content");
  const pager = problemView.getByTestId("combat-problem-pager");
  const detailsGeometryEvidence: Array<Record<string, unknown>> = [];
  const expectContentBeforePager = async () => {
    await expect.poll(async () => {
      const [contentBox, pagerBox] = await Promise.all([
        detailContent.boundingBox(),
        pager.boundingBox(),
      ]);
      return Boolean(contentBox && pagerBox
        && contentBox.y + contentBox.height <= pagerBox.y + 0.5);
    }).toBe(true);
  };
  const openDetailsWithRealMouse = async (group: Locator, screenshotName: string) => {
    await expectContentBeforePager();
    const summary = group.locator("details > summary");
    await summary.scrollIntoViewIfNeeded();
    const summaryBox = await summary.boundingBox();
    expect(summaryBox).not.toBeNull();
    const clickPoint = {
      x: summaryBox!.x + summaryBox!.width / 2,
      y: summaryBox!.y + summaryBox!.height / 2,
    };
    const hit = await page.evaluate(({x, y}) => {
      const element = document.elementFromPoint(x, y);
      return {
        summary: Boolean(element?.closest("summary")),
        pager: Boolean(element?.closest('[data-testid="combat-problem-pager"]')),
      };
    }, clickPoint);
    expect(hit.summary).toBe(true);
    expect(hit.pager).toBe(false);
    await page.mouse.click(clickPoint.x, clickPoint.y);
    await expect(group.locator("details[open]")).toHaveCount(1);
    await detailContent.evaluate((element) => { element.scrollTop = element.scrollHeight; });
    const lastDiagnostic = group.locator("[data-issue-path]").last();
    await expect(lastDiagnostic).toBeVisible();
    expect((await lastDiagnostic.innerText()).trim()).not.toBe("");
    const captureGeometry = async (viewport: {width: number; height: number}) => {
      const [lastBox, contentBox, pagerBox] = await Promise.all([
        lastDiagnostic.boundingBox(),
        detailContent.boundingBox(),
        pager.boundingBox(),
      ]);
      expect(lastBox).not.toBeNull();
      expect(contentBox).not.toBeNull();
      expect(pagerBox).not.toBeNull();
      expect(lastBox!.height).toBeLessThanOrEqual(contentBox!.height);
      expect(lastBox!.y + lastBox!.height).toBeLessThanOrEqual(contentBox!.y + contentBox!.height + 0.5);
      expect(contentBox!.y + contentBox!.height).toBeLessThanOrEqual(pagerBox!.y + 0.5);
      return {
        group_id: await group.getAttribute("data-group-id"),
        issue_path: await lastDiagnostic.getAttribute("data-issue-path"),
        viewport,
        content_bottom: contentBox!.y + contentBox!.height,
        pager_top: pagerBox!.y,
        overlap_px: Math.max(0, contentBox!.y + contentBox!.height - pagerBox!.y),
        last_diagnostic_top: lastBox!.y,
        last_diagnostic_bottom: lastBox!.y + lastBox!.height,
        summary_hit: hit.summary,
        pager_hit: hit.pager,
        details_open: true,
      };
    };
    detailsGeometryEvidence.push(await captureGeometry({width: 1280, height: 900}));
    await page.screenshot({path: resolve(evidenceDir, screenshotName), fullPage: false});
    await page.setViewportSize({width: 1440, height: 1000});
    await expectContentBeforePager();
    await expect(lastDiagnostic).toBeVisible();
    detailsGeometryEvidence.push(await captureGeometry({width: 1440, height: 1000}));
    await page.screenshot({path: resolve(evidenceDir, screenshotName.replace("1280", "1440")), fullPage: false});
    await page.setViewportSize({width: 1280, height: 900});
    await expectContentBeforePager();
    await expect(lastDiagnostic).toBeVisible();
    await detailContent.evaluate((element) => { element.scrollTop = 0; });
    await summary.click();
    await expect(group.locator("details[open]")).toHaveCount(0);
    await expectContentBeforePager();
  };
  expect(await categories.count()).toBeGreaterThan(1);
  await expect(groups).toHaveCount(1);
  await expect(groups.first().locator("details[open]")).toHaveCount(0);
  const c5Category = categories.filter({hasText: /C5 · 五命Q每层采样额外提升/});
  const c2Category = categories.filter({hasText: /C2 · 二命 E 额外倍率/});
  await expect(c5Category).toHaveCount(1, {timeout: 30_000});
  await expect(c2Category).toHaveCount(1, {timeout: 30_000});
  await expect(groups).toContainText("C2 · 二命 E 额外倍率");
  await expect(problemView.locator('[aria-current="page"]')).toContainText("C2");
  await c5Category.click();
  const c5Group = groups.filter({has: page.getByRole("heading", {name: /C5 · 五命Q每层采样额外提升/})});
  await expect(c5Group).toHaveCount(1, {timeout: 30_000});
  await expect(c5Group).toContainText("来源指纹与当前机制文本不一致");
  await expect(c5Group.locator("details[open]")).toHaveCount(0);
  await expect(c5Group.getByRole("button", {name: "查看 C5 机制来源"})).toBeVisible();
  await expect(page.getByTestId("combat-problem-pager").getByRole("button", {name: "打开当前问题"})).toBeVisible();
  await openDetailsWithRealMouse(c5Group, "layout-c5-details-open-1280.png");
  await c2Category.click();
  const c2Group = groups.filter({has: page.getByRole("heading", {name: /C2 · 二命 E 额外倍率/})});
  await expect(c2Group).toHaveCount(1, {timeout: 30_000});
  await expect(c2Group).toContainText("来源指纹与当前机制文本不一致");
  await expect(c2Group.locator("details[open]")).toHaveCount(0);
  await expect(c2Group.getByRole("button", {name: "查看 C2 机制来源"})).toBeVisible();
  await expect(page.getByTestId("combat-problem-pager").getByRole("button", {name: "打开当前问题"})).toBeVisible();
  await openDetailsWithRealMouse(c2Group, "layout-c2-details-open-1280.png");
  await c2Group.getByRole("button", {name: "查看 C2 机制来源"}).click();
  expect(new URL(page.url()).searchParams.get("view")).toBe("review");
  expect(new URL(page.url()).searchParams.get("focus")).toBe(c2FocusPath);
  await page.goBack();
  await expect(page.getByTestId("combat-current-draft-problem-group")).toContainText("C2 · 二命 E 额外倍率");
  const visibleDiagnosticText = await problemView.innerText();
  expect(visibleDiagnosticText).not.toContain("SOURCE_MISMATCH");
  expect(visibleDiagnosticText).not.toContain("NUMERIC_TARGET_UNKNOWN");
  expect(visibleDiagnosticText).not.toContain("test_c2_decision");
  expect(visibleDiagnosticText).not.toContain("resource_sample_stack_cap");
  expect(visibleDiagnosticText).not.toContain("state_recovered_state_2_duration_seconds");
  expect(visibleDiagnosticText).not.toContain("c5_q_per_stack_extra");
  expect(visibleDiagnosticText).not.toContain("c2_extra_throw_mult");
  expect(visibleDiagnosticText).not.toContain("basic_attack");
  expect(visibleDiagnosticText).not.toContain("resource_gain");
  expect(visibleDiagnosticText).not.toContain("Typed Skill IR");
  writeFileSync(resolve(evidenceDir, "after-decision-diagnostics-1280.txt"), visibleDiagnosticText, "utf8");
  await page.screenshot({path: resolve(evidenceDir, "after-decision-diagnostics-1280.png"), fullPage: true});
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1280);

  await page.setViewportSize({width: 1440, height: 1000});
  await page.screenshot({path: resolve(evidenceDir, "after-decision-diagnostics-1440.png"), fullPage: true});
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1440);

  const c2GroupId = await c2Category.getAttribute("data-group-id");
  expect(c2GroupId).toBeTruthy();
  await page.getByTestId("combat-problem-pager").getByRole("button", {name: "打开当前问题"}).click();
  expect(new URL(page.url()).searchParams.get("view")).toBe("review");
  expect(new URL(page.url()).searchParams.get("skill")).toBe("sk-e");
  expect(new URL(page.url()).searchParams.get("focus")).toContain("numeric");
  await page.goBack();
  await expect(page.getByTestId("combat-problem-view")).toBeVisible();
  expect(new URL(page.url()).searchParams.get("view")).toBe("repair");
  expect(new URL(page.url()).searchParams.get("focus")).toBe(c2GroupId);
  await expect(page.getByTestId("combat-current-draft-problem-group")).toContainText("C2 · 二命 E 额外倍率");

  await page.reload();
  await expect(page.getByTestId("combat-problem-view")).toBeVisible();
  await expect(page.getByTestId("combat-problem-category").filter({hasText: /C2 · 二命 E 额外倍率/})).toHaveCount(1, {timeout: 30_000});
  await expect(page.getByTestId("combat-current-draft-problem-group")).toContainText("C2 · 二命 E 额外倍率", {timeout: 30_000});
  await page.getByTestId("combat-problem-category").filter({hasText: /C5 · 五命Q每层采样额外提升/}).click();
  await page.getByTestId("combat-problem-pager").getByRole("button", {name: "打开当前问题"}).click();
  expect(new URL(page.url()).searchParams.get("skill")).toBe("sk-q");
  expect(new URL(page.url()).searchParams.get("focus")).toContain("numeric");

  await page.goBack();
  await expect(problemView).toBeVisible();
  await page.setViewportSize({width: 1280, height: 900});
  const c6FocusPath = c6Issue.source_path ?? c6Issue.field_path;
  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}&view=repair&skill=sk-q&focus=${encodeURIComponent(c6FocusPath)}&from=studio`);
  await expect(page.getByTestId("combat-character-context")).toContainText("revision 27", {timeout: 30_000});
  await expect(page.getByTestId("combat-current-draft-problem-group")).toContainText("C6");
  expect(new URL(page.url()).searchParams.get("focus")).toBe(c6FocusPath);
  const c6Category = page.getByTestId("combat-problem-category").filter({hasText: /C6/});
  await expect(c6Category).toHaveCount(1, {timeout: 30_000});
  await expect(page.locator('[aria-current="page"]')).toContainText("C6");
  const c6Group = page.getByTestId("combat-current-draft-problem-group").filter({hasText: /C6/});
  await expect(c6Group).toHaveCount(1, {timeout: 30_000});
  await expect(c6Group.locator("details[open]")).toHaveCount(0);
  const c6Action = c6Group.getByTestId("combat-problem-primary-action");
  await expect(c6Action).toBeVisible();
  await expectContentBeforePager();
  await openDetailsWithRealMouse(c6Group, "layout-c6-details-open-1280.png");
  await c6Action.click();
  expect(new URL(page.url()).searchParams.get("view")).toBe("review");
  expect(new URL(page.url()).searchParams.get("focus")).toBe(c6FocusPath);
  await page.goBack();
  expect(new URL(page.url()).searchParams.get("focus")).toBe(c6FocusPath);
  await expect(page.getByTestId("combat-current-draft-problem-group")).toContainText("C6");
  await page.goForward();
  await expect(page.getByTestId("combat-module-review-status")).toBeVisible();
  await page.getByRole("button", {name: /查看.*相关问题/}).click();
  await expect(page.getByTestId("combat-problem-view")).toBeVisible();
  expect(new URL(page.url()).searchParams.get("view")).toBe("repair");
  expect(new URL(page.url()).searchParams.get("focus")).toBe(c6Issue.field_path);
  await expect(page.getByTestId("combat-current-draft-problem-group")).toContainText("C6");

  const after = await (await request.get(draftUrl)).json();
  expect(after.revision).toBe(27);
  expect(after.draft).toEqual(current.draft);
  const providerCallsAfter = await (await request.get(`${api}/__test__/mechanic-recovery/provider-calls`)).json();
  expect(providerCallsAfter.calls).toBe(providerCallsBefore.calls);
  const sqlite = await (await request.get(`${api}/__test__/combat-review/sqlite-evidence`, {
    params: {character_id: characterId, run_id: before.draft.run_id},
  })).json();
  expect(sqlite.integrity_check).toBe("ok");
  writeFileSync(resolve(evidenceDir, "layout-details-measurements.json"), JSON.stringify(detailsGeometryEvidence, null, 2), "utf8");
});
