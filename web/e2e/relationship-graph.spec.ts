import {expect, test, type Page} from "@playwright/test";

const factionIds = ["faction_001", "faction_007"] as const;
const characterIds = ["char_office_001", "char_office_002", "char_launch_002"] as const;

function relationship(
  source: string,
  target: string,
  targetType: "character" | "faction",
  relationType: string,
  description: string | null = null,
  status: string | null = null,
) {
  return {
    source_entity_id: source,
    target_entity_id: target,
    target_entity_type: targetType,
    target_name: target,
    relation_type: relationType,
    direction: "outgoing",
    status,
    description,
    available: true,
  };
}

function characterDetail(
  id: string,
  name: string,
  factionId: string | null,
  socialConnections: Array<{type: string; target_character_id: string | null; description: string}>,
  relationships: ReturnType<typeof relationship>[],
) {
  return {
    schema_version: "web-canon-entity/0.1",
    entity_id: id,
    entity_type: "character",
    name,
    aliases: [],
    summary: name + "的人物介绍。",
    tags: [],
    visibility: "public",
    source_fingerprint: "a".repeat(64),
    sections: {
      faction: null,
      lore: null,
      character: {
        display_name: name,
        aliases: [],
        occupation: "协理人",
        faction_id: factionId,
        first_impression: name + "的人物介绍。",
        combat_role: null,
        public_reputation: null,
        tags: [],
        profile: {
          name: {display_name: name, aliases: []},
          basic_profile: {occupation: "协理人"},
          identity: {faction_id: factionId, roles: []},
          life: {social_connections: socialConnections},
          gameplay: {playable: true, rarity: null, release_status: "launch"},
        },
      },
      project: null,
      case: null,
      incident: null,
      story: null,
    },
    relationships,
    provenance: [{source_type: "character_registry", references: []}],
  };
}

function factionDetail(id: string, name: string, relationships: ReturnType<typeof relationship>[]) {
  return {
    schema_version: "web-canon-entity/0.1",
    entity_id: id,
    entity_type: "faction",
    name,
    aliases: [],
    summary: name + "的组织资料。",
    tags: [],
    visibility: "public",
    source_fingerprint: "b".repeat(64),
    sections: {
      faction: {
        display_name: name,
        aliases: [],
        faction_type: "事务所",
        status: "active",
        core_function: {description: name + "的组织职责。"},
        public_identity: {description: null},
        public_reputation: {description: null},
        member_profile: {typical_roles: [], recruitment_description: null, culture: null},
        tags: [],
      },
      lore: null,
      character: null,
      project: null,
      case: null,
      incident: null,
      story: null,
    },
    relationships,
    provenance: [{source_type: "faction_registry", references: []}],
  };
}

const details = new Map<string, ReturnType<typeof characterDetail> | ReturnType<typeof factionDetail>>([
  ["char_office_001", characterDetail(
    "char_office_001",
    "塞维琳",
    "faction_007",
    [
      {type: "所长与日常管理关系", target_character_id: "char_office_002", description: "塞维琳信任西洛，也会听取不同意见。"},
      {type: "家庭关系", target_character_id: null, description: "与家人保持普通家庭联系。"},
    ],
    [relationship("char_office_001", "faction_007", "faction", "member_of")],
  )],
  ["char_office_002", characterDetail("char_office_002", "西洛", "faction_007", [], [relationship("char_office_002", "faction_007", "faction", "member_of")])],
  ["char_launch_002", characterDetail("char_launch_002", "孤立角色", null, [], [])],
  ["faction_001", factionDetail("faction_001", "临洲市协理人联合会", [relationship("faction_001", "faction_007", "faction", "relationship", "双方保持行业协作。", "cooperative")])],
  ["faction_007", factionDetail("faction_007", "城市协理事务所", [])],
]);

const summaries = [
  ...characterIds.map((id) => ({
    entity_id: id,
    entity_type: "character",
    name: details.get(id)!.name,
    aliases: [],
    summary: details.get(id)!.summary,
    tags: [],
    relation_count: details.get(id)!.relationships.length,
    visibility: "public",
    playable: true,
    rarity: null,
  })),
  ...factionIds.map((id) => ({
    entity_id: id,
    entity_type: "faction",
    name: details.get(id)!.name,
    aliases: [],
    summary: details.get(id)!.summary,
    tags: [],
    relation_count: details.get(id)!.relationships.length,
    visibility: "public",
    playable: null,
    rarity: null,
  })),
];

