import {expect, test, type Page} from "@playwright/test";
import {readFile} from "node:fs/promises";
import {resolve} from "node:path";

const characterId = "synthetic_character_001";
const fingerprint = "a".repeat(64);

const profile = {
  name: {display_name: "合成巡查员", aliases: ["夜班记录员"]},
  basic_profile: {occupation: "社区巡查员", gender: "女性", workplace_or_school: "临洲东岸服务站"},
  identity: {faction_id: "faction_synthetic", roles: ["观察者"]},
  character_hook: {first_impression: "她先核对每扇门，再记下每个人的称呼。"},
  personality: {surface_traits: ["克制", "耐心"]},
  life: {current_concerns: "夜间联络网络是否可靠。"},
  narrative: {core_theme: "把微小的求助变成行动。"},
  ability: {rule: "没有超自然能力。"},
  gameplay: {playable: false},
};

const canonSummary = {
  entity_id: characterId,
  entity_type: "character",
  name: "合成巡查员",
  aliases: [],
  summary: "用于 PDF 导出的合成 NPC。",
  tags: [],
  relation_count: 0,
  visibility: "public",
  playable: false,
  rarity: null,
};

const canonDetail = {
  schema_version: "web-canon-entity/0.1",
  entity_id: characterId,
  entity_type: "character",
  name: "合成巡查员",
  aliases: [],
  summary: "用于 PDF 导出的合成 NPC。",
  tags: [],
  visibility: "public",
  source_fingerprint: fingerprint,
  sections: {character: {profile}},
  relationships: [],
  provenance: [],
};

function exportSources(hasCombat: boolean) {
  const formal = {available: true, label: "正式 Canon", source_fingerprint: fingerprint, reason: null};
  return {
    schema_version: "web-pdf-export-sources/0.1",
    character_id: characterId,
    display_name: "合成巡查员",
    character: {
      formal,
      drafts: hasCombat ? [{
        draft_id: "synthetic-profile-draft-4",
        revision: 4,
        updated_at: "2026-10-31T02:00:00Z",
        name: "合成巡查员",
        available: true,
        reason: null,
      }] : [],
    },
    combat: {
      formal: hasCombat ? formal : {available: false, label: "正式 Canon", reason: "该 NPC 没有正式战斗设计。"},
      drafts: [],
      authoring_drafts: [],
      reason: hasCombat ? null : "该 NPC 没有战斗技能资料；人物设定仍可单独导出。",
    },
  };
}

const health = {
  status: "ok",
  service: "game-ai-agent-web",
  api_version: "0.1.0",
  character_generation_available: true,
};

const llmSettings = {
  schema_version: "web-llm-provider-settings/0.1",
  configuration_source: "unconfigured",
  configuration_status: "needs_configuration",
  credential_source: "missing",
  provider: null,
  model: null,
  base_url: null,
  api_key_configured: false,
  api_key_masked: null,
  error_code: null,
  providers: [],
};

async function routeStudioApis(page: Page, hasCombat: boolean) {
  const pdfRequests: unknown[] = [];
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path === "/api/system/readiness") return route.fulfill({json: {
      status: "ready", ready: true, service_instance_id: "synthetic-instance",
      project_fingerprint: "a".repeat(64), database_fingerprint: "b".repeat(64),
      database_configured_path: "C:\\studio\\studio.db",
      database_opened_path: "C:\\studio\\studio.db",
      database_file_identity: "f4589764:00300000001c7853",
      database_schema_version: 11, database_readable: true,
      database_source_mode: "explicit", diagnostic_id: null,
    }});
    if (path === "/api/system/health") return route.fulfill({json: health});
    if (path === "/api/settings/llm") return route.fulfill({json: llmSettings});
    if (path === "/api/characters/proposals") return route.fulfill({json: {schema_version: "web-character-draft-proposal-list/0.1", proposals: [], total: 0}});
    if (path === "/api/canon/entities") return route.fulfill({json: {schema_version: "web-canon-entity-list/0.1", entities: [canonSummary], entity_types: ["character"], total: 1}});
    if (path === `/api/canon/entities/${characterId}`) return route.fulfill({json: canonDetail});
    if (path === `/api/pdf-export/characters/${characterId}/sources`) return route.fulfill({json: exportSources(hasCombat)});
    if (path === "/api/combat-designer/characters") return route.fulfill({json: {
      schema_version: "combat-designer-roster/2.0",
      characters: [{
        character_id: characterId,
        display_name: "合成巡查员",
        combat_identity: {element: "sonic", combat_profession: "coordinator", team_role: "support"},
      }],
    }});
    if (path === "/api/combat-designer/drafts") return route.fulfill({json: {schema_version: "combat-skillkit-drafts/2.0", drafts: []}});
    if (path === `/api/combat-designer/characters/${characterId}`) {
      return route.fulfill({json: {
        schema_version: "combat-designer-character/2.0",
        character_id: characterId,
        display_name: "合成巡查员",
        source_fingerprint: fingerprint,
        character_context: {},
        kit: {
          schema_version: "combat-skillkit/2.0",
          character_id: characterId,
          display_name: "合成巡查员",
          design_version: "synthetic-1",
          source_world: "local_canon",
          source_fingerprint: fingerprint,
          combat_identity: {element: "sonic", combat_profession: "coordinator", team_role: "support"},
          skills: Object.fromEntries(["basic_attack", "passive", "e", "q", "support", "r"].map((slot) => [slot, {status: "UNRESOLVED", name: null, description: "", effects: [], conditions: [], resource_rules: [], state_transitions: [], modes: {}, level_scaling: {}}])),
          resources: [], states: [], triggers: [], timelines: [], level_scaling: {}, constellations: [],
          validation_metadata: {},
        },
      }});
    }
    if (path.endsWith("/ai/generation-runs/latest")) return route.fulfill({json: null});
    if (path === "/api/pdf-export" && request.method() === "POST") {
      pdfRequests.push(request.postDataJSON());
      const merged = Boolean((request.postDataJSON() as {include_combat?: boolean}).include_combat);
      const filename = merged
        ? "合成巡查员_人物设定与战斗技能_4草稿_Canon.pdf"
        : "合成巡查员_人物设定_Canon.pdf";
      const samplePath = merged
        ? resolve(process.cwd(), "..", "output", "pdf", "character_and_combat_samples", "合成巡查员_人物设定与战斗技能_4草稿_Canon.pdf")
        : resolve(process.cwd(), "..", "output", "pdf", "character_and_combat_samples", "合成巡查员_人物设定_Canon.pdf");
      const bytes = await readFile(samplePath);
      return route.fulfill({
        status: 200,
        contentType: "application/pdf",
        headers: {"Content-Disposition": `attachment; filename="role-design.pdf"; filename*=UTF-8''${encodeURIComponent(filename)}`},
        body: bytes,
      });
    }
    return route.fulfill({status: 404, contentType: "application/json", body: JSON.stringify({error: {code: "TEST_API_NOT_STUBBED", message: "Synthetic browser test route", retryable: false, details: {}}})});
  });
  return pdfRequests;
}

