import {expect, test, type Page} from "@playwright/test";

const npcId = "char_e2e_npc_001";
const proposalId = "proposal-e2e-character-edit";
const syntheticCanonWeapon = {
  name: "合成伙伴",
  form: "一只可折叠的异常生命伙伴。",
  category: "角色绑定的异常生命",
  operation: "与角色协同完成近身攻击。",
  combat_expression: "展开肢体后连续扑击。",
  special_properties: "只使用该记录确认的体型变化。",
  character_connection: "体现角色谨慎观察后再主动协作。",
  limitations: "不生成额外技能规则或数值。",
  design_status: "CONFIRMED",
};

interface FixtureEditContext {
  target_character_id: string;
  target_name: string;
  source_fingerprint: string;
  formal_update?: {
    status: "PENDING" | "APPLIED" | "FAILED";
    attempt_id: string;
    source_fingerprint_before: string;
    source_fingerprint_after: string | null;
    patch_digest: string;
    updated_fields: string[];
    canon_status: "NOT_RUN" | "PASSED" | "WARNING";
    error_code: string | null;
    updated_at: string;
  } | null;
  accepted_changes: Record<string, unknown>;
  proposal_only_changes: Record<string, unknown>;
  ai_history: Array<{
    proposal_id: string;
    request: string;
    scope: string[];
    suggested_changes: Record<string, unknown>;
    proposal_only_changes: Record<string, unknown>;
    field_decisions: Record<string, "PENDING" | "ACCEPTED" | "REJECTED">;
    decision: "PENDING" | "ACCEPTED" | "REJECTED";
    created_at: string;
  }>;
  revision_history: unknown[];
}

interface FixtureProposal {
  draft_id: string;
  mode: "NEW_CHARACTER" | "EXISTING_CHARACTER_EDIT";
  review_status: "REVIEW_REQUIRED" | "VALIDATED" | "REJECTED";
  canon_status: "NOT_RUN" | "PASSED" | "WARNING" | "FAILED";
  name: string | null;
  playable: boolean | null;
  rarity: "A" | "S" | null;
  edit_context: FixtureEditContext | null;
  [key: string]: unknown;
}

interface FixtureRecord {
  schema_version: "web-character-draft-proposal-record/0.1";
  proposal_id: string;
  review_state: "REVIEW_REQUIRED" | "VALIDATED" | "REJECTED";
  canon_status: FixtureProposal["canon_status"];
  revision: number;
  created_at: string;
  updated_at: string;
  generation: unknown;
  proposal: FixtureProposal;
  validation: unknown;
}

function acceptedChanges(record: FixtureRecord | null): Record<string, unknown> {
  return record?.proposal.edit_context?.accepted_changes ?? {};
}

function setPath(target: Record<string, unknown>, path: string, value: unknown) {
  const [section, field] = path.split(".");
  const sectionValue = target[section];
  if (sectionValue && typeof sectionValue === "object") {
    (sectionValue as Record<string, unknown>)[field] = value;
  }
}

function makeCanonDetail(weaponDesign?: typeof syntheticCanonWeapon) {
  return {
    schema_version: "web-canon-entity/0.1",
    entity_id: npcId,
    entity_type: "character",
    name: "小槐",
    aliases: [],
    summary: "合成测试 NPC",
    tags: ["NPC"],
    relation_count: 1,
    visibility: "public",
    playable: false,
    rarity: null,
    source_fingerprint: "a".repeat(64),
    sections: {
      faction: null,
      lore: null,
      character: {
        display_name: "小槐",
        aliases: [],
        occupation: "社区巡查员",
        faction_id: null,
        first_impression: "做事细致",
        combat_role: null,
        public_reputation: null,
        tags: ["NPC"],
        profile: {
          name: {display_name: "小槐", aliases: []},
          basic_profile: {legal_age_status: "adult", gender: "女性", occupation: "社区巡查员", workplace_or_school: "临洲市"},
          identity: {faction_id: null, roles: ["NPC"], responsibilities: ["巡查街区"]},
          character_hook: {first_impression: "做事细致", memorable_contrast: "怕麻烦却总会留下帮忙"},
          personality: {surface_traits: ["谨慎"], underlying_traits: ["热心"], values: ["守信"], contradictions: [], dislikes: [], habits: ["记录细节"]},
          life: {
            current_concerns: ["社区安全"],
            routine: ["傍晚巡查"],
            hobbies: ["修理旧物"],
            social_connections: [{type: "邻里", target_character_id: "char_e2e_neighbor_001", description: "会互相照看社区公告栏。"}],
          },
          narrative: {core_theme: "日常互助", personal_conflict: "不善于求助", relationship_to_main_conflict: "偶尔提供线索", story_entry_points: ["社区巡查"], growth_direction: "学会分担"},
          ability: {status: "none", rule: null, trigger: null, limitation: null, everyday_uses: [], professional_uses: [], risks: []},
          gameplay: {playable: false, rarity: null, release_status: "npc_only"},
          ...(weaponDesign ? {weapon_design: weaponDesign} : {}),
          agent_profile: {knowledge_style: "基于亲历", speech_style: "简洁", communication_habits: [], default_information_behavior: "只分享亲自确认的信息"},
          social_identity: {public_reputation: null, professional_reputation: null},
        },
      },
      project: null,
      case: null,
      incident: null,
      story: null,
    },
    relationships: [],
    provenance: [{source_type: "e2e_fixture", references: []}],
  };
}