async function mockCanon(page: Page) {
  await page.route(/\/api\/canon\/entities(?:\/[^?]*)?(?:\?.*)?$/, async (route) => {
    const url = new URL(route.request().url());
    const entityId = url.pathname.split("/").at(-1);
    if (entityId && details.has(entityId)) {
      await route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(details.get(entityId))});
      return;
    }
    const type = url.searchParams.get("type");
    const query = url.searchParams.get("q");
    const entities = summaries.filter((summary) =>
      (!type || summary.entity_type === type) && (!query || summary.name.includes(query)),
    );
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        schema_version: "web-canon-entity-list/0.1",
        entities,
        entity_types: ["character", "faction"],
        total: entities.length,
      }),
    });
  });
}

test("graph preserves direction, organization edges, and unbound relationship status", async ({page}) => {
  await mockCanon(page);
  await page.goto("/relationships?character_id=char_office_001");

  await expect(page.getByRole("heading", {name: "角色关系图谱"})).toBeVisible();
  await expect(page.getByTestId("relationship-node-char_office_001")).toBeVisible();
  await expect(page.getByTestId("relationship-node-char_office_002")).toBeVisible();
  await expect(page.getByTestId("relationship-node-char_launch_002")).toHaveCount(0);
  await expect(page.locator('[data-edge-source="char_office_001"][data-edge-target="char_office_002"]')).toHaveCount(2);
  await expect(page.locator('[data-edge-source="char_office_002"][data-edge-target="char_office_001"]')).toHaveCount(0);
  await expect(page.getByText("未绑定具体角色", {exact: true})).toBeVisible();

  await page.getByRole("button", {name: "全局关系图"}).click();
  await expect(page.getByTestId("relationship-node-char_launch_002")).toBeVisible();
  await page.getByTestId("relationship-edge-hit-relationship-0").click();
  const relationDetails = page.getByRole("region", {name: "关系详情"});
  await expect(relationDetails).toContainText("塞维琳 → 西洛（单向记录）");
  await expect(relationDetails).toContainText("状态字段未提供");
  await expect(relationDetails).toContainText("塞维琳信任西洛，也会听取不同意见。");

  await page.getByLabel("按关系类型筛选").selectOption("organization");
  await expect(page.locator('[data-edge-source="faction_001"][data-edge-target="faction_007"]')).toHaveCount(2);
  await page.getByLabel("按关系类型筛选").selectOption("core");
  await page.getByLabel("按组织筛选").selectOption("faction_007");
  await expect(page.getByTestId("relationship-node-char_office_001")).toBeVisible();
  await expect(page.getByTestId("relationship-node-char_launch_002")).toHaveCount(0);
});

test("search locates an isolated character and archive navigation is bidirectional", async ({page}) => {
  await mockCanon(page);
  await page.goto("/relationships");
  await page.getByLabel("搜索角色").fill("孤立角色");
  await page.getByRole("button", {name: "定位"}).click();
  await expect(page.getByTestId("relationship-node-char_launch_002")).toBeVisible();
  await expect(page.getByLabel("人物详情")).toContainText("暂无指向当前公开角色或组织的关系记录。");
  await expect(page.getByRole("link", {name: "打开角色图鉴"})).toHaveAttribute("href", "/archive/char_launch_002");

  await page.goto("/archive/char_launch_002");
  const graphLink = page.getByRole("link", {name: "查看人物关系"});
  await expect(graphLink).toHaveAttribute("href", "/relationships?character_id=char_launch_002");
  await graphLink.click();
  await expect(page).toHaveURL(/\/relationships\?character_id=char_launch_002/);
  await expect(page.getByRole("button", {name: "单角色视图"})).toHaveAttribute("aria-pressed", "true");

  const zoomOutput = page.getByLabel("当前缩放比例");
  const initialZoom = await zoomOutput.textContent();
  await page.getByRole("button", {name: "放大图谱"}).click();
  await expect(zoomOutput).not.toHaveText(initialZoom ?? "");
  await page.getByRole("button", {name: "重置布局"}).click();
});

