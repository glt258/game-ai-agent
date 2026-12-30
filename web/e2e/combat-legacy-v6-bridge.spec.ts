import {expect, test} from "@playwright/test";

const API = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";

test.beforeEach(async ({page}) => {
  await page.route("**/api/**", async (route) => {
    const incoming = new URL(route.request().url());
    const response = await route.fetch({url: `${API}${incoming.pathname}${incoming.search}`});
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
      model: "deepseek-flash",
      base_url: "https://api.deepseek.com",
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

test("historical Draft can complete scoped V6 mechanics and edit a new number in one review", async ({page, request}) => {
  test.setTimeout(150_000);
  const fixture = await (await request.get(`${API}/__test__/authoring-bridge/fixture`)).json();
  const draftUrl = `${API}/api/combat-designer/authoring-drafts/${fixture.draft_id}`;
  const before = await (await request.get(draftUrl)).json();
  const providerCallsBefore = (await (await request.get(`${API}/__test__/mechanic-recovery/provider-calls`)).json()).calls;

  await page.goto(`/skills?character_id=${fixture.character_id}&draft_id=${fixture.draft_id}&view=generation&from=studio`);
  const scopePicker = page.getByTestId("v6-authoring-bridge-scope-picker");
  await expect(scopePicker).toBeVisible({timeout: 30_000});
  for (const slot of ["普通攻击", "被动", "E", "Q"]) {
    await scopePicker.getByLabel(`允许 AI 补全 ${slot}`).check();
  }
  const start = page.getByRole("button", {name: "让 AI 补全缺失的机制和数值", exact: true});
  await expect(start).toBeEnabled();

  const runRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"),
  );
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("补全 普通攻击、被动、E、Q");
    expect(dialog.message()).toContain("最多调用模型 6 次");
    await dialog.accept();
  });
  await start.click();
  const runRequest = await runRequestPromise;
  expect(runRequest.postDataJSON()).toMatchObject({
    authoring_draft_id: fixture.draft_id,
    authoring_draft_revision: fixture.revision,
    generation_contract: "combat_designer_v6_unified",
    authoring_bridge: {allowed_skill_slots: ["basic_attack", "passive", "e", "q"]},
  });
  const runResponse = await runRequest.response();
  if (!runResponse) throw new Error("Bridge V6 generation request received no response.");
  expect(runResponse.status()).toBe(202);
  const accepted = await runResponse.json();

  await expect.poll(async () => {
    const response = await request.get(`${API}/api/combat-designer/ai/generation-runs/${accepted.run_id}`);
    return (await response.json()).status;
  }, {timeout: 60_000}).toBe("SUCCEEDED");
  const run = await (await request.get(`${API}/api/combat-designer/ai/generation-runs/${accepted.run_id}`)).json();
  expect(run.authoring_bridge.allowed_skill_slots).toEqual(["basic_attack", "passive", "e", "q"]);
  expect(run.authoring_bridge.allowed_numeric_target_ids).toContain("skill_e_cooldown_seconds");
  expect(run.authoring_bridge.preserved_numeric_target_ids).toContain("skill_q_cooldown_seconds");
  expect(run.authoring_bridge.allowed_numeric_target_ids).not.toContain("skill_q_cooldown_seconds");
  expect(run.audits.find((audit: {stage: string}) => audit.stage === "core_concept").provider_call_status).toBe("NOT_CALLED");
  const providerCallsAfter = (await (await request.get(`${API}/__test__/mechanic-recovery/provider-calls`)).json()).calls;
  expect(providerCallsAfter - providerCallsBefore).toBe(3);
  const afterGeneration = await (await request.get(draftUrl)).json();
  expect(afterGeneration.revision).toBe(before.revision);
  expect(afterGeneration.draft).toEqual(before.draft);

  await page.getByRole("tab", {name: "方案审核"}).click();
  const review = page.getByTestId("v6-candidate-acceptance");
  await expect(review).toBeVisible({timeout: 30_000});
  await expect(review.getByTestId("v6-bridge-mechanic-review")).toContainText("E 命中后获得霜势");
  await expect(review.getByTestId("v6-bridge-mechanic-review")).toContainText("Resource frost_momentum");

  const eCooldownRow = review.getByRole("row").filter({hasText: "skill_e_cooldown_seconds"});
  const eCooldown = eCooldownRow.getByLabel("编辑数值 e 的 cooldown_seconds");
  await expect(eCooldown).toBeDisabled();
  await review.getByLabel("采纳技能 E").check();
  await review.getByLabel("采纳数值 e 的 cooldown_seconds").check();
  await eCooldown.fill("4.25");
  await review.getByRole("button", {name: "预览所选内容影响"}).click();
  const dependency = review.getByTestId("v6-candidate-impact");
  await expect(dependency).toContainText("frost_momentum");
  await expect(dependency).toContainText("q");
  await expect(dependency.getByRole("alert")).toContainText("不能只替换其中一项");
  const stillUnchanged = await (await request.get(draftUrl)).json();
  expect(stillUnchanged.revision).toBe(before.revision);
  expect(stillUnchanged.draft).toEqual(before.draft);

  for (const slot of ["普通攻击", "被动", "Q"]) {
    await review.getByLabel(`采纳技能 ${slot}`).check();
  }
  await review.getByLabel("接受 Stage B Typed State 定义").check();
  await review.getByRole("button", {name: "预览所选内容影响"}).click();
  await expect(dependency.getByRole("alert")).toHaveCount(0);
  const save = review.getByRole("button", {name: "确认并保存所选内容"});
  await expect(save).toBeEnabled();
  await save.click();
  await expect(review.getByTestId("v6-candidate-saved")).toContainText(`revision ${before.revision + 1}`);

  const saved = await (await request.get(draftUrl)).json();
  expect(saved.revision).toBe(before.revision + 1);
  const savedNumbers = new Map(saved.draft.numeric.values.map((item: {target_id: string; value: string}) => [item.target_id, item.value]));
  expect(savedNumbers.get("skill_e_cooldown_seconds")).toBe("4.25");
  expect(savedNumbers.get("skill_q_cooldown_seconds")).toBe("9");
  expect(saved.draft.skills.support).toEqual(before.draft.skills.support);
  const sqlite = await (await request.get(`${API}/__test__/combat-review/sqlite-evidence`, {
    params: {character_id: fixture.character_id, run_id: accepted.run_id},
  })).json();
  expect(sqlite.storage).toBe("sqlite_file");
  expect(sqlite.integrity_check).toBe("ok");
  const savedRow = sqlite.drafts.find((item: {draft_id: string}) => item.draft_id === fixture.draft_id);
  expect(savedRow.revision).toBe(saved.revision);
  expect(savedRow.payload).toEqual(saved.draft);

  await page.reload();
  await expect(page.getByTestId("v6-candidate-acceptance")).toBeVisible({timeout: 30_000});
  await expect(page.getByLabel("编辑数值 e 的 cooldown_seconds")).toHaveValue("4.25");
  await expect(page.getByTestId("v6-candidate-acceptance")).toContainText("已采纳到 Draft");
  const restored = await (await request.get(draftUrl)).json();
  expect(restored.draft.numeric.values.find((item: {target_id: string}) => item.target_id === "skill_e_cooldown_seconds").value).toBe("4.25");
});