function makeGeneratedProposal(payload: {brief: string}, generationNumber: number) {
  const isEdit = payload.brief.includes(`角色稳定 ID：${npcId}`);
  const isPlayable = !isEdit && payload.brief.includes("可玩角色");
  return {
    schema_version: "web-character-generation-proposal/0.1",
    status: "review_required",
    request: payload,
    proposal: {
      draft_id: `synthetic-proposal-${generationNumber}`,
      proposal_version: "character_draft_proposal_v1",
      mode: "NEW_CHARACTER",
      generation_status: "GENERATED_DRAFT",
      review_status: "REVIEW_REQUIRED",
      canon_status: "NOT_RUN",
      edit_context: null,
      frozen_name: null,
      name: isEdit ? "小槐" : isPlayable ? "新签名媒介测试角色" : "新巡河志愿者",
      legal_age_status: "unknown",
      gender: null,
      playable: isEdit ? null : isPlayable,
      rarity: isPlayable ? "S" : null,
      faction_id: null,
      combat_role_profile: {primary_role: null, secondary_roles: []},
      occupation: isEdit ? "社区巡查员" : "巡河志愿者",
      social_role: null,
      design_pitch: "以清楚表达帮助团队协作",
      personality: ["稳健", "幽默"],
      background: null,
      story_hook: null,
      ability_concept: null,
      knowledge_scope: null,
      relationship_ideas: [],
      visual_direction: null,
      weapon_design: isPlayable ? {
        name: "合成新武器",
        form: "一件用于浏览器回归的原创战斗媒介。",
        category: "测试专用自由类别",
        operation: "由角色主动使用并完成可读动作。",
        combat_expression: "以连续动作体现角色的输出定位。",
        special_properties: "只包含此测试字段中的明确性质。",
        character_connection: "呼应合成角色的创作要求。",
        limitations: "不增加额外世界规则或技能数值。",
        design_status: "UNREVIEWED",
      } : null,
      missing_fields: [],
      optional_missing_fields: [],
      field_issues: [],
      unmapped_fields: {},
      normalized_fields: [],
      new_design_fields: [],
    },
    plan: null,
    validators: [],
    model_invocations: [],
    usage_summary: {},
    pipeline: [],
    audit: {},
  };
}

