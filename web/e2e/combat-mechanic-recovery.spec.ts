import {mkdirSync} from "node:fs";
import {dirname, resolve} from "node:path";
import {expect, test} from "@playwright/test";

const FAKE_API = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";

test.describe.configure({mode: "serial"});

function fakeApi(path: string): string {
  return `${FAKE_API}${path}`;
}

function evidenceScreenshot(filename: string): string {
  const output = resolve(process.env.COMBAT_DESIGNER_EVIDENCE_DIR ?? "test-results", filename);
  mkdirSync(dirname(output), {recursive: true});
  return output;
}

test("one paid-confirmed batch can be reviewed, partially saved, and followed by manual recovery", async ({page, request}) => {
  await page.route("**/api/**", async (route) => {
    const incoming = new URL(route.request().url());
    let response;
    for (let attempt = 0; ; attempt += 1) {
      try {
        response = await route.fetch({url: fakeApi(incoming.pathname + incoming.search)});
        break;
      } catch (error) {
        if (route.request().method() !== "GET" || attempt >= 1) throw error;
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
    }
    await route.fulfill({response});
  });

  const fixtureResponse = await request.get(fakeApi("/__test__/mechanic-recovery/fixture"));
  expect(fixtureResponse.ok()).toBeTruthy();
  const fixture = await fixtureResponse.json() as {character_id: string; draft_id: string};
  const draftPath = `/api/combat-designer/authoring-drafts/${fixture.draft_id}`;
  const beforeResponse = await request.get(fakeApi(draftPath));
  expect(beforeResponse.ok()).toBeTruthy();
  const before = await beforeResponse.json();
  expect(before.typed_mechanic_sync.skills.e).toBe("CURRENT");
  expect(before.typed_mechanic_sync.skills.q).toBe("CURRENT");
  expect(before.draft.typed_states).toHaveLength(2);
  expect(before.mechanic_recovery_sources).toHaveLength(5);
  const providerCallsBefore = await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls"));
  const callCountBefore = (await providerCallsBefore.json()).calls as number;

  await page.goto(`/skills?character_id=${encodeURIComponent(fixture.character_id)}&draft_id=${encodeURIComponent(fixture.draft_id)}`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(fixture.character_id);
  await expect(page.locator(`[data-draft-id="${fixture.draft_id}"]`)).toBeVisible({timeout: 30000});
  const authoring = page.locator(".combat-authoring-container");
  if (await authoring.count()) {
    const open = await authoring.evaluate((element) => (element as HTMLDetailsElement).open);
    if (!open) await authoring.locator(":scope > summary").click();
  }
  const skillsStatusStep = page.locator('[data-product-step="skills"]');
  await expect(skillsStatusStep).toHaveAttribute("data-step-status", "FILLED_WITH_ISSUES");
  await expect(skillsStatusStep).toContainText("已填写 · 有问题");
  const guidedRecoveryAction = page.locator(".combat-current-task");
  await expect(guidedRecoveryAction).toHaveAttribute("data-next-action", "COMPLETE_AUTHORING_MECHANICS");
  const guidedRecoveryButton = guidedRecoveryAction.getByRole("button", {name: "AI 批量补全结构化机制"});
  const recoveryButton = page.getByTestId("mechanic-recovery-entry").getByRole("button", {name: "AI 批量补全结构化机制"});
  await expect(page.getByText(/预计处理 5 个待补全来源.*最多 1 次模型调用/)).toBeVisible();

  let cancelledMessage = "";
  page.once("dialog", async (dialog) => {
    cancelledMessage = dialog.message();
    await dialog.dismiss();
  });
  await guidedRecoveryButton.click();
  expect(cancelledMessage).toContain("最多调用模型 1 次");
  await expect(page.getByText("已取消机制识别；没有调用模型，草稿未改变。")).toBeVisible();
  const providerCallsAfterCancel = await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls"));
  expect((await providerCallsAfterCancel.json()).calls).toBe(callCountBefore);
  const afterCancelResponse = await request.get(fakeApi(draftPath));
  expect((await afterCancelResponse.json()).revision).toBe(before.revision);

  const recoveryRequest = page.waitForRequest((incoming) =>
    incoming.method() === "POST" && incoming.url().endsWith("/propose-mechanic-recovery"),
  );
  const recoveryResponse = page.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith("/propose-mechanic-recovery"),
  );
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("可能产生费用");
    expect(dialog.message()).toContain("5 个技能或状态来源");
    await dialog.accept();
  });
  await recoveryButton.click();
  const requestSent = await recoveryRequest;
  expect(requestSent.postDataJSON()).toMatchObject({
    authorized_provider_call: true,
    expected_revision: before.revision,
    expected_source_count: 5,
  });
  const generationResponse = await recoveryResponse;
  expect(generationResponse.status()).toBe(200);
  const recoveryProposal = await generationResponse.json();
  expect(recoveryProposal.historical_stage_b_source.status).toBe("AVAILABLE");
  expect(recoveryProposal.historical_stage_b_source.skills.basic_attack.description)
    .toBe("普通攻击命中后获取采样资源。");
  expect(recoveryProposal.historical_stage_b_source.unaccepted_reference_only).toBe(true);
  expect(recoveryProposal.current_numeric_target_catalog.targets.some(
    (target: {kind: string; target_id: string}) => target.kind === "resource_cap" && target.target_id === "resource_sample_stack_cap",
  )).toBeTruthy();
  expect(recoveryProposal.current_numeric_target_catalog.gaps.length).toBeGreaterThan(0);
  const providerCallsAfterGeneration = await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls"));
  expect((await providerCallsAfterGeneration.json()).calls).toBe(callCountBefore + 1);

  const review = page.getByTestId("mechanic-recovery-review");
  await expect(review).toBeVisible();
  await expect(review.getByTestId("mechanic-recovery-skills-basic_attack")).toContainText("待审核");
  await expect(review.getByTestId("mechanic-recovery-skills-basic_attack")).toContainText("动作时长");
  await expect(review.getByTestId("mechanic-recovery-states-2")).toContainText("尚未做 Runtime 验证");
  await expect(review.getByTestId("mechanic-recovery-states-2")).toContainText("合成历史状态来源三待确认 · timed");
  await expect(review.getByTestId("mechanic-recovery-states-2")).toContainText("AI 建议关联技能");
  await expect(review.getByTestId("mechanic-recovery-skills-support")).toContainText("Runtime 能力缺口");
  await expect(review.locator("details[open]")).toHaveCount(0);
  await expect(review).toContainText("states.2");
  await review.screenshot({path: evidenceScreenshot("mechanic-recovery-batch-review.png")});

  await request.post(fakeApi("/__test__/mechanic-recovery/fail-next-provider-call"));
  let failureConsentMessage = "";
  const failureResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" && response.url().endsWith("/propose-mechanic-recovery"),
  );
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("未保存的机制建议");
    page.once("dialog", async (providerDialog) => {
      failureConsentMessage = providerDialog.message();
      await providerDialog.accept();
    });
    await dialog.accept();
  });
  await recoveryButton.click();
  expect(failureConsentMessage).toContain("可能产生费用");
  expect((await failureResponsePromise).status()).toBe(422);
  await expect(page.locator(".combat-authoring-feedback")).toContainText("模型调用失败或连接状态未知", {timeout: 30000});
  await expect(review.getByTestId("mechanic-recovery-skills-basic_attack")).toContainText("待审核");
  const providerCallsAfterFailure = await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls"));
  expect((await providerCallsAfterFailure.json()).calls).toBe(callCountBefore + 2);

  const skillsStep = page.locator('[data-product-step="skills"]');
  if (await skillsStep.isVisible()) await skillsStep.click();
  await page.locator(".combat-authoring-skill-rail button").nth(1).click();
  await expect(page.getByTestId("typed-mechanic-editor")).toBeVisible();

  await review.getByTestId("mechanic-recovery-states-2").getByRole("button", {name: "接受此建议"}).click();
  const basicSuggestion = review.getByTestId("mechanic-recovery-skills-basic_attack");
  await basicSuggestion.getByRole("button", {name: "载入编辑器修改"}).click();
  const mechanicEditor = page.getByTestId("typed-mechanic-editor");
  await expect(mechanicEditor).toBeVisible();
  const triggerField = page.locator('[data-diagnostic-path="skills.basic_attack.typed_mechanic.actions[0].trigger_text"]');
  await expect(triggerField).toBeVisible();
  await triggerField.fill("普通攻击命中后完成用户人工确认的冲击");
  await basicSuggestion.scrollIntoViewIfNeeded();
  await basicSuggestion.getByRole("button", {name: "确认采用当前编辑"}).click();
  await expect(basicSuggestion).toContainText("已确认，待保存");
  await page.screenshot({path: evidenceScreenshot("mechanic-recovery-confirmed-selection.png"), fullPage: true});

  const saveResponse = page.waitForResponse((response) =>
    response.request().method() === "PUT" && response.url().endsWith("/authoring-draft"),
  );
  await page.getByRole("button", {name: "保存已确认项并重新检查"}).click();
  const saveResult = await saveResponse;
  expect(saveResult.ok(), await saveResult.text()).toBeTruthy();
  const savedResponse = await request.get(fakeApi(draftPath));
  const saved = await savedResponse.json();
  expect(saved.revision).toBe(before.revision + 1);
  expect(saved.draft.skills.basic_attack.typed_mechanic.actions[0].trigger_text).toBe("普通攻击命中后完成用户人工确认的冲击");
  expect(saved.draft.skills.basic_attack.actions[0]).toContain("普通攻击命中后完成用户人工确认的冲击");
  expect(saved.draft.skills.basic_attack.mechanic_binding_fingerprint).toMatch(/^[0-9a-f]{64}$/);
  expect(saved.draft.typed_states).toHaveLength(3);
  expect(saved.draft.typed_states[2].state_id).toBe("recovered_state_3");
  expect(saved.draft.states[0]).toBe(before.draft.states[0]);
  expect(saved.draft.states[1]).toBe(before.draft.states[1]);
  expect(saved.draft.skills.e.typed_mechanic).toEqual(before.draft.skills.e.typed_mechanic);
  expect(saved.draft.skills.q.typed_mechanic).toEqual(before.draft.skills.q.typed_mechanic);
  expect(saved.typed_mechanic_sync.skills.basic_attack).toBe("CURRENT");
  expect(saved.typed_mechanic_sync.skills.e).toBe("CURRENT");
  expect(saved.typed_mechanic_sync.skills.q).toBe("CURRENT");
  expect(saved.typed_mechanic_sync.states).toBe("CURRENT");
  expect(saved.runtime_candidate).toBeNull();
  expect(saved.typed_mechanic_sync.generic_program).toBe("MISSING");
  expect(saved.numeric_target_catalog.targets.some((target: {key: string}) =>
    target.key === "skill_basic_attack_action_time_seconds",
  )).toBeTruthy();
  expect(saved.mechanic_recovery_sources.map((source: {source_id: string}) => source.source_id)).toEqual([
    "skills.passive", "skills.r", "skills.support",
  ]);

  await page.reload();
  await expect(page.locator(`[data-draft-id="${fixture.draft_id}"]`)).toBeVisible({timeout: 30000});
  const reloadSkillsStep = page.locator('[data-product-step="skills"]');
  if (await reloadSkillsStep.isVisible()) await reloadSkillsStep.click();
  await expect(page.getByTestId("typed-mechanic-editor")).toBeVisible({timeout: 30000});
  await page.locator(".combat-authoring-skill-rail button").nth(0).click();
  await expect(page.locator('[data-diagnostic-path="skills.basic_attack.typed_mechanic.actions[0].trigger_text"]')).toHaveValue("普通攻击命中后完成用户人工确认的冲击");

  await page.locator(".combat-authoring-skill-rail button").nth(1).click();
  const manualEditor = page.getByTestId("typed-mechanic-editor");
  await expect(manualEditor).toBeVisible();
  await manualEditor.locator('[data-diagnostic-path="skills.passive.typed_mechanic.input_type"]').selectOption("direct_action");
  await manualEditor.locator('[data-diagnostic-path="skills.passive.typed_mechanic.role_in_loop"]').selectOption("build");
  await manualEditor.getByRole("button", {name: "添加机制动作"}).click();
  await manualEditor.locator('[data-diagnostic-path="skills.passive.typed_mechanic.actions[0].kind"]').selectOption("damage");
  await manualEditor.locator('[data-diagnostic-path="skills.passive.typed_mechanic.actions[0].machine_event"]').selectOption("direct_hit");
  await manualEditor.locator('[data-diagnostic-path="skills.passive.typed_mechanic.actions[0].target"]').selectOption("enemy");
  await manualEditor.locator('[data-diagnostic-path="skills.passive.typed_mechanic.actions[0].trigger_text"]').fill("人工确认的被动命中条件");
  await manualEditor.locator('[data-diagnostic-path="skills.passive.typed_mechanic.actions[0].unit"]').selectOption("percent_atk");
  await page.getByLabel("确认被动结构化机制来源").check();
  const manualSave = page.waitForResponse((response) =>
    response.request().method() === "PUT" && response.url().endsWith("/authoring-draft"),
  );
  await page.getByRole("button", {name: "保存结构化规则并重新检查"}).click();
  expect((await manualSave).ok()).toBeTruthy();
  const manuallyRecoveredResponse = await request.get(fakeApi(draftPath));
  const manuallyRecovered = await manuallyRecoveredResponse.json();
  expect(manuallyRecovered.revision).toBe(saved.revision + 1);
  expect(manuallyRecovered.typed_mechanic_sync.skills.passive).toBe("CURRENT");
  expect(manuallyRecovered.typed_mechanic_sync.states).toBe("CURRENT");
  expect((await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls")).then((response) => response.json())).calls).toBe(callCountBefore + 2);
});

