import {expect, test} from "@playwright/test";

const attributes = [
  ["kinetic", "动能"],
  ["heat", "灼热"],
  ["frost", "凝霜"],
  ["electromagnetic", "电磁"],
  ["sonic", "声振"],
  ["interference", "干涉"],
] as const;

const professionNames = [
  ["assault", "强袭"],
  ["breaker", "破势"],
  ["catalyst", "触媒"],
  ["coordinator", "协击"],
  ["amplifier", "增幅"],
  ["guard", "防护"],
] as const;

const reactions = attributes.flatMap(([firstId], firstIndex) =>
  attributes.slice(firstIndex + 1).map(([secondId]) => {
    const elements = [firstId, secondId];
    const isProposal = elements.includes("kinetic") && elements.includes("sonic");
    return {
      id: isProposal ? "kinetic-sonic" : "generic-" + elements.slice().sort().join("-"),
      name: isProposal ? "震裂" : "通用联动",
      elements,
      design_status: "EXPERIMENTAL_FIXTURE",
      concept_status: isProposal
        ? "USER_PROVIDED_EXPERIMENT_CONCEPT"
        : "SHARED_GENERIC_EXPERIMENTAL_ASSIGNMENT",
      prototype_summary: isProposal ? "额外失衡" : "无独立反应设计",
      experiment_summary: "自动化界面测试合成夹具，不代表正式玩法。",
      proposal: isProposal
        ? {
          name: "震裂",
          design_direction: "额外削韧",
          consumption: "完整消费动能与声振有效附着。",
          candidate_effect: "增加一次候选失衡进程。",
          boundaries: "仅主目标；当前没有正式数值。",
        }
        : null,
    };
  }),
);

const guide = {
  schema_version: "web-combat-design-guide/0.1",
  catalog_schema_version: "along-street-combat-design/1.0.0",
  reaction_summary: {
    confirmed_rule_count: 0,
    experiment_record_count: reactions.length,
    proposal_status: "DESIGN_PROPOSAL",
    experiment_status: "EXPERIMENTAL_FIXTURE",
    approval_status: "PENDING_HUMAN_REVIEW",
    common_trigger_condition: "需要两种有效异属性附着。",
    formal_numeric_status: "待定",
  },
  attributes: attributes.map(([id, name]) => ({
    id,
    name,
    design_status: "CONFIRMED_DESIGN",
    confirmed_scope: "name_and_stable_id",
    mechanic_status: "EXPERIMENTAL_FIXTURE",
    mechanic_scope: "自动化界面测试合成夹具。",
  })),
  professions: professionNames.map(([id, name]) => ({
    id,
    name,
    design_status: "CONFIRMED_DESIGN",
    confirmed_scope: "taxonomy_name_and_stable_id",
    proposal_status: "DESIGN_PROPOSAL",
    proposal_review_status: "PENDING_HUMAN_REVIEW",
    proposal_v1_1_status: "DESIGN_PROPOSAL",
    proposal_v1_1_review_status: "PENDING_HUMAN_REVIEW",
    core_action_verbs: ["行动"],
    player_pursuit: "定位提案文本。",
    basic_mechanic_name: "基本机制",
    basic_mechanic_definition: "职责提案文本。",
    complete_loop: "提案循环。",
    design_limits: ["机制待评审。"],
  })),
  reactions,
};

test("reaction matrix opens a proposal and distinguishes an unassigned pair", async ({page}) => {
  await page.route("**/api/combat-designer/design-guide", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(guide),
    }),
  );

  await page.goto("/reactions");

  await expect(page.getByRole("heading", {name: "属性反应速查"})).toBeVisible();
  await expect(page.getByRole("heading", {name: "六职业定位与基本职责"})).toBeVisible();
  await expect(page.getByTestId("reaction-cell-kinetic-sonic")).toHaveText("震裂");

  await page.getByTestId("reaction-cell-electromagnetic-heat").click();
  await expect(page.getByRole("heading", {name: "暂无独立反应提案"})).toBeVisible();
  await expect(page.getByText("没有独立反应设计", {exact: true})).toBeVisible();
  await page.getByText("状态与来源", {exact: true}).click();
  await expect(page.getByText("正式反应规则数：0。", {exact: true})).toBeVisible();
  await page.setViewportSize({width: 390, height: 844});
  const picked = page.getByTestId("reaction-cell-kinetic-sonic");
  await picked.click();
  await expect(page.locator("#reaction-detail-title")).toBeInViewport();
  await page.getByRole("button", {name: "返回组合矩阵"}).click();
  await expect(picked).toBeFocused();
  await expect(picked).toBeInViewport();
});