function installApiFixtures(page: Page, options: {
  editSuggestionFailure?: boolean;
  draftSaveDelayMs?: number;
  longSuggestion?: boolean;
  canonicalWeapon?: boolean;
} = {}) {
  const canonDetail = makeCanonDetail(options.canonicalWeapon ? syntheticCanonWeapon : undefined);
  let savedRecord: FixtureRecord | null = null;
  let generationCount = 0;
  let proposalCreateCount = 0;
  let formalUpdateCount = 0;
  let canonWrites = 0;
  let savedCharacterCalls = 0;
  let editSuggestionCount = 0;
  const unexpectedRequests: string[] = [];

  const summary = () => savedRecord ? [{
    proposal_id: savedRecord.proposal_id,
    name: savedRecord.proposal.edit_context?.target_name ?? savedRecord.proposal.name,
    review_state: savedRecord.review_state,
    canon_status: savedRecord.canon_status,
    revision: savedRecord.revision,
    created_at: savedRecord.created_at,
    updated_at: savedRecord.updated_at,
    mode: savedRecord.proposal.mode,
    target_character_id: savedRecord.proposal.edit_context?.target_character_id ?? null,
  }] : [];

  void page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    let status = 200;
    let body: unknown = {};

    if (path.startsWith("/api/canon/") && method !== "GET") canonWrites += 1;
    if (path.startsWith("/api/saved-characters")) savedCharacterCalls += 1;

    if (path === "/api/system/readiness" && method === "GET") {
      body = {
        status: "ready", ready: true, service_instance_id: "e2e-instance",
        project_fingerprint: "a".repeat(64), database_fingerprint: "b".repeat(64),
        database_configured_path: "C:\\studio\\studio.db",
        database_opened_path: "C:\\studio\\studio.db",
        database_file_identity: "f4589764:00300000001c7853",
        database_schema_version: 11, database_readable: true,
        database_source_mode: "explicit", diagnostic_id: null,
      };
    } else if (path === "/api/system/health" && method === "GET") {
      body = {status: "ok", service: "character-designer-e2e", api_version: "test", character_generation_available: true};
    } else if (path === "/api/settings/llm" && method === "GET") {
      body = {
        schema_version: "web-llm-provider-settings/0.1",
        configuration_source: "environment",
        configuration_status: "ready",
        provider: "deepseek",
        model: "fixture-character-model",
        base_url: null,
        api_key_configured: true,
        api_key_masked: null,
        credential_source: "environment",
        error_code: null,
        providers: [],
      };
    } else if (path === "/api/canon/entities" && method === "GET") {
      body = {
        schema_version: "web-canon-entity-list/0.1",
        entities: [{
          entity_id: npcId,
          entity_type: "character",
          name: "小槐",
          aliases: [],
          summary: "合成测试 NPC",
          tags: ["NPC"],
          relation_count: 1,
          visibility: "public",
          playable: false,
          rarity: null,
        }],
        entity_types: ["character"],
        total: 1,
      };
    } else if (path === `/api/canon/entities/${npcId}` && method === "GET") {
      body = canonDetail;
    } else if (path === "/api/characters/proposals" && method === "GET") {
      body = {schema_version: "web-character-draft-proposal-list/0.1", proposals: summary(), total: summary().length};
    } else if (path === "/api/characters/proposals" && method === "POST") {
      proposalCreateCount += 1;
      const payload = request.postDataJSON() as {generation?: unknown; proposal: FixtureProposal};
      savedRecord = {
        schema_version: "web-character-draft-proposal-record/0.1",
        proposal_id: proposalId,
        review_state: payload.proposal.review_status,
        canon_status: payload.proposal.canon_status,
        revision: 1,
        created_at: "2026-10-30T00:00:00Z",
        updated_at: "2026-10-30T00:00:00Z",
        generation: payload.generation ?? null,
        proposal: payload.proposal,
        validation: null,
      };
      body = savedRecord;
    } else if (path === `/api/characters/proposals/${proposalId}` && method === "GET" && savedRecord) {
      body = savedRecord;
    } else if (path === `/api/characters/proposals/${proposalId}` && method === "PUT" && savedRecord) {
      if (options.draftSaveDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.draftSaveDelayMs));
      }
      const payload = request.postDataJSON() as {proposal: FixtureProposal};
      savedRecord = {
        ...savedRecord,
        revision: savedRecord.revision + 1,
        updated_at: "2026-10-30T00:01:00Z",
        review_state: payload.proposal.review_status,
        canon_status: payload.proposal.canon_status,
        proposal: payload.proposal,
      };
      body = savedRecord;
    } else if (path === `/api/characters/proposals/${proposalId}/edit-suggestions/jobs` && method === "POST" && savedRecord) {
      const payload = request.postDataJSON() as {expected_revision: number; request: string; fields: string[]};
      if (payload.expected_revision !== savedRecord.revision) {
        status = 409;
        body = {error: {code: "CHARACTER_PROPOSAL_CONFLICT", message: "The fixture draft revision changed.", stage: "e2e", retryable: false, details: {}, audit: null}};
      } else {
        editSuggestionCount += 1;
        status = 202;
        body = {
          schema_version: "web-live-job/0.2",
          job_id: "e2e-edit-job-001",
          kind: "character_edit_suggestion",
          status: "PENDING",
          provider: "deepseek",
          model: "deepseek-flash",
          poll_after_ms: 250,
        };
        if (!options.editSuggestionFailure) {
          const suggestedChanges: Record<string, unknown> = {};
          const proposalOnlyChanges: Record<string, unknown> = {};
          const fieldDecisions: Record<string, "PENDING"> = {};
          if (payload.fields.includes("design_pitch")) {
            suggestedChanges["character_hook.first_impression"] = "以清楚表达帮助团队协作";
            fieldDecisions["character_hook.first_impression"] = "PENDING";
          }
          if (payload.fields.includes("personality")) {
            suggestedChanges["personality.surface_traits"] = ["稳健", "幽默"];
            fieldDecisions["personality.surface_traits"] = "PENDING";
          }
          if (payload.fields.includes("weapon_design")) {
            suggestedChanges.weapon_design = {
              name: "不速之客",
              form: "一只平时很小、战斗时能伸展攻击部位的异常生命。",
              category: "角色绑定的异常生命",
              operation: "与角色协同近身移动和连续扑击。",
              combat_expression: "异常生命抛起敌人后由角色接续攻击。",
              special_properties: "只能使用用户明确确认的体型变化与攻击部位伸展。",
              character_connection: "顽皮而可靠，呼应角色亲切俏皮且行动力强的性格。",
              limitations: "不得推导额外能力规则或技能数值。",
            };
            fieldDecisions.weapon_design = "PENDING";
          }
          if (payload.fields.includes("background")) {
            const backgroundParagraphs = [
              "小槐从不习惯把求助说出口。她会先把每个人遇到的问题记下来，再逐项寻找能由邻里共同完成的办法。",
              "一次连续数周的社区巡查，让她发现记录本既能留下线索，也能提醒她不必独自承担所有责任。她开始练习把任务交给愿意帮忙的人，并认真听完对方提出的不同做法。",
              "她的改变并不突然。每次主动开口都很短，却让公告栏、巡查路线和邻里之间的互助逐渐连接起来。",
            ];
            proposalOnlyChanges.background = options.longSuggestion
              ? Array.from({length: 20}, (_, index) => `${index + 1}. ${backgroundParagraphs[index % backgroundParagraphs.length]}`).join("\n\n")
              : backgroundParagraphs.join("\n\n");
            fieldDecisions.background = "PENDING";
          }
          if (payload.fields.includes("relationship_ideas")) {
            proposalOnlyChanges.relationship_ideas = [
              "她可以和负责夜间巡查的邻居轮流检查公告栏，也可以把一条待核实的线索交给熟悉街区的人补充。两人各自保留判断空间，在下一次巡查时交换确认结果。",
            ];
            fieldDecisions.relationship_ideas = "PENDING";
          }
          const context = savedRecord.proposal.edit_context;
          savedRecord = {
            ...savedRecord,
            revision: savedRecord.revision + 1,
            updated_at: "2026-10-30T00:01:30Z",
            proposal: {
              ...savedRecord.proposal,
              edit_context: context ? {
                ...context,
                ai_history: [...context.ai_history, {
                  proposal_id: "fake-edit-suggestion-001",
                  request: payload.request,
                  scope: payload.fields,
                  suggested_changes: suggestedChanges,
                  proposal_only_changes: proposalOnlyChanges,
                  field_decisions: fieldDecisions,
                  decision: "PENDING",
                  created_at: "2026-10-30T00:01:30Z",
                }],
              } : null,
            },
          };
        }
      }
    } else if (path === "/api/characters/generate/jobs/e2e-edit-job-001" && method === "GET" && savedRecord) {
      body = options.editSuggestionFailure ? {
        schema_version: "web-live-job/0.2",
        job_id: "e2e-edit-job-001",
        kind: "character_edit_suggestion",
        status: "FAILED",
        provider: "deepseek",
        model: "deepseek-flash",
        elapsed_ms: 10,
        result: null,
        error: {
          code: "CHARACTER_EDIT_OUTPUT_TRUNCATED",
          message: "AI 输出未完成，可能超过长度限制。请减少修改范围后重试。",
          stage: "existing_character_edit",
          retryable: false,
          details: {failure_category: "truncated", field_paths: ["personality"], response_contract: "character_edit_proposal_v1", finish_reason: "length"},
          audit: null,
        },
      } : {
        schema_version: "web-live-job/0.2",
        job_id: "e2e-edit-job-001",
        kind: "character_edit_suggestion",
        status: "SUCCEEDED",
        provider: "deepseek",
        model: "deepseek-flash",
        elapsed_ms: 10,
        result: savedRecord,
        error: null,
      };
    } else if (path === `/api/characters/proposals/${proposalId}/update-canon` && method === "POST" && savedRecord) {
      formalUpdateCount += 1;
      const payload = request.postDataJSON() as {expected_revision: number; confirmation: string};
      if (payload.expected_revision !== savedRecord.revision || payload.confirmation !== "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE") {
        status = 409;
        body = {error: {code: "CHARACTER_PROPOSAL_CONFLICT", message: "The fixture update precondition failed.", stage: "e2e", retryable: false, details: {}, audit: null}};
      } else {
        const context = savedRecord.proposal.edit_context;
        const changes = context?.accepted_changes ?? {};
        const profile = canonDetail.sections.character?.profile as unknown as Record<string, unknown>;
        Object.entries(changes).forEach(([field, value]) => setPath(profile, field, value));
        const updatedFields = Object.keys(changes);
        canonDetail.source_fingerprint = "b".repeat(64);
        savedRecord = {
          ...savedRecord,
          review_state: "VALIDATED",
          canon_status: "PASSED",
          revision: savedRecord.revision + 1,
          updated_at: "2026-10-30T00:02:00Z",
          proposal: {
            ...savedRecord.proposal,
            review_status: "VALIDATED",
            canon_status: "PASSED",
            edit_context: context ? {
              ...context,
              source_fingerprint: canonDetail.source_fingerprint,
              accepted_changes: {},
              formal_update: {
                status: "APPLIED",
                attempt_id: "e2e-update-attempt-001",
                source_fingerprint_before: context.source_fingerprint,
                source_fingerprint_after: canonDetail.source_fingerprint,
                patch_digest: "c".repeat(64),
                updated_fields: updatedFields,
                canon_status: "PASSED",
                error_code: null,
                updated_at: "2026-10-30T00:02:00Z",
              },
            } : null,
          },
        };
        body = savedRecord;
      }
    } else if (path === "/api/characters/generate" && method === "POST") {
      generationCount += 1;
      body = makeGeneratedProposal(request.postDataJSON() as {brief: string}, generationCount);
    } else if (path === "/api/characters/proposals" || path.startsWith("/api/characters/proposals/")) {
      status = 404;
      body = {error: {code: "E2E_FIXTURE_NOT_FOUND", message: "No matching proposal fixture.", stage: "e2e", retryable: false, details: {}, audit: null}};
      unexpectedRequests.push(`${method} ${path}`);
    } else {
      status = 404;
      body = {error: {code: "E2E_FIXTURE_NOT_FOUND", message: "No matching API fixture.", stage: "e2e", retryable: false, details: {}, audit: null}};
      unexpectedRequests.push(`${method} ${path}`);
    }

    await route.fulfill({status, contentType: "application/json", body: JSON.stringify(body)});
  });

  return {
    get savedRecord() { return savedRecord; },
    get generationCount() { return generationCount; },
    get proposalCreateCount() { return proposalCreateCount; },
    get formalUpdateCount() { return formalUpdateCount; },
    get canonWrites() { return canonWrites; },
    get savedCharacterCalls() { return savedCharacterCalls; },
    get editSuggestionCount() { return editSuggestionCount; },
    unexpectedRequests,
  };
}