test("field-scoped autofill proposes and saves only the selected Typed field", async ({page, request}) => {
  await page.route("**/api/**", async (route) => {
    const incoming = new URL(route.request().url());
    const response = await route.fetch({url: fakeApi(incoming.pathname + incoming.search)});
    await route.fulfill({response});
  });

  const fixture = await request.get(fakeApi("/__test__/mechanic-recovery/fixture")).then((response) => response.json()) as {
    character_id: string;
    draft_id: string;
  };
  const draftPath = `/api/combat-designer/authoring-drafts/${fixture.draft_id}`;
  const before = await request.get(fakeApi(draftPath)).then((response) => response.json());
  const beforeE = before.draft.skills.e;
  const callsBefore = await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls")).then((response) => response.json());

  await page.goto(`/skills?character_id=${encodeURIComponent(fixture.character_id)}&draft_id=${encodeURIComponent(fixture.draft_id)}`);
  await expect(page.locator(`[data-draft-id="${fixture.draft_id}"]`)).toBeVisible({timeout: 30000});
  const skillsStep = page.locator('[data-product-step="skills"]');
  if (await skillsStep.isVisible()) await skillsStep.click();
  await page.locator(".combat-authoring-skill-rail button").nth(2).click();
  const editor = page.getByTestId("typed-mechanic-editor");
  await expect(editor).toBeVisible();
  await editor.getByLabel("选择要重新生成的结构化字段").selectOption("description");

  const providerRequest = page.waitForRequest((incoming) =>
    incoming.method() === "POST" && incoming.url().endsWith("/propose-mechanic-recovery"),
  );
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("1 个技能来源");
    expect(dialog.message()).toContain("最多调用模型 1 次");
    await dialog.accept();
  });
  await editor.getByRole("button", {name: "仅重生成所选字段"}).click();
  const requestSent = await providerRequest;
  expect(requestSent.postDataJSON()).toMatchObject({
    expected_revision: before.revision,
    expected_source_count: 1,
    source_ids: ["skills.e"],
    fields_by_source: {"skills.e": ["description"]},
  });

  const review = page.getByTestId("mechanic-recovery-review");
  const suggestion = review.getByTestId("mechanic-recovery-skills-e");
  await expect(suggestion).toContainText("结构化说明：e 的合成机制建议。");
  await expect(suggestion).toContainText("需要你确认：Typed 技能说明");
  await expect(suggestion).toContainText("建议通过现有 Typed 事件契约");
  await expect(page.locator('[data-diagnostic-path="skills.e.typed_mechanic.description"]')).toHaveValue(beforeE.typed_mechanic.description);
  const providerCallsAfterProposal = await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls")).then((response) => response.json());
  expect(providerCallsAfterProposal.calls).toBe(callsBefore.calls + 1);
  expect((await request.get(fakeApi(draftPath)).then((response) => response.json())).revision).toBe(before.revision);

  await suggestion.getByRole("button", {name: "接受此建议"}).click();
  const saveResponse = page.waitForResponse((response) =>
    response.request().method() === "PUT" && response.url().endsWith("/authoring-draft"),
  );
  await page.getByRole("button", {name: "保存已确认项并重新检查"}).click();
  const scopedSaveResult = await saveResponse;
  expect(scopedSaveResult.ok(), await scopedSaveResult.text()).toBeTruthy();
  const saved = await request.get(fakeApi(draftPath)).then((response) => response.json());
  expect(saved.revision).toBe(before.revision + 1);
  expect(saved.draft.skills.e.description).toBe(beforeE.description);
  expect(saved.draft.skills.e.typed_mechanic.description).toBe("e 的合成机制建议。");
  expect(saved.draft.skills.e.typed_mechanic.actions).toEqual(beforeE.typed_mechanic.actions);
  expect(saved.draft.skills.e.typed_mechanic.input_type).toBe(beforeE.typed_mechanic.input_type);

  await page.screenshot({path: evidenceScreenshot("typed-field-autofill-review.png"), fullPage: true});
  await page.reload();
  await expect(page.locator(`[data-draft-id="${fixture.draft_id}"]`)).toBeVisible({timeout: 30000});
  const reloadSkillsStep = page.locator('[data-product-step="skills"]');
  if (await reloadSkillsStep.isVisible()) await reloadSkillsStep.click();
  await page.locator(".combat-authoring-skill-rail button").nth(2).click();
  await expect(page.locator('[data-diagnostic-path="skills.e.typed_mechanic.description"]')).toHaveValue("e 的合成机制建议。");
});

