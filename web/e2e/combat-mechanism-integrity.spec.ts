import {expect, test} from "@playwright/test";

// Only synthetic authoring rules. Simulation and evaluation use real backend
// routes; no AI endpoint is allowed, and no Canon or user draft is written.
test("mechanism evidence requires actual replay and expires after edits", async ({page}) => {
  let paidRequests = 0;
  await page.route("**/api/combat-designer/ai/**", async (route) => {
    if (route.request().method() === "POST") paidRequests += 1;
    await route.fulfill({status: 200, contentType: "application/json", body: "null"});
  });
  const characterId = "char_office_006";
  const current = await (await page.request.get(`/api/combat-designer/characters/${characterId}`)).json();
  const kit = {
    schema_version: "combat-skillkit/2.0", character_id: characterId,
    display_name: "合成机制测试", source_world: "fixture", source_fingerprint: "fixture",
    design_version: "integrity-test", execution_backend: "generic",
    combat_identity: {element: "frost", combat_profession: "guard", team_role: "support"},
    skills: Object.fromEntries(["basic_attack", "passive", "e", "q", "support", "r"].map((slot) => [slot,
      slot === "r" ? {status: "NO_SKILL"} : {status: "DEFINED", name: `${slot}合成技能`, description: "合成辅助设计", input_type: "press", conditions: [], target: {}, effects: [], resource_rules: [], state_transitions: [], level_scaling: {}, modes: {}, source_details: {}}])),
    constellations: Array.from({length: 6}, (_, i) => ({id: `C${i + 1}`})),
    validation_metadata: {}, resources: [], states: [], team_synergy: {},
    mechanic_program: {
      schema_version: "generic_mechanic_program_v1", owner_actor_id: characterId,
      states: [{state_id: "ready", state_type: "qualification"}],
      rules: [{rule_id: "grant", event_type: "skill_used", actor_scope: "owner", conditions: [], operations: [{operation_id: "grant_ready", operation: "state_create", state_id: "ready", source_field: "event_id"}]}],
      feature_bindings: [{feature_id: "qualification_grant", rule_id: "grant", operation_ids: ["grant_ready"]}],
    },
  };
  // Obtain the current schema defaults through the real validation API.
  const normalized = await page.request.post("/api/combat-designer/evaluate", {data: {kit}});
  expect(normalized.ok(), await normalized.text()).toBeTruthy();
  const parsed = await normalized.json();
  expect(parsed.mechanism_verification.status).toBe("NOT_RUN");
  await page.route(`**/api/combat-designer/characters/${characterId}`, (route) => route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify({...current, kit: parsed.kit ?? kit})}));
  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  await page.getByRole("tab", {name: "设计评估"}).click();
  await page.getByRole("button", {name: "运行设计检查"}).click();
  await expect(page.getByTestId("mechanism-verification")).toContainText('"status": "NOT_RUN"');
  await expect(page.getByRole("button", {name: "预览正式写回差异"})).toBeDisabled();

  await page.getByRole("tab", {name: "配队推演"}).click();
  await page.getByLabel(/离散事件序列/).fill(JSON.stringify([{kind: "use_skill", actor_id: characterId, skill_id: "e", at_ms: 0, source_action_id: "e1"}]));
  await page.getByLabel("实验推演规则").fill(JSON.stringify({support_meter_cap: 100, expected_behaviors: [{expectation_id: "ready_exists", feature_id: "qualification_grant", kind: "state_exists", reference_id: "ready", expected_value: true}]}));
  await page.getByRole("button", {name: "运行确定性推演"}).click();
  await page.getByText("技术详情 · 完整机制轨迹").click();
  await expect(page.getByTestId("generic-mechanic-trace")).toContainText("rules_applied");
  await page.getByRole("tab", {name: "设计评估"}).click();
  await page.getByRole("button", {name: "运行设计检查"}).click();
  await expect(page.getByTestId("mechanism-verification")).toContainText('"status": "MECHANISM_VERIFIED"');
  await expect(page.getByTestId("mechanism-verification")).toContainText("机制覆盖：1 / 1");

  await page.getByRole("tab", {name: "技能编辑"}).click();
  await page.getByLabel("技能名称", {exact: true}).fill("修改后的技能");
  await page.getByRole("tab", {name: "设计评估"}).click();
  await page.getByRole("button", {name: "运行设计检查"}).click();
  await expect(page.getByTestId("mechanism-verification")).toContainText("MECHANISM_EVIDENCE_STALE");
  expect(paidRequests).toBe(0);
});