test("new NPC proposals can be edited and saved without a rarity value", async ({page}) => {
  const api = installApiFixtures(page);
  await page.goto("/studio");
  await expect(page.getByRole("complementary", {name: "角色导航"})).toBeVisible();
  await expect(page.getByRole("region", {name: "新角色设计"})).toBeVisible();
  await expect(page.getByRole("navigation", {name: "人物档案分类"})).toHaveCount(0);
  await page.getByLabel("描述你想设计的角色").fill("设计一个无需稀有度的社区巡河 NPC。");
  await page.getByRole("button", {name: "生成角色提案"}).click();

  await expect(page.getByRole("heading", {name: "新巡河志愿者"})).toBeVisible();
  await expect(page.getByText("稀有度（可选）")).toBeVisible();
  await expect(page.getByText("NPC 可不填写；未确定不影响设计草稿保存。")).toBeVisible();
  await expect(page.getByText("已保存到本机", {exact: true})).toBeVisible();
  await expect.poll(() => api.savedRecord?.revision).toBe(1);
  expect(api.savedRecord?.proposal.playable).toBe(false);
  expect(api.savedRecord?.proposal.rarity).toBeNull();
  await page.getByRole("button", {name: "编辑草稿"}).click();
  await page.getByLabel("职业").fill("巡河志愿者（记录沿河隐患）");
  const nextBrief = "试试另一种人物目标，但先保留这版职业。";
  await page.getByLabel("描述你想设计的角色").fill(nextBrief);
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("未保存修改");
    await dialog.dismiss();
  });
  await page.getByRole("navigation", {name: "Studio 工作区"}).getByRole("link", {name: "模型设置"}).click();
  await expect(page.getByLabel("职业")).toHaveValue("巡河志愿者（记录沿河隐患）");
  await page.getByRole("button", {name: "保存修改", exact: true}).click();
  await expect.poll(() => api.savedRecord?.revision).toBe(2);
  await expect(page.getByLabel("描述你想设计的角色")).toHaveValue(nextBrief);
  expect(api.savedRecord?.proposal.occupation).toBe("巡河志愿者（记录沿河隐患）");
  expect(api.savedRecord?.proposal.rarity).toBeNull();
  expect(api.generationCount).toBe(1);
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(0);
  expect(api.savedCharacterCalls).toBe(0);
  expect(api.unexpectedRequests).toEqual([]);
});

test("new playable-character proposals show an unreviewed signature weapon", async ({page}) => {
  const api = installApiFixtures(page);
  await page.goto("/studio");
  await page.getByLabel("描述你想设计的角色").fill("设计一个可玩角色，并提出原创签名武器。 ");
  await page.getByRole("button", {name: "生成角色提案"}).click();

  await expect(page.getByRole("heading", {name: "新签名媒介测试角色"})).toBeVisible();
  const profile = page.getByRole("main", {name: "人物档案工作区"});
  await profile.getByRole("button", {name: "武器设定"}).click();
  await expect(profile).toContainText("武器设定提案");
  await expect(profile).toContainText("待审核");
  await expect(profile).toContainText("合成新武器");
  await expect(page.getByText("已保存到本机", {exact: true})).toBeVisible();

  await expect.poll(() => api.savedRecord?.revision).toBe(1);
  expect(api.savedRecord?.proposal.playable).toBe(true);
  expect(api.savedRecord?.proposal.rarity).toBe("S");
  expect(api.savedRecord?.proposal.weapon_design).toMatchObject({
    name: "合成新武器",
    design_status: "UNREVIEWED",
  });
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(0);
  expect(api.unexpectedRequests).toEqual([]);
});

test("a role selection survives reload and keeps edit instructions separate from new character input", async ({page}) => {
  const api = installApiFixtures(page);
  await page.setViewportSize({width: 390, height: 844});
  await page.goto("/studio");
  const create = page.getByLabel("描述你想设计的角色");
  const edit = page.getByLabel("描述你希望如何修改");
  await create.fill("新角色的个人目标");
  await page.getByRole("button", {name: /小槐/}).click();
  await expect(edit).toBeEmpty();
  await expect(page.locator(".workbench-main h1")).toBeInViewport();
  expect(new URL(page.url()).searchParams.get("canon_character")).toBe(npcId);
  await edit.fill("只改当前角色的经历");
  await page.reload();
  await expect(edit).toHaveValue("只改当前角色的经历");
  await page.goBack();
  await expect(create).toHaveValue("新角色的个人目标");
  await page.goForward();
  await expect(edit).toHaveValue("只改当前角色的经历");
  page.once("dialog", (dialog) => dialog.dismiss());
  await page.locator(".role-create-button").click();
  await expect(edit).toHaveValue("只改当前角色的经历");
  page.once("dialog", (dialog) => dialog.accept());
  await page.locator(".role-create-button").click();
  await expect(create).toBeEmpty();
  await expect(create).toBeFocused();
  await page.goBack();
  await expect(edit).toHaveValue("只改当前角色的经历");
  expect(api.canonWrites).toBe(0);
});