test("full Typed autofill stays review-only until accepted and preserves readable prose", async ({page, request}) => {
  await page.route("**/api/**", async (route) => {
    const incoming = new URL(route.request().url());
    const response = await route.fetch({url: fakeApi(incoming.pathname + incoming.search)});
    await route.fulfill({response});
  });

  const fixture = await request.get(fakeApi("/__test__/mechanic-recovery/fixture")).then((response) => response.json()) as {
    character_id: string;
    draft_id: string;
  };
  const draftPath = `/api/combat-designer/authoring-drafts/${fixture.draft_id}`;
  const before = await request.get(fakeApi(draftPath)).then((response) => response.json());
  const beforeE = before.draft.skills.e;
  const callsBefore = await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls")).then((response) => response.json());

  await page.goto(`/skills?character_id=${encodeURIComponent(fixture.character_id)}&draft_id=${encodeURIComponent(fixture.draft_id)}`);
  await expect(page.locator(`[data-draft-id="${fixture.draft_id}"]`)).toBeVisible({timeout: 30000});
  const skillsStep = page.locator('[data-product-step="skills"]');
  if (await skillsStep.isVisible()) await skillsStep.click();
  await page.locator(".combat-authoring-skill-rail button").nth(2).click();
  const editor = page.getByTestId("typed-mechanic-editor");
  await expect(editor).toBeVisible();

  const providerRequest = page.waitForRequest((incoming) =>
    incoming.method() === "POST" && incoming.url().endsWith("/propose-mechanic-recovery"),
  );
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("1 个技能来源");
    await dialog.accept();
  });
  await editor.getByRole("button", {name: "AI 补全结构化字段"}).click();
  const requestSent = await providerRequest;
  expect(requestSent.postDataJSON()).toMatchObject({
    expected_revision: before.revision,
    source_ids: ["skills.e"],
    fields_by_source: {"skills.e": ["all"]},
  });

  const review = page.getByTestId("mechanic-recovery-review");
  const suggestion = review.getByTestId("mechanic-recovery-skills-e");
  await expect(suggestion).toContainText("历史设计：合成技能 e");
  await expect(suggestion).toContainText("结构化说明：e 的合成机制建议。");
  await expect(suggestion).toContainText("需要你确认：输入方式、技能循环职责、技能使用消耗方式、Typed 技能说明");
  await expect(page.locator('[data-diagnostic-path="skills.e.typed_mechanic.description"]')).toHaveValue(beforeE.typed_mechanic.description);
  expect((await request.get(fakeApi(draftPath)).then((response) => response.json())).revision).toBe(before.revision);

  await suggestion.getByRole("button", {name: "接受此建议"}).click();
  const saveResponse = page.waitForResponse((response) =>
    response.request().method() === "PUT" && response.url().endsWith("/authoring-draft"),
  );
  await page.getByRole("button", {name: "保存已确认项并重新检查"}).click();
  const response = await saveResponse;
  expect(response.ok(), await response.text()).toBeTruthy();
  const saved = await request.get(fakeApi(draftPath)).then((result) => result.json());
  expect(saved.revision).toBe(before.revision + 1);
  expect(saved.draft.skills.e.name).toBe(beforeE.name);
  expect(saved.draft.skills.e.description).toBe(beforeE.description);
  expect(saved.draft.skills.e.typed_mechanic.name).toBe(beforeE.typed_mechanic.name);
  expect(saved.draft.skills.e.typed_mechanic.description).toBe("e 的合成机制建议。");
  expect(saved.draft.skills.e.typed_mechanic.actions).not.toEqual(beforeE.typed_mechanic.actions);
  expect(saved.typed_mechanic_sync.skills.e).toBe("CURRENT");
  expect(saved.typed_mechanic_sync.generic_program).toBe("MISSING");
  const callsAfter = await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls")).then((result) => result.json());
  expect(callsAfter.calls).toBe(callsBefore.calls + 1);

  await page.reload();
  await expect(page.locator(`[data-draft-id="${fixture.draft_id}"]`)).toBeVisible({timeout: 30000});
  const reloadSkillsStep = page.locator('[data-product-step="skills"]');
  if (await reloadSkillsStep.isVisible()) await reloadSkillsStep.click();
  await page.locator(".combat-authoring-skill-rail button").nth(2).click();
  await expect(page.locator('[data-diagnostic-path="skills.e.typed_mechanic.description"]')).toHaveValue("e 的合成机制建议。");
});