test("the PDF dialog keeps focus through a retry and returns it on Escape", async ({page}) => {
  const requests = await routeStudioApis(page, false);
  let available = false;
  await page.route("**/api/pdf-export/characters/*/sources", (route) => available ? route.fallback() : route.fulfill({
    status: 503, json: {error: {code: "TEMPORARY", message: "版本读取失败", retryable: true, details: {}}},
  }));
  await page.setViewportSize({width: 390, height: 844});
  await page.goto(`/studio?canon_character=${characterId}`);
  await page.locator("summary").filter({hasText: "更多操作"}).click();
  const trigger = page.getByRole("button", {name: "导出 PDF"});
  await trigger.click();
  const dialog = page.getByRole("dialog", {name: "导出 PDF"});
  await expect(dialog.getByRole("button", {name: "关闭"})).toBeFocused();
  const retry = dialog.getByRole("button", {name: "重新读取版本"});
  await expect(retry).toBeVisible();
  available = true;
  await retry.click();
  await expect(dialog.getByRole("checkbox", {name: "人物设定"})).toBeChecked();
  await expect(dialog.getByRole("button", {name: "关闭"})).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
  expect(requests).toHaveLength(0);
});

test("Studio exports a synthetic NPC profile as a real browser download", async ({page}) => {
  const pdfRequests = await routeStudioApis(page, false);
  await page.goto("/studio");
  await page.getByRole("button", {name: "合成巡查员"}).click();
  await page.locator("summary").filter({hasText: "更多操作"}).click();
  await page.getByRole("button", {name: "导出 PDF"}).click();
  await expect(page.getByRole("dialog", {name: "导出 PDF"})).toBeVisible();
  await expect(page.getByText("该 NPC 没有正式战斗设计。")).toBeVisible();
  await expect(page.getByRole("checkbox", {name: "人物设定"})).toBeChecked();
  await expect(page.getByRole("checkbox", {name: "战斗技能"})).not.toBeChecked();

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", {name: "生成并下载 PDF"}).click();
  const download = await downloadPromise;

  expect(download.suggestedFilename()).toBe("合成巡查员_人物设定_Canon.pdf");
  expect(pdfRequests).toEqual([{
    character_id: characterId,
    include_character: true,
    include_combat: false,
    character_source: "CANON",
    character_draft_id: null,
    combat_source: null,
    combat_draft_id: null,
  }]);
});

test("Combat Designer can combine sources and downloads one merged PDF", async ({page}) => {
  const pdfRequests = await routeStudioApis(page, true);
  await page.goto(`/skills?character_id=${characterId}`);
  await page.locator("summary").filter({hasText: "更多操作"}).click();
  await expect(page.getByRole("button", {name: "导出 PDF"})).toBeVisible();
  await page.getByRole("button", {name: "导出 PDF"}).click();
  await expect(page.getByRole("dialog", {name: "导出 PDF"})).toBeVisible();
  await expect(page.getByRole("checkbox", {name: "战斗技能"})).toBeChecked();
  await page.getByRole("checkbox", {name: "人物设定"}).check();

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", {name: "生成并下载 PDF"}).click();
  const download = await downloadPromise;

  expect(download.suggestedFilename()).toBe("合成巡查员_人物设定与战斗技能_4草稿_Canon.pdf");
  expect(pdfRequests[0]).toMatchObject({
    character_id: characterId,
    include_character: true,
    include_combat: true,
    character_source: "DRAFT",
    character_draft_id: "synthetic-profile-draft-4",
    combat_source: "CANON",
  });
});