test("existing-character AI failures show safe diagnostics and keep the saved draft", async ({page}) => {
  const api = installApiFixtures(page, {editSuggestionFailure: true});
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect.poll(() => api.savedRecord?.revision).toBe(1);

  await page.getByLabel("描述你希望如何修改").fill("只调整核心性格。");
  await page.getByRole("button", {name: "生成修改提案"}).click();
  const assistantError = page.locator(".assistant-error[role='alert']");
  await expect(assistantError).toContainText("AI 输出未完成");
  await expect(page.locator("[data-ai-review-heading]:focus")).toHaveCount(0);
  await assistantError.getByText("查看错误类别与字段").click();
  await expect(assistantError).toContainText("类别：输出未完成");
  await expect(assistantError).toContainText("字段：核心性格");

  expect(api.savedRecord?.revision).toBe(1);
  expect(api.savedRecord?.proposal.edit_context?.accepted_changes).toEqual({});
  expect(api.savedRecord?.proposal.edit_context?.ai_history).toEqual([]);
  expect(api.unexpectedRequests).toEqual([]);
});

test("AI review navigation focuses the current character comparison after a lower keyboard action", async ({page}) => {
  const api = installApiFixtures(page, {longSuggestion: true});
  await page.setViewportSize({width: 1440, height: 780});
  await page.emulateMedia({reducedMotion: "reduce"});
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect.poll(() => api.savedRecord?.revision).toBe(1);
  await page.getByLabel("描述你希望如何修改").fill("保留人物身份，修改性格和长篇经历，生成供审核的建议。 ");
  await page.getByRole("checkbox", {name: /背景补充提案/}).check();
  const generate = page.getByRole("button", {name: "生成修改提案", exact: true});
  await generate.evaluate((node) => node.scrollIntoView({block: "end"}));
  await generate.focus();
  await generate.press("Enter");
  const review = page.getByRole("region", {name: "AI 修改提案审阅", exact: true});
  const heading = review.getByRole("heading", {name: "审阅人物设定修改", exact: true});
  await expect(heading).toBeFocused();
  await expect(heading).toBeInViewport({ratio: 1});
  await expect(review.getByRole("heading", {name: "当前内容", exact: true})).toBeInViewport({ratio: 1});
  await expect(review.getByRole("heading", {name: "AI 建议", exact: true})).toBeInViewport({ratio: 1});
  await page.screenshot({path: `${test.info().outputDir}/character-review-viewport.png`});
  expect(api.savedRecord?.proposal.edit_context?.accepted_changes).toEqual({});
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(0);
  expect(api.unexpectedRequests).toEqual([]);
});

test("weapon AI proposals render named fields and apply to the shared character draft", async ({page}) => {
  const api = installApiFixtures(page);
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect.poll(() => api.proposalCreateCount).toBe(1);

  await page.getByLabel("描述你希望如何修改").fill("为她设计能体现俏皮协作风格的异常伙伴。 ");
  await page.getByRole("checkbox", {name: /武器设定/}).check();
  await page.getByRole("button", {name: "生成修改提案"}).click();

  const review = page.locator(".proposal-review-main");
  await expect(review).toBeVisible();
  await review.getByRole("button", {name: /武器设定/}).click();
  await expect(review.getByRole("heading", {name: "武器设定"})).toBeVisible();
  await expect(review).toContainText("武器名称");
  await expect(review).toContainText("战斗表现");
  await expect(review).toContainText("不速之客");
  await expect(review).not.toContainText("[object Object]");
  await review.getByRole("button", {name: "应用到草稿"}).click();

  await expect.poll(() => api.savedRecord?.revision).toBe(3);
  expect(acceptedChanges(api.savedRecord).weapon_design).toMatchObject({name: "不速之客"});
  const profile = page.getByRole("main", {name: "人物档案工作区"});
  await profile.getByRole("button", {name: "武器设定"}).click();
  await expect(profile).toContainText("不速之客");
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(0);
  expect(api.unexpectedRequests).toEqual([]);
});

test("manual weapon edits save into the same draft and restore after reload", async ({page}) => {
  const api = installApiFixtures(page, {canonicalWeapon: true});
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "武器设定"}).click();

  const profile = page.getByRole("main", {name: "人物档案工作区"});
  await expect(profile).toContainText("合成伙伴");
  await page.getByRole("button", {name: "调整"}).click();
  await expect(page.getByLabel("武器名称")).toHaveValue("合成伙伴");
  await page.getByLabel("武器名称").fill("合成的新伙伴");
  await page.getByLabel("类别（自由描述）").fill("可重新设计的异常生命");
  await page.getByRole("button", {name: "保存武器草稿"}).click();

  await expect.poll(() => api.savedRecord?.revision).toBe(2);
  expect(acceptedChanges(api.savedRecord).weapon_design).toMatchObject({
    name: "合成的新伙伴",
    category: "可重新设计的异常生命",
  });
  expect(acceptedChanges(api.savedRecord).weapon_design).not.toHaveProperty("design_status");
  await expect(profile).toContainText("合成的新伙伴");

  await page.reload();
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await page.getByRole("button", {name: "武器设定"}).click();
  await expect(profile).toContainText("编辑草稿 · 尚未正式确认");
  await expect(profile).toContainText("合成的新伙伴");
  expect(api.proposalCreateCount).toBe(1);
  expect(api.formalUpdateCount).toBe(0);
  expect(api.unexpectedRequests).toEqual([]);
});

test("editing a profile field creates the shared draft and the AI entry reuses it", async ({page}) => {
  const api = installApiFixtures(page);
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "经历与背景"}).click();
  await page.locator(".profile-field").filter({has: page.getByText("个人冲突", {exact: true})}).getByRole("button", {name: "调整"}).click();
  await expect(page.getByLabel("个人冲突")).toBeVisible();
  await expect.poll(() => api.proposalCreateCount).toBe(1);

  const proposalId = api.savedRecord?.proposal_id;
  await page.getByLabel("个人冲突").fill("她开始把社区巡查任务分给愿意帮忙的邻居。 ");
  await page.getByRole("button", {name: "保存此项"}).click();
  await expect.poll(() => api.savedRecord?.revision).toBe(2);

  await page.getByRole("button", {name: "修改已有角色"}).click();
  expect(api.proposalCreateCount).toBe(1);
  expect(api.savedRecord?.proposal_id).toBe(proposalId);
  expect(api.savedRecord?.proposal.edit_context?.target_character_id).toBe(npcId);
  expect(acceptedChanges(api.savedRecord)["narrative.personal_conflict"]).toContain("愿意帮忙的邻居");
  expect(api.unexpectedRequests).toEqual([]);
});