test("canvas supports node dragging, panning, zoom, and fit controls", async ({page}) => {
  await mockCanon(page);
  await page.goto("/relationships");
  const node = page.getByTestId("relationship-node-char_office_001");
  await expect(node).toBeVisible();
  const originalPosition = await node.getAttribute("transform");
  const nodeBox = await node.boundingBox();
  expect(nodeBox).not.toBeNull();
  if (!nodeBox) return;

  await page.mouse.move(nodeBox.x + nodeBox.width / 2, nodeBox.y + nodeBox.height / 2);
  await page.mouse.down();
  await page.mouse.move(nodeBox.x + nodeBox.width / 2 + 28, nodeBox.y + nodeBox.height / 2 + 20, {steps: 4});
  await page.mouse.up();
  await expect(node).not.toHaveAttribute("transform", originalPosition ?? "");

  const transform = page.getByTestId("relationship-graph-transform");
  const beforePan = await transform.getAttribute("transform");
  const canvasBox = await page.getByTestId("relationship-graph-canvas").boundingBox();
  expect(canvasBox).not.toBeNull();
  if (!canvasBox) return;
  await page.mouse.move(canvasBox.x + 12, canvasBox.y + 12);
  await page.mouse.down();
  await page.mouse.move(canvasBox.x + 38, canvasBox.y + 34, {steps: 3});
  await page.mouse.up();
  await expect(transform).not.toHaveAttribute("transform", beforePan ?? "");

  const zoom = page.getByLabel("当前缩放比例");
  const beforeZoom = await zoom.textContent();
  await page.getByRole("button", {name: "放大图谱"}).click();
  await expect(zoom).not.toHaveText(beforeZoom ?? "");
  await page.getByRole("button", {name: "适配画布"}).click();
  await page.getByRole("button", {name: "重置布局"}).click();
  await expect(node).toHaveAttribute("transform", originalPosition ?? "");
});

test("the narrow graph clears stale search messages and links directly to the selected details", async ({page}) => {
  await mockCanon(page);
  await page.setViewportSize({width: 390, height: 820});
  await page.goto("/relationships");
  const search = page.getByLabel("搜索角色", {exact: true});
  await search.fill("不存在的记录");
  await search.press("Enter");
  const warning = page.getByText(/没有匹配的角色/);
  await expect(warning).toBeVisible();
  await search.fill("孤立角色");
  await expect(warning).toHaveCount(0);
  await search.press("Enter");
  await page.getByRole("button", {name: /查看孤立角色详情/}).click();
  const panel = page.getByLabel("节点与关系详情");
  await expect(panel).toBeFocused();
  await expect(panel).toBeInViewport();

  const canvas = page.getByTestId("relationship-graph-canvas");
  await canvas.hover();
  const scroll = await page.evaluate(() => window.scrollY);
  const scale = await canvas.getAttribute("data-zoom");
  await page.mouse.wheel(0, 180);
  await expect(canvas).not.toHaveAttribute("data-zoom", scale ?? "");
  expect(await page.evaluate(() => window.scrollY)).toBe(scroll);
});

test("archive keeps healthy records after a failed detail and restores filters after a round trip", async ({page}) => {
  await mockCanon(page);
  await page.route("**/api/canon/entities/char_office_001", (route) => route.abort(), {times: 1});
  await page.goto("/archive");
  await expect(page.locator("main").getByRole("alert")).toContainText("1 份档案读取失败");
  await expect(page.locator('main a[href^="/archive/"]')).toHaveCount(2);
  await page.getByRole("button", {name: "重试"}).click();
  await expect(page.locator('main a[href^="/archive/"]')).toHaveCount(3);
  const input = page.getByLabel("按名称搜索角色");
  await input.fill("孤立");
  await page.getByLabel("按组织筛选").selectOption({label: "待确认"});
  await page.getByRole("link", {name: /查看角色详情：孤立角色/}).click();
  await page.getByRole("link", {name: /返回角色图鉴/}).click();
  await expect(input).toHaveValue("孤立");
  await expect(page.getByLabel("按组织筛选").locator("option:checked")).toHaveText("待确认");
  await page.getByRole("button", {name: "清除筛选"}).click();
  await expect(page.locator('main a[href^="/archive/"]')).toHaveCount(3);
});

test("canon returns to the submitted search and ignores a delayed response after clearing", async ({page}) => {
  await mockCanon(page);
  await page.goto("/canon");
  const input = page.getByLabel("搜索世界观资料");
  const type = page.getByLabel("筛选世界观资料类型");
  await type.selectOption("character");
  await input.fill("孤立");
  await input.press("Enter");
  await expect(page.locator(".canon-card")).toHaveCount(1);
  await page.getByRole("link", {name: /孤立角色/}).click();
  await page.getByRole("link", {name: /返回世界观资料/}).click();
  await expect(input).toHaveValue("孤立");
  await expect(type).toHaveValue("character");

  let finish!: () => void;
  const release = new Promise<void>((resolve) => { finish = resolve; });
  const delayed = "**/api/canon/entities?q=delayed*";
  await page.route(delayed, async (route) => {
    await release;
    await route.fallback();
  });
  const requested = page.waitForRequest(delayed);
  await input.fill("delayed");
  await input.press("Enter");
  await requested;
  const finished = page.waitForResponse(delayed);
  await page.getByRole("button", {name: "清除条件"}).click();
  await expect(page.locator(".canon-card")).toHaveCount(5);
  finish();
  await (await finished).finished();
  await expect(input).toHaveValue("");
  await expect(page.locator(".canon-card")).toHaveCount(5);
});
