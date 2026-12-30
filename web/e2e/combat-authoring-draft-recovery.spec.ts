import {expect, test} from "@playwright/test";

const characterId = "char_office_006";
const draftId = "combat-kit-929cd16100914a71b7e3dab266924094";

async function expectSavedStateSources(page: import("@playwright/test").Page, states: string[]) {
  const stateEditor = page.getByTestId("structured-state-editor");
  await expect(stateEditor).toBeVisible();
  const rows = stateEditor.locator(".combat-structured-state-row");
  await expect(rows).toHaveCount(states.length);
  for (const [index, state] of states.entries()) {
    const row = rows.nth(index);
    await row.locator("details").first().locator("summary").click();
    await expect(row).toContainText(state);
  }
}

test("opens Mahiru's saved Authoring Draft by draft ID and restores it after refresh", async ({page}) => {
  // The original Studio-backed Canon endpoints take several seconds in the local dev server.
  test.setTimeout(120_000);
  const expectLoaded = expect.configure({timeout: 30_000});
  const writeRequests: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/") && request.method() !== "GET") {
      writeRequests.push(`${request.method()} ${url.pathname}`);
    }
  });

  await page.goto(`/skills?character_id=${characterId}`);
  await expectLoaded(page.getByRole("combobox", {name: "选择世界观角色"})).toHaveValue(characterId);

  const savedDraftPicker = page.getByRole("combobox", {name: "打开已保存的战斗设计草稿"});
  const authoringOptions = savedDraftPicker.locator('option[value^="authoring:"]');
  await expectLoaded(authoringOptions).toHaveCount(3);
  const draftOptionValues = await authoringOptions.evaluateAll((options) =>
    options.map((option) => (option as HTMLOptionElement).value));
  expect(new Set(draftOptionValues).size).toBe(3);
  expect(draftOptionValues).toContain(`authoring:${draftId}`);
  await expect(savedDraftPicker.locator(`option[value="authoring:${draftId}"]`)).toBeAttached();
  await savedDraftPicker.selectOption(`authoring:${draftId}`);

  const savedDraftPanel = page.locator(`[data-draft-id="${draftId}"]`);
  await expectLoaded(savedDraftPanel).toBeVisible();
  await expectLoaded(savedDraftPanel.locator(".combat-authoring-footer span")).toContainText("修订 23 · 已保存");

  const directRead = await page.request.get(`/api/combat-designer/authoring-drafts/${draftId}`);
  expect(directRead.status()).toBe(200);
  const saved = await directRead.json();
  expect(saved).toMatchObject({
    draft_id: draftId,
    character_id: characterId,
    revision: 23,
    draft: {r_status: "DEFINED", states: expect.arrayContaining([expect.any(String)])},
  });
  expect(saved.draft.states).toHaveLength(3);
  expect(saved.draft.core_concept).toBeTruthy();
  expect(saved.draft.skills.basic_attack.name).toBe("追街的十二拍");
  expect(saved.draft.skills.e.name).toBe("第二遍才高兴");
  expect(saved.draft.skills.passive.name).toBe("街声拾遗");
  expect(saved.draft.skills.q.name).toBe("满座掌声响起来");
  expect(saved.draft.skills.support.name).toBe("采样标记");
  expect(saved.draft.skills.r.name).toBe("返场录音");
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(draftId);

  const workflow = page.getByRole("navigation", {name: "角色设计流程"});
  await workflow.getByRole("button", {name: /角色定位与需求/}).click();
  const conceptRule = saved.draft.core_concept.core_mechanic.rule as string;
  await expectLoaded(page.locator('section[aria-label="核心玩法构思"]')).toContainText(conceptRule);

  const slotNames = [
    ["basic_attack", "普通攻击", "追街的十二拍"],
    ["passive", "被动", "街声拾遗"],
    ["e", "E", "第二遍才高兴"],
    ["q", "Q", "满座掌声响起来"],
    ["support", "Support", "采样标记"],
  ] as const;
  await workflow.getByRole("button", {name: /技能设计/}).click();
  await expectSavedStateSources(page, saved.draft.states as string[]);
  const skillRail = page.getByRole("navigation", {name: "选择技能"});
  for (const [slot, label, name] of slotNames) {
    await skillRail.getByRole("button", {name: new RegExp(label)}).click();
    await expectLoaded(page.locator(`.combat-authoring-skill-card[data-diagnostic-slot="${slot}"] > header h4`)).toHaveText(name);
  }

  await page.reload();
  await expectLoaded(page.locator(`[data-draft-id="${draftId}"]`)).toBeVisible();
  await expectLoaded(savedDraftPanel.locator(".combat-authoring-footer span")).toContainText("修订 23 · 已保存");
  await page.getByRole("navigation", {name: "角色设计流程"}).getByRole("button", {name: /技能设计/}).click();
  await expectSavedStateSources(page, saved.draft.states as string[]);
  const refreshedSkillRail = page.getByRole("navigation", {name: "选择技能"});
  for (const [slot, label, name] of slotNames) {
    await refreshedSkillRail.getByRole("button", {name: new RegExp(label)}).click();
    await expectLoaded(page.locator(`.combat-authoring-skill-card[data-diagnostic-slot="${slot}"] > header h4`)).toHaveText(name);
  }
  expect(writeRequests).toEqual([]);
});

test("restores a saved Authoring Draft by ID when its generation run is unavailable", async ({page}) => {
  test.setTimeout(90_000);
  const expectLoaded = expect.configure({timeout: 30_000});
  const writeRequests: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/") && request.method() !== "GET") {
      writeRequests.push(`${request.method()} ${url.pathname}`);
    }
  });
  await page.route(`**/api/combat-designer/authoring-drafts/${draftId}`, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({response, json: {...body, linked_generation_run: null}});
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftId}`);
  const savedDraft = page.locator(`[data-draft-id="${draftId}"]`);
  await expectLoaded(savedDraft).toBeVisible();
  await expectLoaded(savedDraft.locator(".combat-authoring-footer span")).toContainText("修订 23 · 已保存");
  const expectedNames = [
    ["普通攻击", "追街的十二拍"],
    ["被动", "街声拾遗"],
    ["E", "第二遍才高兴"],
    ["Q", "满座掌声响起来"],
    ["Support", "采样标记"],
  ] as const;
  for (const [label, name] of expectedNames) {
    await expectLoaded(savedDraft.getByRole("textbox", {name: `${label}创作名称`})).toHaveValue(name);
  }
  await expectLoaded(savedDraft.locator('[aria-label="保存的核心玩法"]')).toBeVisible();
  await expectLoaded(savedDraft.locator('[aria-label="保存的状态定义"]')).toContainText("3 项");

  await page.reload();
  const restored = page.locator(`[data-draft-id="${draftId}"]`);
  await expectLoaded(restored).toBeVisible();
  await expectLoaded(restored.locator(".combat-authoring-footer span")).toContainText("修订 23 · 已保存");
  for (const [label, name] of expectedNames) {
    await expectLoaded(restored.getByRole("textbox", {name: `${label}创作名称`})).toHaveValue(name);
  }
  expect(writeRequests).toEqual([]);
});