test("a selected character field can be directly saved, canceled, and restored after reload", async ({page}) => {
  const api = installApiFixtures(page);
  await page.goto(`/studio?canon_character=${encodeURIComponent(npcId)}`);
  await expect(page.getByRole("heading", {name: "小槐"})).toBeVisible();

  await page.getByRole("button", {name: "调整"}).first().click();
  const profile = page.getByRole("main", {name: "人物档案工作区"});
  const nameField = profile.getByLabel("姓名");
  await expect(nameField).toHaveValue("小槐");
  await nameField.fill("取消后不应保留");
  await page.getByRole("button", {name: "取消"}).click();
  await expect(nameField).toHaveCount(0);
  await expect(profile.locator(".profile-field").first()).toContainText("小槐");
  expect(api.savedRecord?.revision).toBe(1);
  expect(acceptedChanges(api.savedRecord)).toEqual({});

  await page.getByRole("button", {name: "调整"}).first().click();
  await expect(nameField).toHaveValue("小槐");
  await nameField.fill("小槐·手动修改");
  await page.getByRole("button", {name: "保存此项"}).click();
  await expect.poll(() => api.savedRecord?.revision).toBe(2);
  await expect(profile.locator(".profile-field-draft").first()).toContainText("小槐·手动修改");
  expect(acceptedChanges(api.savedRecord)["name.display_name"]).toBe("小槐·手动修改");

  await page.reload();
  await expect(page.getByRole("heading", {name: "小槐"})).toBeVisible();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect(profile.locator(".profile-field-draft").first()).toContainText("小槐·手动修改");
  expect(api.proposalCreateCount).toBe(1);
  expect(api.savedRecord?.proposal.edit_context?.target_character_id).toBe(npcId);
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(0);
  expect(api.unexpectedRequests).toEqual([]);
});

test("saving a profile field locks editing without losing the text being saved", async ({page}) => {
  const api = installApiFixtures(page, {draftSaveDelayMs: 500});
  const unsavedConflict = "她先把问题写进巡查本，再逐渐学会邀请邻居一起分担。";
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect.poll(() => api.proposalCreateCount).toBe(1);

  await page.getByRole("button", {name: "经历与背景"}).click();
  await page.locator(".profile-field").filter({has: page.getByText("个人冲突", {exact: true})}).getByRole("button", {name: "调整"}).click();
  const conflictField = page.getByLabel("个人冲突");
  await conflictField.fill(unsavedConflict);
  await page.getByRole("button", {name: "保存此项"}).click();
  await expect(conflictField).toBeDisabled();
  await expect.poll(() => api.savedRecord?.revision).toBe(2);
  await expect(conflictField).toHaveCount(0);
  await expect(page.locator(".profile-field-draft").filter({hasText: unsavedConflict})).toBeVisible();
  expect(acceptedChanges(api.savedRecord)["narrative.personal_conflict"]).toBe(unsavedConflict);
  expect(api.unexpectedRequests).toEqual([]);
});

test("existing NPC edits retain stable identity, save and restore patches, and apply a scoped fake AI suggestion", async ({page}) => {
  const api = installApiFixtures(page);
  const longConflict = "小槐不习惯向邻居求助。她担心自己的困难会增加别人的负担，所以总是先把问题记录下来，再独自寻找解决办法；最近她开始练习在巡查结束后主动分配工作。";
  await page.setViewportSize({width: 1440, height: 1000});
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByLabel("搜索人物").fill("小槐");
  await expect(page.getByRole("button", {name: /小槐/})).toBeVisible();
  await page.getByRole("button", {name: /小槐/}).click();
  await expect(page.getByRole("heading", {name: "小槐"})).toBeVisible();
  await expect(page.getByText("NPC 的稀有度为可选信息；未填写不会影响档案完整度。")).toBeVisible();
  await expect(page.getByRole("complementary", {name: "AI 创作助手"})).toBeVisible();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect.poll(() => api.proposalCreateCount).toBe(1);
  await expect(page.getByRole("button", {name: "编辑此角色"})).toHaveCount(0);
  await expect(page.getByText("当前编辑的是关联草稿")).toBeVisible();
  expect(api.savedRecord?.proposal.edit_context?.target_character_id).toBe(npcId);
  expect(api.savedRecord?.proposal.edit_context?.source_fingerprint).toBe("a".repeat(64));

  await page.getByRole("button", {name: "经历与背景"}).click();
  await page.locator(".profile-field").filter({has: page.getByText("个人冲突", {exact: true})}).getByRole("button", {name: "调整"}).click();
  await page.getByLabel("个人冲突").fill(longConflict);
  await page.getByRole("button", {name: "保存此项"}).click();
  await expect.poll(() => api.savedRecord?.revision).toBe(2);
  expect(acceptedChanges(api.savedRecord)["narrative.personal_conflict"]).toBe(longConflict);

  await page.reload();
  await page.getByRole("button", {name: /已保存草稿/}).click();
  await page.getByRole("button", {name: /小槐.*角色修改草稿/}).click();
  await expect(page.getByText("当前编辑的是关联草稿")).toBeVisible();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  expect(api.proposalCreateCount).toBe(1);
  await page.getByRole("button", {name: "人物设定"}).click();
  await expect(page.locator(".profile-field").filter({hasText: "外在性格"})).toContainText("谨慎");
  await expect(page.locator(".profile-field").filter({hasText: "内在特质"})).toContainText("热心");
  await page.getByRole("button", {name: "经历与背景"}).click();
  await expect(page.getByText(longConflict)).toBeVisible();

  await page.getByLabel("描述你希望如何修改").fill("只调整核心性格，保留其他正式设定。");
  await page.getByRole("button", {name: "生成修改提案"}).click();
  const review = page.locator(".proposal-review-main");
  await expect(review).toBeVisible();
  await expect(review).toContainText("当前内容");
  await expect(review).toContainText("AI 建议");
  await expect(review).toContainText("以清楚表达帮助团队协作");
  await expect.poll(() => review.evaluate((element) => element.getBoundingClientRect().width)).toBeGreaterThan(850);
  expect(await page.locator(".proposal-review-prose").first().evaluate((element) => Number.parseFloat(getComputedStyle(element).fontSize))).toBeGreaterThanOrEqual(15);
  expect(await page.locator(".workbench-grid").evaluate((element) => element.classList.contains("assistant-collapsed"))).toBe(true);
  await page.screenshot({path: "test-results/character-designer-after-basic-review.png", fullPage: false});
  await page.getByRole("button", {name: /核心性格/}).click();
  await expect(review).toContainText("稳健");
  await page.getByRole("button", {name: /人物定位/}).click();
  await page.getByRole("button", {name: "应用到草稿"}).click();
  const profile = page.getByRole("main", {name: "人物档案工作区"});
  await expect(profile.locator(".profile-field").filter({hasText: "一句话人物定位"})).toContainText("以清楚表达帮助团队协作");
  await expect.poll(() => api.savedRecord?.revision).toBe(4);
  expect(acceptedChanges(api.savedRecord)["narrative.personal_conflict"]).toBe(longConflict);
  expect(acceptedChanges(api.savedRecord)["character_hook.first_impression"]).toBe("以清楚表达帮助团队协作");
  expect(Object.keys(acceptedChanges(api.savedRecord))).toEqual([
    "narrative.personal_conflict",
    "character_hook.first_impression",
  ]);

  await page.reload();
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect(page.getByRole("main", {name: "人物档案工作区"}).locator(".profile-field").filter({hasText: "一句话人物定位"}))
    .toContainText("以清楚表达帮助团队协作");
  expect(api.proposalCreateCount).toBe(1);
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(0);

  await page.getByRole("button", {name: "确认并更新角色"}).click();
  await expect.poll(() => api.formalUpdateCount).toBe(1);
  await expect.poll(() => api.savedRecord?.proposal.edit_context?.formal_update?.status).toBe("APPLIED");
  await expect(profile.locator(".profile-field").filter({hasText: "一句话人物定位"})).toContainText("以清楚表达帮助团队协作");
  expect(api.savedRecord?.proposal.edit_context?.target_character_id).toBe(npcId);
  expect(api.savedRecord?.proposal.edit_context?.source_fingerprint).toBe("b".repeat(64));
  expect(acceptedChanges(api.savedRecord)).toEqual({});

  await page.getByRole("button", {name: "人物设定"}).click();
  await expect(page.locator(".profile-field").filter({hasText: "外在性格"})).toContainText("谨慎");
  await expect(page.locator(".profile-field").filter({hasText: "内在特质"})).toContainText("热心");
  await page.getByRole("button", {name: "经历与背景"}).click();
  await expect(page.getByText(longConflict)).toBeVisible();
  await page.getByRole("button", {name: "人物关系"}).click();
  await expect(page.getByText("会互相照看社区公告栏。")).toBeVisible();

  await page.reload();
  await page.getByRole("button", {name: /已保存草稿/}).click();
  await page.getByRole("button", {name: /小槐.*角色修改草稿/}).click();
  await expect(page.getByText("当前编辑的是关联草稿")).toBeVisible();
  await expect(page.getByRole("button", {name: "确认并更新角色"})).toBeDisabled();
  await page.getByRole("button", {name: "审核确认"}).click();
  await expect(page.getByText("正式角色已更新")).toBeVisible();

  await page.setViewportSize({width: 390, height: 844});
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await expect(page.getByRole("button", {name: /AI 助手/})).toBeVisible();
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(1);
  expect(api.savedCharacterCalls).toBe(0);
  expect(api.generationCount).toBe(0);
  expect(api.editSuggestionCount).toBe(1);
  expect(api.unexpectedRequests).toEqual([]);
});

