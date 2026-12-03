import {expect, test, type Locator} from "@playwright/test";

type AuthoringDraftResponse = {
  draft_id: string;
  revision: number;
  draft: {
    run_id: string;
    source_artifact_id: string | null;
    character_name: string;
    creative_brief: string;
    combat_identity: Record<string, unknown>;
    core_concept: Record<string, unknown> | null;
    mechanism_notes: string[];
    states: string[];
    numeric: unknown;
    r_status: "DEFINED" | "NO_SKILL" | "UNKNOWN";
    skills: Record<string, {name: string; description: string; trigger: string; actions: string[]}>;
  };
};

async function openRNameField(editor: Locator): Promise<Locator> {
  const field = editor.getByLabel("R创作名称");
  if (await field.count() === 0) {
    // Some workbench versions place skill fields behind the skill-slot rail.
    const rSlot = editor.locator(".combat-slot-list button").nth(5);
    await expect(rSlot).toBeVisible();
    await rSlot.click();
  }
  await expect(field).toBeVisible();
  return field;
}

test("Optional R stays UNKNOWN while incomplete and becomes durable when fully designed", async ({page}) => {
  await page.goto("/skills");
  const rosterResponse = await page.request.get("/api/combat-designer/characters");
  expect(rosterResponse.ok()).toBeTruthy();
  const roster = await rosterResponse.json() as {
    characters: Array<{character_id: string}>;
  };
  const character = roster.characters.find(({character_id}) => !character_id.startsWith("combat_candidate_"));
  expect(character, "Combat roster must include a registered Canon role for draft creation").toBeDefined();
  const characterId = character!.character_id;

  const createResult = await page.evaluate(async (requestedCharacterId) => {
    const response = await fetch("/api/combat-designer/authoring-drafts", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        character_id: requestedCharacterId,
        creative_brief: "离线验收可选 R：确认未完成前保持 UNKNOWN，完整后可保存。",
        display_name: "Optional R 浏览器验收",
      }),
    });
    return {ok: response.ok, status: response.status, body: await response.json()};
  }, characterId);
  expect(
    createResult.ok,
    `Authoring Draft creation failed (HTTP ${createResult.status}): ${JSON.stringify(createResult.body)}`,
  ).toBeTruthy();
  const created = createResult.body as AuthoringDraftResponse;
  expect(created.draft.r_status).toBe("UNKNOWN");

  await page.goto(`/skills?character_id=${characterId}&draft_id=${created.draft_id}`);
  const editor = page.getByLabel("已保存创作草稿");
  await expect(editor).toBeVisible({timeout: 30_000});
  const rStatus = editor.locator(".combat-authoring-header");
  await expect(rStatus).toContainText(/R 状态：UNKNOWN|R 技能：待确认/);

  const rName = await openRNameField(editor);
  await rName.fill("受控离线 R");
  await expect(rStatus).toContainText(/R 状态：UNKNOWN|R 技能：待确认/);
  await expect(editor.getByRole("button", {name: "保存原创作草稿"})).toBeEnabled();

  const beforeSaveResponse = await page.request.get(
    `/api/combat-designer/authoring-drafts/${created.draft_id}`,
  );
  expect(beforeSaveResponse.ok()).toBeTruthy();
  const beforeSave = await beforeSaveResponse.json() as AuthoringDraftResponse;
  expect(beforeSave.revision).toBe(created.revision);
  expect(beforeSave.draft.r_status).toBe("UNKNOWN");
  expect(beforeSave.draft.skills.r).toBeUndefined();

  await editor.getByLabel("R创作描述").fill("投出纸牌镖刃，对目标造成一次直接伤害。");
  await editor.getByLabel("R创作触发").fill("玩家主动施放 R。");
  await editor.getByLabel("R创作动作").fill("对目标造成一次直接伤害。");
  await expect(rStatus).toContainText(/R 状态：DEFINED|R 技能：已配置/);

  let generationRunRequests = 0;
  page.on("request", (request) => {
    if (request.method() !== "GET" && new URL(request.url()).pathname.includes("/ai/generation-runs")) {
      generationRunRequests += 1;
    }
  });
  await editor.getByRole("button", {name: "保存原创作草稿"}).click();
  await expect(editor.getByText("已保存原草稿 · 修订 2")).toBeVisible();

  const savedResponse = await page.request.get(
    `/api/combat-designer/authoring-drafts/${created.draft_id}`,
  );
  expect(savedResponse.ok()).toBeTruthy();
  const saved = await savedResponse.json() as AuthoringDraftResponse;
  expect(saved.revision).toBe(created.revision + 1);
  expect(saved.draft.r_status).toBe("DEFINED");
  expect(saved.draft.skills.r).toMatchObject({
    name: "受控离线 R",
    description: "投出纸牌镖刃，对目标造成一次直接伤害。",
    trigger: "玩家主动施放 R。",
    actions: ["对目标造成一次直接伤害。"],
  });
  expect(Object.keys(saved.draft.skills)).toEqual(["r"]);
  expect(saved.draft).toMatchObject({
    run_id: created.draft.run_id,
    source_artifact_id: created.draft.source_artifact_id,
    character_name: created.draft.character_name,
    creative_brief: created.draft.creative_brief,
    combat_identity: created.draft.combat_identity,
    core_concept: created.draft.core_concept,
    mechanism_notes: created.draft.mechanism_notes,
    states: created.draft.states,
    numeric: created.draft.numeric,
  });
  expect(generationRunRequests).toBe(0);

  await page.reload();
  await expect(editor).toBeVisible();
  await expect(rStatus).toContainText(/R 状态：DEFINED|R 技能：已配置/);
  await expect(await openRNameField(editor)).toHaveValue("受控离线 R");
  await expect(editor.getByLabel("R创作描述")).toHaveValue("投出纸牌镖刃，对目标造成一次直接伤害。");
});
