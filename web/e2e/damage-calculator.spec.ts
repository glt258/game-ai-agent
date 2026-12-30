import {expect, test} from "@playwright/test";

const options = {
  schema_version: "web-damage-calculator-options/1.0",
  calculation_status: "EXPERIMENTAL_SIMULATION",
  formula_source: "experiments/combat_balance_sim/v0_4/formulas.py",
  formula_status: "EXPERIMENTAL_CANDIDATE",
  formulas: [
    {id: "additive-pools-v0.4.0", name: "加算伤害池 · V0.4 候选"},
    {id: "independent-pools-v0.4.0", name: "独立伤害池 · V0.4 候选"},
  ],
  defense_models: [{id: "hyperbolic-v0.4.0", name: "双曲线防御 · V0.4 候选"}],
  damage_kinds: [{
    id: "skill",
    name: "技能",
    critical_allowed: true,
    uses_defense: true,
    uses_resistance: true,
  }],
  attributes: [{id: "frost", name: "凝霜"}],
  confirmed_skill_values: [{
    character_id: "char_office_006",
    character_name: "真昼",
    skill_slot: "basic_attack",
    skill_name: "拾音轻斩",
    parameter_id: "basic_attack_multiplier",
    parameter_label: "霜刃连斩每段伤害倍率",
    value: 48,
    level_values: [48, 55.2, 62.4],
    unit: "%ATK",
    design_status: "CANON_FINALIZED",
    runtime_validation_status: "GAPS_UNVERIFIED",
  }],
};

test("damage calculator reads finalized skill values and compares live scenarios", async ({page}) => {
  let compareCalls = 0;
  await page.route("**/api/calculator/options", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(options),
  }));
  await page.route("**/api/calculator/compare", async (route) => {
    compareCalls += 1;
    const request = route.request().postDataJSON();
    expect(request.scenario_a.skill_multiplier_percent).toBe(48);
    expect(request.scenario_b.skill_multiplier_percent).toBe(48);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema_version: "web-damage-calculator-result/1.0",
        calculation_status: "EXPERIMENTAL_SIMULATION",
        formula_id: request.formula_id,
        defense_model_id: request.defense_model_id,
        scenario_a: {
          non_critical_damage: 400,
          critical_damage: 800,
          expected_damage: 520,
          stages: {
            base_damage: 480,
            damage_bonus_multiplier: 1,
            defense_multiplier: 1,
            effective_defense: 0,
            resistance_multiplier: 1,
            effective_resistance: 0,
            expected_crit_multiplier: 1.3,
          },
        },
        scenario_b: {
          non_critical_damage: 440,
          critical_damage: 880,
          expected_damage: 572,
          stages: {
            base_damage: 528,
            damage_bonus_multiplier: 1,
            defense_multiplier: 1,
            effective_defense: 0,
            resistance_multiplier: 1,
            effective_resistance: 0,
            expected_crit_multiplier: 1.3,
          },
        },
        expected_damage_difference: 52,
        expected_damage_change_percent: 10,
      }),
    });
  });

  await page.goto("/calculator");
  await expect(page.getByRole("heading", {name: "战斗伤害计算器"})).toBeVisible();
  await expect(page.getByText("实验模拟 · 不是正式战斗规则")).toBeVisible();
  await page.getByLabel("方案 A读取已确认角色倍率").selectOption("char_office_006|basic_attack_multiplier");
  await page.getByLabel("方案 B读取已确认角色倍率").selectOption("char_office_006|basic_attack_multiplier");
  await page.getByLabel("方案 A攻击力").fill("1000");
  await page.getByLabel("方案 B攻击力").fill("1100");
  await page.getByLabel("防御参考值").fill("1000");

  await expect(page.getByText("520", {exact: true})).toBeVisible();
  await expect(page.getByText("+10.00%", {exact: true})).toBeVisible();
  expect(compareCalls).toBeGreaterThan(0);
  await page.getByLabel("方案 B暴击率 (%)").fill("110");
  await expect(page.getByRole("alert")).toHaveText("不能大于 100");
  await expect(page.getByText("+10.00%", {exact: true})).toHaveCount(0);

  await page.getByRole("button", {name: "重置参数"}).click();
  await expect(page.getByLabel("方案 A攻击力")).toHaveValue("");
});

test("calculator can retry options without discarding entered parameters", async ({page}) => {
  let offline = true;
  await page.route("**/api/calculator/options", (route) => offline ? route.abort() : route.fulfill({json: options}));
  await page.goto("/calculator");
  await page.getByLabel("方案 A攻击力").fill("1200");
  await expect(page.getByRole("button", {name: "重新读取计算参数"})).toBeVisible();
  offline = false;
  await page.getByRole("button", {name: "重新读取计算参数"}).click();
  await expect(page.getByLabel("方案 A攻击力")).toHaveValue("1200");
  await expect(page.getByLabel("伤害池公式")).toHaveValue(options.formulas[0].id);
});
