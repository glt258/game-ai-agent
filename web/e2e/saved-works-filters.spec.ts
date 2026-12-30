import {expect, test, type Page} from "@playwright/test";
import type {CombatAuthoringDraftListItem, SavedCharacterDraftProposalSummary} from "../lib/api/types";

const savedAt = "2026-12-18T03:30:00.000Z";
const proposals: SavedCharacterDraftProposalSummary[] = [
  {
    proposal_id: "work-new-miro",
    name: "Miro 夜班",
    review_state: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    revision: 1,
    created_at: savedAt,
    updated_at: savedAt,
    mode: "NEW_CHARACTER",
    target_character_id: null,
  },
  {
    proposal_id: "work-existing",
    name: "沿河信使",
    review_state: "VALIDATED",
    canon_status: "PASSED",
    revision: 3,
    created_at: savedAt,
    updated_at: savedAt,
    mode: "EXISTING_CHARACTER_EDIT",
    target_character_id: "character-courier",
  },
];
const combatDraft: CombatAuthoringDraftListItem = {
  schema_version: "combat-authoring-draft-list-item/1.0",
  draft_id: "combat-radio",
  character_id: "character-miro",
  revision: 2,
  created_at: savedAt,
  updated_at: savedAt,
  run_id: null,
  character_name: "Miro 夜班",
  display_name: "深夜电台改版",
  r_status: "UNKNOWN",
  skill_names: {},
};

async function mockWorkLists(page: Page, includeWorks: boolean) {
  await page.route("**/api/saved-characters", (route) => route.fulfill({json: {
    schema_version: "web-saved-character-list/0.1", total: 0, characters: [],
  }}));
  await page.route("**/api/characters/proposals", (route) => route.fulfill({json: {
    schema_version: "web-character-draft-proposal-list/0.1",
    total: includeWorks ? proposals.length : 0,
    proposals: includeWorks ? proposals : [],
  }}));
  await page.route("**/api/combat-designer/drafts", (route) => route.fulfill({json: {
    schema_version: "combat-skillkit-drafts/2.0", drafts: [], authoring_drafts: includeWorks ? [combatDraft] : [],
  }}));
}

test("My Works combines name search with type filtering and restores the full list on reset", async ({page}) => {
  await mockWorkLists(page, true);
  await page.goto("/saved-characters");
  const entries = page.getByTestId("my-work-entry");
  const search = page.getByRole("searchbox", {name: "角色名或作品名"});
  const workType = page.getByRole("combobox", {name: "作品类型"});
  await expect(entries).toHaveCount(3);

  await search.fill("  MIRO 夜班 ");
  await expect(entries).toHaveCount(2);
  await workType.selectOption("combat-authoring");
  await expect(entries).toHaveCount(1);
  await expect(page.getByText("找到 1 件，共 3 件作品")).toBeVisible();

  await page.reload();
  await expect(search).toHaveValue("  MIRO 夜班 ");
  await expect(workType).toHaveValue("combat-authoring");
  await expect(entries).toHaveCount(1);

  await search.fill("电台改版");
  await expect(entries.getByRole("link", {name: "继续编辑战斗创作 · 深夜电台改版"})).toHaveAttribute(
    "href", "/skills?character_id=character-miro&draft_id=combat-radio",
  );
  await workType.selectOption("edit-proposal");
  await expect(page.getByRole("heading", {name: "没有匹配的作品"})).toBeVisible();

  await page.getByRole("button", {name: "清除筛选"}).click();
  await expect(search).toBeFocused();
  await expect(search).toBeEmpty();
  await expect(workType).toHaveValue("all");
  await expect(entries).toHaveCount(3);
  await expect(page.getByRole("link", {name: "继续编辑角色修改 · 沿河信使"})).toHaveAttribute("href", "/studio?proposal=work-existing");
  await expect(page.getByRole("link", {name: "继续编辑新角色 · Miro 夜班"})).toHaveAttribute("href", "/studio?proposal=work-new-miro");
});

test("My Works links an empty library to the authoring workspaces", async ({page}) => {
  await mockWorkLists(page, false);
  await page.goto("/saved-characters");
  await expect(page.getByRole("heading", {name: "还没有已保存的作品"})).toBeVisible();
  await expect(page.getByRole("link", {name: "去角色设计"})).toHaveAttribute("href", "/studio");
  await expect(page.getByRole("link", {name: "去技能设计"})).toHaveAttribute("href", "/skills");
});

test("My Works can retry a failed list request", async ({page}) => {
  await mockWorkLists(page, true);
  let listAvailable = false;
  await page.route("**/api/saved-characters", (route) => listAvailable ? route.fallback() : route.fulfill({
    status: 503,
    json: {error: {code: "UNAVAILABLE", message: "作品列表暂时不可用。", stage: "test", retryable: true}},
  }));
  await page.goto("/saved-characters");
  const loadError = page.getByTestId("my-works-page").getByRole("alert");
  await expect(loadError).toContainText("作品列表读取失败");
  await expect(loadError).toContainText("角色方案");
  await expect(page.getByTestId("my-work-entry")).toHaveCount(3);

  listAvailable = true;
  await page.getByRole("button", {name: "重试", exact: true}).click();
  await expect(page.getByTestId("my-work-entry")).toHaveCount(3);
  await expect(loadError).toHaveCount(0);
});