test("long multi-field AI suggestions use a wide comparison and focused reading view", async ({page}) => {
  const api = installApiFixtures(page);
  await page.setViewportSize({width: 1440, height: 1000});
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect.poll(() => api.proposalCreateCount).toBe(1);

  await page.getByLabel("描述你希望如何修改").fill("把她学习求助的经历写得更完整，并提出一条谨慎的邻里合作建议。");
  await page.getByRole("checkbox", {name: /背景补充提案/}).check();
  await page.getByRole("checkbox", {name: /关系提案/}).check();
  await page.getByRole("button", {name: "生成修改提案"}).click();

  const review = page.locator(".proposal-review-main");
  const longBackground = [
    "小槐从不习惯把求助说出口。她会先把每个人遇到的问题记下来，再逐项寻找能由邻里共同完成的办法。",
    "一次连续数周的社区巡查，让她发现记录本既能留下线索，也能提醒她不必独自承担所有责任。她开始练习把任务交给愿意帮忙的人，并认真听完对方提出的不同做法。",
    "她的改变并不突然。每次主动开口都很短，却让公告栏、巡查路线和邻里之间的互助逐渐连接起来。",
  ].join("\n\n");
  await expect(review).toBeVisible();
  await review.getByRole("button", {name: /背景补充提案/}).click();
  await expect(review).toContainText(longBackground.slice(0, 72));
  await expect(review.getByLabel("当前内容")).toContainText("不善于求助");
  await expect(review.getByRole("navigation", {name: "提案字段"}).getByRole("button")).toHaveCount(4);
  await expect.poll(() => review.evaluate((element) => element.getBoundingClientRect().width)).toBeGreaterThan(850);
  expect(await review.locator(".proposal-review-prose").first().evaluate((element) => Number.parseFloat(getComputedStyle(element).fontSize))).toBeGreaterThanOrEqual(15);
  expect(await page.locator(".workbench-grid").evaluate((element) => element.classList.contains("assistant-collapsed"))).toBe(true);
  await page.screenshot({path: "test-results/character-designer-after-compare.png", fullPage: false});

  await review.getByRole("button", {name: /背景补充提案/}).click();
  await expect(review).toContainText("AI 建议");
  await expect(review).toContainText(longBackground.slice(-70));
  await review.getByRole("button", {name: "专注阅读"}).click();
  await expect(review.getByText(longBackground, {exact: true})).toBeVisible();
  await page.screenshot({path: "test-results/character-designer-after-reading.png", fullPage: false});

  await review.getByRole("button", {name: /关系提案/}).click();
  await review.getByRole("button", {name: "拒绝此字段"}).click();
  await expect.poll(() => api.savedRecord?.revision).toBe(3);
  expect(api.savedRecord?.proposal.edit_context?.ai_history[0].field_decisions.relationship_ideas).toBe("REJECTED");

  await review.getByRole("button", {name: /背景补充提案/}).click();
  await review.getByRole("button", {name: "接受为提案"}).click();
  await expect.poll(() => api.savedRecord?.revision).toBe(4);
  expect(api.savedRecord?.proposal.edit_context?.proposal_only_changes.background).toBe(longBackground);
  expect(api.savedRecord?.proposal.edit_context?.target_character_id).toBe(npcId);
  await expect(page.getByRole("main", {name: "人物档案工作区"}).locator(".profile-field-draft").filter({hasText: longBackground.slice(0, 50)}))
    .toContainText(longBackground);

  for (const width of [1180, 1024, 390]) {
    await page.setViewportSize({width, height: 900});
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(0);
  expect(api.savedCharacterCalls).toBe(0);
  expect(api.editSuggestionCount).toBe(1);
  expect(api.unexpectedRequests).toEqual([]);
});

test("mouse wheel scroll chains through the workbench and preserves textarea scrolling", async ({page}) => {
  const api = installApiFixtures(page, {longSuggestion: true});
  await page.setViewportSize({width: 1440, height: 760});
  await page.goto("/studio");
  await page.getByRole("button", {name: /NPC \d/}).click();
  await page.getByRole("button", {name: /小槐/}).click();
  await page.getByRole("button", {name: "修改已有角色"}).click();
  await expect(page.getByText("当前编辑的是关联草稿")).toBeVisible();

  const documentTop = () => page.evaluate(() => document.scrollingElement?.scrollTop ?? 0);
  const wheelAt = async (selector: string, deltaY: number) => {
    const box = await page.locator(selector).boundingBox();
    if (!box) throw new Error(`Scroll target is not visible: ${selector}`);
    const viewport = await page.evaluate(() => ({width: innerWidth, height: innerHeight}));
    const x = Math.min(viewport.width - 8, Math.max(8, box.x + box.width / 2));
    const y = Math.min(viewport.height - 8, Math.max(58, box.y + Math.min(box.height / 2, 240)));
    await page.mouse.move(x, y);
    await page.mouse.wheel(0, deltaY);
  };
  const expectPageWheel = async (selector: string) => {
    await wheelAt(selector, -3000);
    await expect.poll(documentTop).toBe(0);
    await wheelAt(selector, 700);
    await expect.poll(documentTop).toBeGreaterThan(0);
    await wheelAt(selector, -3000);
    await expect.poll(documentTop).toBe(0);
  };

  // Columns without their own overflow range must pass the wheel to the page.
  await expectPageWheel(".workbench-main");
  await expectPageWheel(".workbench-sidebar");
  await expectPageWheel(".workbench-ai");

  await page.getByLabel("描述你希望如何修改").fill("补充她学习求助的经历。 ");
  await page.getByRole("checkbox", {name: /背景补充提案/}).check();
  await page.locator("#character-execution-mode").selectOption("live");
  await page.getByRole("button", {name: "生成修改提案"}).click();
  const review = page.locator(".proposal-review-main");
  await expect(review).toBeVisible();
  await review.getByRole("button", {name: /背景补充提案/}).click();
  await review.getByRole("button", {name: "专注阅读"}).click();
  const proposalText = review.locator(".proposal-review-prose");
  await expect(proposalText).toContainText("20.");
  await wheelAt(".proposal-review-main", 20000);
  await expect.poll(() => proposalText.evaluate((element) => element.getBoundingClientRect().bottom))
    .toBeLessThan(await page.evaluate(() => innerHeight));
  await wheelAt(".proposal-review-main", -20000);
  await expect.poll(documentTop).toBe(0);

  await review.getByRole("button", {name: "返回人物档案"}).click();
  await page.getByRole("button", {name: "经历与背景"}).click();
  await page.locator(".profile-field").filter({has: page.getByText("个人冲突", {exact: true})}).getByRole("button", {name: "调整"}).click();
  const conflictField = page.getByLabel("个人冲突");
  const longText = Array.from({length: 70}, (_, index) => `第${index + 1}段：小槐逐步学会向邻居说明巡查中遇到的问题，并一起寻找可执行的办法。`).join("\n");
  await conflictField.fill(longText);
  await conflictField.press("Control+Home");
  await expect.poll(() => conflictField.evaluate((element) => element.scrollHeight - element.clientHeight)).toBeGreaterThan(0);
  const textareaBox = await conflictField.boundingBox();
  if (!textareaBox) throw new Error("Profile textarea is not visible.");
  await page.mouse.move(textareaBox.x + textareaBox.width / 2, textareaBox.y + textareaBox.height / 2);
  await page.mouse.wheel(0, 500);
  await expect.poll(() => conflictField.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);

  for (let attempt = 0; attempt < 10; attempt += 1) {
    await page.mouse.wheel(0, 900);
  }
  await expect.poll(() => conflictField.evaluate((element) => element.scrollTop))
    .toBeGreaterThanOrEqual(await conflictField.evaluate((element) => element.scrollHeight - element.clientHeight - 1));
  const documentAtTextareaEdge = await documentTop();
  expect(documentAtTextareaEdge).toBeGreaterThan(0);
  const edgeBox = await conflictField.boundingBox();
  if (!edgeBox) throw new Error("Profile textarea left the page before reaching its scroll edge.");
  // At the textarea's top boundary, an upward wheel should continue scrolling the page.
  await conflictField.evaluate((element) => { element.scrollTop = 0; });
  await page.mouse.move(edgeBox.x + edgeBox.width / 2, edgeBox.y + edgeBox.height / 2);
  await page.mouse.wheel(0, -700);
  await expect.poll(documentTop).toBeLessThan(documentAtTextareaEdge);
  await page.getByRole("button", {name: "取消"}).click();

  await page.getByRole("button", {name: "角色概览"}).click();
  const rarityField = page.locator(".profile-field").filter({hasText: "稀有度（可选）"});
  await rarityField.getByRole("button", {name: "调整"}).click();
  const rarity = rarityField.getByLabel("稀有度（可选）");
  await rarity.selectOption("S");
  await expect(rarity).toHaveValue("S");
  await rarityField.getByRole("button", {name: "取消"}).click();

  await page.setViewportSize({width: 390, height: 844});
  await wheelAt(".workbench-main", -3000);
  await expect.poll(documentTop).toBe(0);
  await wheelAt(".workbench-main", 700);
  await expect.poll(documentTop).toBeGreaterThan(0);
  const assistant = page.locator(".workbench-ai");
  await assistant.scrollIntoViewIfNeeded();
  await expect.poll(() => assistant.evaluate((element) => element.scrollHeight - element.clientHeight)).toBeGreaterThan(0);
  const assistantBox = await assistant.boundingBox();
  if (!assistantBox) throw new Error("AI assistant is not visible in the narrow layout.");
  await page.mouse.move(assistantBox.x + assistantBox.width / 2, assistantBox.y + assistantBox.height / 2);
  await page.mouse.wheel(0, 700);
  await expect.poll(() => assistant.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
  await page.mouse.wheel(0, -20000);
  await expect.poll(() => assistant.evaluate((element) => element.scrollTop)).toBe(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(api.canonWrites).toBe(0);
  expect(api.formalUpdateCount).toBe(0);
  expect(api.unexpectedRequests).toEqual([]);
});


