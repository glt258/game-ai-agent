import {mkdirSync} from "node:fs";
import {dirname, resolve} from "node:path";
import {expect, test} from "@playwright/test";

const FAKE_API = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";
const CHARACTER_ID = "char_office_006";
const DRAFT_ID = "combat-kit-929cd16100914a71b7e3dab266924094";

function fakeApi(path: string): string {
  return FAKE_API + path;
}

function evidenceScreenshot(filename: string): string {
  const output = resolve(process.env.COMBAT_DESIGNER_EVIDENCE_DIR ?? "test-results", filename);
  mkdirSync(dirname(output), {recursive: true});
  return output;
}

function mechanismSourceIssueCount(issues: Array<{field_path: string; rule_code: string}>): number {
  return issues.filter((issue) => issue.rule_code === "NUMERIC_TARGET_DEFINITION_REQUIRED"
    && (/^skills\.[a-z_]+$/.test(issue.field_path)
      || ["states", "typed_states", "typed_states_binding_fingerprint"].includes(issue.field_path))).length;
}

test("legacy resource/state notes become persisted Typed IR through the visible editor", async ({page, request}) => {
  await page.route("**/api/**", async (route) => {
    const incoming = new URL(route.request().url());
    const response = await route.fetch({url: fakeApi(incoming.pathname + incoming.search)});
    await route.fulfill({response});
  });

  const beforeResponse = await request.get(fakeApi("/api/combat-designer/authoring-drafts/" + DRAFT_ID));
  expect(beforeResponse.ok()).toBeTruthy();
  const before = await beforeResponse.json();
  expect(before.draft_id).toBe(DRAFT_ID);
  expect(before.revision).toBe(23);
  expect(before.draft.typed_states).toBeNull();
  expect(before.typed_mechanic_sync.skills.e).toBe("MISSING");
  expect(mechanismSourceIssueCount(before.validation.issues)).toBe(7);
  let providerActionRequests = 0;
  page.on("request", (browserRequest) => {
    const path = new URL(browserRequest.url()).pathname;
    if (browserRequest.method() === "POST" && /\/ai\/(generation-runs|.*propose)/.test(path)) providerActionRequests += 1;
  });

  await page.goto("/skills?character_id=" + CHARACTER_ID + "&draft_id=" + DRAFT_ID);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(CHARACTER_ID);
  await expect(page.locator('[data-draft-id="' + DRAFT_ID + '"]')).toBeVisible({timeout: 30000});
  const authoring = page.locator(".combat-authoring-container");
  if (await authoring.count()) {
    const open = await authoring.evaluate((element) => (element as HTMLDetailsElement).open);
    if (!open) await authoring.locator(":scope > summary").click();
  }
  const firstStateIssue = page.getByTestId("diagnostic-group-mechanism-source").getByRole("button", {name: "前往来源 1"});
  await firstStateIssue.click();
  await expect(page.locator('[data-product-step="skills"]')).toHaveAttribute("aria-current", "step");
  await expect(page.getByTestId("typed-mechanic-editor")).toBeVisible({timeout: 30000});
  await expect(page.getByTestId("structured-state-editor")).toBeVisible();
  await expect(page.locator(".combat-structured-state-row")).toHaveCount(3);
  await expect(page.getByLabel(/是否随时间过期/)).toHaveCount(0);
  const focusedSourceField = page.locator('[data-state-source-index="0"] select').first();
  await expect(focusedSourceField).toBeFocused();
  const feedbackBounds = await page.locator(".combat-authoring-feedback").boundingBox();
  const focusedFieldBounds = await focusedSourceField.boundingBox();
  if (!feedbackBounds || !focusedFieldBounds) throw new Error("导航反馈或定位字段没有实际布局位置。");
  const feedbackOverlapsField = feedbackBounds.x < focusedFieldBounds.x + focusedFieldBounds.width
    && feedbackBounds.x + feedbackBounds.width > focusedFieldBounds.x
    && feedbackBounds.y < focusedFieldBounds.y + focusedFieldBounds.height
    && feedbackBounds.y + feedbackBounds.height > focusedFieldBounds.y;
  expect(feedbackOverlapsField).toBe(false);
  const resourceRow = page.locator('[data-state-source-index="0"]');
  await resourceRow.locator("select").first().selectOption("RESOURCE");
  await resourceRow.locator("select").nth(1).selectOption("sample_stack");
  await expect(page.getByText(/资源通过技能动作获取或消耗。当前 Typed IR\/Runtime 没有资源按时间过期或清空动作/)).toBeVisible();

  const timedState = page.locator('[data-state-source-index="1"]');
  await timedState.locator("select").first().selectOption("STATE");
  await page.locator('[data-diagnostic-path="typed_states.1.name"]').fill("合成采样窗口");
  await page.locator('[data-diagnostic-path="typed_states.1.purpose"]').fill("E 命中后创建的限时状态。");
  await page.locator('[data-diagnostic-path="typed_states.1.lifecycle"]').selectOption("timed");
  await page.locator('[data-diagnostic-path="numeric.values.state_manual_state_1_duration_seconds"]').fill("8");

  const eventState = page.locator('[data-state-source-index="2"]');
  await eventState.locator("select").first().selectOption("STATE");
  await page.locator('[data-diagnostic-path="typed_states.2.name"]').fill("合成回响状态");
  await page.locator('[data-diagnostic-path="typed_states.2.purpose"]').fill("由直接命中事件结束的状态。");
  await page.locator('[data-diagnostic-path="typed_states.2.lifecycle"]').selectOption("event_bound");
  await page.locator('[data-diagnostic-path="typed_states.2.expires_on"]').selectOption("direct_hit");

  await page.locator(".combat-authoring-skill-rail button").nth(2).click();
  const skillEditor = page.getByTestId("typed-mechanic-editor");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.input_type"]').selectOption("direct_action");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.role_in_loop"]').selectOption("build");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.activation_cost_mode"]').selectOption("COOLDOWN");
  await expect(skillEditor.getByLabel("冷却秒数")).toBeChecked();
  await expect(skillEditor.getByLabel("冷却秒数")).toBeDisabled();
  await skillEditor.getByRole("button", {name: "添加机制动作"}).click();
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[0].kind"]').selectOption("resource_gain");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[0].machine_event"]').selectOption("direct_hit");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[0].target"]').selectOption("self");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[0].trigger_text"]').fill("E 命中后获得采样");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[0].reference_id"]').selectOption("sample_stack");
  await skillEditor.getByRole("button", {name: "添加机制动作"}).click();
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[1].kind"]').selectOption("state_apply");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[1].machine_event"]').selectOption("direct_hit");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[1].target"]').selectOption("selected_enemy");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[1].trigger_text"]').fill("E 命中后施加状态");
  await skillEditor.locator('[data-diagnostic-path="skills.e.typed_mechanic.actions[1].reference_id"]').selectOption("manual_state_1");
  await skillEditor.getByLabel("确认E结构化机制来源").check();

  await page.locator(".combat-authoring-skill-rail button").nth(3).click();
  const qEditor = page.getByTestId("typed-mechanic-editor");
  await qEditor.locator('[data-diagnostic-path="skills.q.typed_mechanic.input_type"]').selectOption("direct_action");
  await qEditor.locator('[data-diagnostic-path="skills.q.typed_mechanic.role_in_loop"]').selectOption("payoff");
  await qEditor.locator('[data-diagnostic-path="skills.q.typed_mechanic.activation_cost_mode"]').selectOption("RESOURCE");
  await qEditor.getByRole("button", {name: "添加机制动作"}).click();
  await qEditor.locator('[data-diagnostic-path="skills.q.typed_mechanic.actions[0].kind"]').selectOption("resource_spend");
  await qEditor.locator('[data-diagnostic-path="skills.q.typed_mechanic.actions[0].machine_event"]').selectOption("on_use");
  await qEditor.locator('[data-diagnostic-path="skills.q.typed_mechanic.actions[0].target"]').selectOption("self");
  await qEditor.locator('[data-diagnostic-path="skills.q.typed_mechanic.actions[0].trigger_text"]').fill("Q 使用时消耗采样");
  await qEditor.locator('[data-diagnostic-path="skills.q.typed_mechanic.actions[0].reference_id"]').selectOption("sample_stack");
  await qEditor.getByLabel("确认Q结构化机制来源").check();
  await page.locator(".combat-structured-mechanic-editor").screenshot({path: evidenceScreenshot("combat-structured-mechanic-editor-before-save.png")});
  await page.locator(".combat-structured-state-editor").screenshot({path: evidenceScreenshot("combat-structured-state-editor-before-save.png")});

  await page.getByRole("button", {name: "保存结构化规则并重新检查"}).click();
  await expect(page.locator(".combat-authoring-revision")).toContainText("24", {timeout: 30000});
  const savedResponse = await request.get(fakeApi("/api/combat-designer/authoring-drafts/" + DRAFT_ID));
  expect(savedResponse.ok()).toBeTruthy();
  const saved = await savedResponse.json();
  expect(saved.revision).toBe(24);
  expect(mechanismSourceIssueCount(saved.validation.issues)).toBe(4);
  await expect(page.getByTestId("diagnostic-group-mechanism-source").locator("li")).toHaveCount(4);
  expect(saved.draft.typed_states).toHaveLength(2);
  expect(saved.draft.skills.e.typed_mechanic.actions[0]).toMatchObject({
    kind: "resource_gain", machine_event: "direct_hit", reference_id: "sample_stack",
  });
  expect(saved.draft.skills.e.typed_mechanic.numeric_fields).toContain("cooldown_seconds");
  expect(saved.draft.skills.q.typed_mechanic.actions[0]).toMatchObject({
    kind: "resource_spend", machine_event: "on_use", reference_id: "sample_stack",
  });
  expect(saved.draft.skills.e.mechanic_binding_fingerprint).toMatch(/^[0-9a-f]{64}$/);
  expect(saved.draft.typed_states_binding_fingerprint).toMatch(/^[0-9a-f]{64}$/);
  expect(saved.typed_mechanic_sync.skills.e).toBe("CURRENT");
  expect(saved.typed_mechanic_sync.skills.q).toBe("CURRENT");
  expect(saved.typed_mechanic_sync.states).toBe("CURRENT");
  expect(saved.typed_mechanic_sync.generic_program).toBe("MISSING");
  expect(saved.runtime_candidate).toBeNull();
  expect(saved.draft.core_concept.core_mechanic.mechanic_features).toEqual(before.draft.core_concept.core_mechanic.mechanic_features);
  expect(saved.draft.mechanism_gap).toBe(before.draft.mechanism_gap);
  expect(saved.draft.states).toEqual([
    "manual_state_1 · 合成采样窗口 · E 命中后创建的限时状态。 · timed",
    "manual_state_2 · 合成回响状态 · 由直接命中事件结束的状态。 · event_bound · direct_hit",
  ]);
  expect(saved.draft.core_concept.resources.some((item: {resource_id: string}) => item.resource_id === "sample_stack")).toBeTruthy();

  await page.reload();
  await expect(page.locator('[data-draft-id="' + DRAFT_ID + '"]')).toBeVisible({timeout: 30000});
  const skillsStep = page.locator('[data-product-step="skills"]');
  if (await skillsStep.isVisible()) await skillsStep.click();
  await expect(page.getByTestId("typed-mechanic-editor")).toBeVisible({timeout: 30000});
  await page.locator(".combat-authoring-skill-rail button").nth(2).click();
  await expect(page.getByText("与已保存字段一致")).toBeVisible();
  await page.locator(".combat-structured-mechanic-editor").screenshot({path: evidenceScreenshot("combat-structured-mechanic-editor-after-reload.png")});
  expect(providerActionRequests).toBe(0);
});
