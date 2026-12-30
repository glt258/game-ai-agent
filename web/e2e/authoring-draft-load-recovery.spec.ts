import {expect, test, type Page, type Route} from "@playwright/test";

const characterId = "synthetic_authoring_character";
const otherCharacterId = "synthetic_other_character";
const draftIdA = "synthetic-authoring-draft-a";
const draftIdB = "synthetic-authoring-draft-b";
const slots = ["basic_attack", "passive", "e", "q", "support", "r"] as const;
const storageKey = `combat-designer:last-saved-draft:${characterId}`;
const creativeBriefKey = `combat-designer-creative-brief:${characterId}`;
const draftCreativeBriefKey = (draftId: string) => `${creativeBriefKey}:draft:${draftId}`;

type SyntheticDraftListItem = {
  schema_version: "combat-authoring-draft-list-item/1.0";
  draft_id: string;
  character_id: string;
  revision: number;
  created_at: string;
  updated_at: string;
  run_id: string | null;
  character_name: string;
  r_status: "UNKNOWN";
  skill_names: Record<string, string>;
};

type SyntheticReadHandler = (route: Route, requestCount: number) => Promise<void>;

function syntheticKit(roleId = characterId) {
  return {
    schema_version: "combat-skillkit/2.0",
    character_id: roleId,
    display_name: "合成角色",
    design_version: "synthetic-1",
    source_world: "local_canon",
    source_fingerprint: `fingerprint-${roleId}`,
    combat_identity: {element: "ice", combat_profession: "assault", team_role: "main_dps"},
    skills: Object.fromEntries(slots.map((slot) => [slot, {
      status: "UNRESOLVED",
      name: null,
      description: "",
      effects: [],
      conditions: [],
      resource_rules: [],
      state_transitions: [],
      modes: {},
      level_scaling: {},
    }])),
    resources: [],
    states: [],
    triggers: [],
    timelines: [],
    level_scaling: {},
    constellations: [],
    team_synergy: {},
    validation_metadata: {},
  };
}

function syntheticAuthoringDraft(
  draftId: string,
  name: string,
  revision: number,
  roleId = characterId,
  options: {creativeBrief?: string; linkedGenerationRun?: unknown} = {},
) {
  const skillNames = Object.fromEntries(slots.map((slot) => [slot, `${name}-${slot}`]));
  return {
    schema_version: "combat-authoring-draft-response/1.0",
    draft_id: draftId,
    character_id: roleId,
    revision,
    created_at: "2026-11-03T00:00:00Z",
    updated_at: "2026-11-03T00:01:00Z",
    source_fingerprint: `fingerprint-${roleId}`,
    run_id: `run-${draftId}`,
    linked_generation_run: options.linkedGenerationRun ?? null,
    draft_status: "PARTIAL_DRAFT",
    product_status: "NEEDS_AI_COMPLETION",
    mechanism_status: "NOT_VERIFIED",
    missing_slots: [],
    completion_plan: {
      missing_core_concept: false,
      missing_skill_slots: [],
      needs_constellations: false,
      needs_numeric_values: false,
    },
    validation: {status: "PASSED", issues: []},
    draft: {
      schema_version: "combat_authoring_draft_v1",
      run_id: `run-${draftId}`,
      source_artifact_id: null,
      character_name: name,
      creative_brief: options.creativeBrief ?? "合成数据，仅用于浏览器恢复测试。",
      combat_identity: {element: "ice", combat_profession: "assault", team_role: "main_dps"},
      core_concept: {
        core_mechanic: {rule: "合成核心玩法。"},
        team_synergy: {effect: "合成队伍协同。"},
      },
      skills: Object.fromEntries(slots.map((slot) => [slot, {
        name: skillNames[slot],
        description: `${name} 的合成技能说明。`,
        trigger: "满足合成触发条件时。",
        actions: ["执行合成机制。"],
      }])),
      mechanism_notes: [],
      states: ["合成状态"],
      mechanism_gap: false,
      r_status: "UNKNOWN",
      numeric: null,
      stage_c_proposal: null,
      standard_growth_curve: null,
      skill_growth_curves: {},
      finalization: null,
    },
  };
}

function listItem(draftId: string, name: string, revision: number): SyntheticDraftListItem {
  return {
    schema_version: "combat-authoring-draft-list-item/1.0",
    draft_id: draftId,
    character_id: characterId,
    revision,
    created_at: "2026-11-03T00:00:00Z",
    updated_at: `2026-11-03T00:0${revision}:00Z`,
    run_id: `run-${draftId}`,
    character_name: name,
    r_status: "UNKNOWN",
    skill_names: Object.fromEntries(slots.map((slot) => [slot, `${name}-${slot}`])),
  };
}

function listPayload(items: SyntheticDraftListItem[] = []) {
  return {
    schema_version: "combat-skillkit-drafts/2.0",
    drafts: [],
    authoring_drafts: items,
  };
}

function syntheticFailedRun(brief: string, runId = `run-${draftIdA}`) {
  return {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 4,
    workflow_mode: "product_workbench_vnext",
    run_id: runId,
    character_id: characterId,
    brief,
    source_fingerprint: `fingerprint-${characterId}`,
    provider: "deepseek_official",
    model: "deepseek-flash",
    status: "FAILED",
    current_stage: "skill_mechanics",
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: "FAILED",
      numeric_constellations: "NOT_STARTED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2"},
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: "SYNTHETIC_STAGE_B_FAILURE",
      stage: "skill_mechanics",
      reason_code: "SYNTHETIC_FAILURE",
      message: "Synthetic run used to verify brief ownership.",
      details: {},
    },
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 4,
    manual_resume_call_limit: 1,
    created_at: "2026-11-08T00:00:00Z",
    updated_at: "2026-11-08T00:01:00Z",
  };
}

async function json(route: Route, payload: unknown, status = 200) {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(payload),
  });
}

async function installSyntheticApi(
  page: Page,
  options: {
    drafts?: SyntheticDraftListItem[];
    authoringReads?: Record<string, SyntheticReadHandler>;
    requests?: string[];
    writes?: string[];
    providerReady?: boolean;
    generationRequests?: Array<{brief: string; authoring_draft_id?: string; authoring_draft_revision?: number}>;
  } = {},
) {
  const readCounts = new Map<string, number>();
  const requests = options.requests ?? [];
  const writes = options.writes ?? [];
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    requests.push(`${request.method()} ${path}${url.search}`);
    if (request.method() === "POST" && path === "/api/combat-designer/ai/generation-runs") {
      writes.push(`${request.method()} ${path}`);
      options.generationRequests?.push(request.postDataJSON() as {
        brief: string;
        authoring_draft_id?: string;
        authoring_draft_revision?: number;
      });
      await json(route, {
        error: {
          code: "SYNTHETIC_PROVIDER_BLOCKED",
          status_code: 503,
          message: "Synthetic request captured before any Provider call.",
          stage: "generation_queue",
          retryable: false,
          details: {},
          audit: null,
        },
      }, 503);
      return;
    }
    if (request.method() !== "GET") {
      writes.push(`${request.method()} ${path}`);
      await json(route, {error: {code: "TEST_WRITE_BLOCKED", message: "synthetic route blocked writes", retryable: false, details: {}}}, 405);
      return;
    }

    if (path === "/api/settings/llm") {
      const ready = options.providerReady === true;
      await json(route, {
        schema_version: "web-llm-provider-settings/0.1",
        configuration_source: ready ? "environment" : "unconfigured",
        configuration_status: ready ? "ready" : "needs_configuration",
        credential_source: ready ? "environment" : "missing",
        provider: ready ? "deepseek" : null,
        model: ready ? "deepseek-flash" : null,
        base_url: null,
        api_key_configured: ready,
        api_key_masked: null,
        error_code: null,
        providers: [],
      });
      return;
    }
    if (path === "/api/combat-designer/characters") {
      await json(route, {
        schema_version: "combat-designer-roster/2.0",
        characters: [{
          character_id: characterId,
          display_name: "合成角色",
          source_status: "CANON",
          source_fingerprint: `fingerprint-${characterId}`,
          combat_identity: {element: "ice", combat_profession: "assault", team_role: "main_dps"},
          design_version: "synthetic-1",
        }],
      });
      return;
    }
    if (path === "/api/combat-designer/drafts") {
      await json(route, listPayload(options.drafts));
      return;
    }
    if (path === `/api/combat-designer/characters/${characterId}`) {
      await json(route, {
        schema_version: "combat-designer-character/2.0",
        character_id: characterId,
        display_name: "合成角色",
        source_status: "CANON",
        source_fingerprint: `fingerprint-${characterId}`,
        character_context: {},
        kit: syntheticKit(),
      });
      return;
    }
    if (path.endsWith("/ai/generation-runs/latest")) {
      await json(route, null);
      return;
    }
    const authoringRead = path.match(/^\/api\/combat-designer\/authoring-drafts\/([^/]+)$/);
    if (authoringRead) {
      const draftId = decodeURIComponent(authoringRead[1]);
      const count = (readCounts.get(draftId) ?? 0) + 1;
      readCounts.set(draftId, count);
      const handler = options.authoringReads?.[draftId];
      if (handler) {
        await handler(route, count);
      } else {
        await json(route, {error: {code: "COMBAT_AUTHORING_DRAFT_NOT_FOUND", message: "not found", retryable: false, details: {}}}, 404);
      }
      return;
    }
    await json(route, {error: {code: "TEST_API_NOT_STUBBED", message: "Unstubbed synthetic API request", retryable: false, details: {}}}, 404);
  });
}

test("a saved Draft brief overrides stale character storage and reaches the next request", async ({page}) => {
  const historicalBrief = "H".repeat(2547);
  const currentDraftBrief = "DRAFT-7";
  const generationRequests: Array<{brief: string; authoring_draft_id?: string; authoring_draft_revision?: number; generation_contract?: string}> = [];
  const writes: string[] = [];
  await page.addInitScript(({key, value}) => localStorage.setItem(key, value), {
    key: creativeBriefKey,
    value: historicalBrief,
  });
  await installSyntheticApi(page, {
    drafts: [listItem(draftIdA, "当前草稿", 23)],
    writes,
    providerReady: true,
    generationRequests,
    authoringReads: {
      [draftIdA]: async (route) => json(route, syntheticAuthoringDraft(
        draftIdA,
        "当前草稿",
        23,
        characterId,
        {
          creativeBrief: currentDraftBrief,
          linkedGenerationRun: syntheticFailedRun(historicalBrief),
        },
      )),
    },
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftIdA}`);

  const briefInput = page.getByLabel("角色战斗设计要求");
  await expect(briefInput).toHaveValue(currentDraftBrief);
  const regenerate = page.getByRole("button", {name: "按新要求生成完整候选"});
  await expect(regenerate).toBeVisible();
  await expect(page.getByTestId("combat-creative-brief-provider-status")).toContainText("deepseek / deepseek-flash");
  await expect(regenerate).toBeEnabled();
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("最多调用模型 6 次");
    await dialog.accept();
  });
  await regenerate.click();

  await expect.poll(() => generationRequests.length).toBe(1);
  expect(generationRequests[0].brief).toBe(currentDraftBrief);
  expect(generationRequests[0].authoring_draft_id).toBe(draftIdA);
  expect(generationRequests[0].authoring_draft_revision).toBe(23);
  expect(generationRequests[0].generation_contract).toBe("combat_designer_v6_unified");
  expect(writes).toEqual(["POST /api/combat-designer/ai/generation-runs"]);
});

test("brief recovery stays scoped to the exact authoring draft", async ({page}) => {
  const historicalBrief = "H".repeat(2547);
  const pendingBriefA = "A 草稿的未保存修改";
  const savedBriefA = "A 草稿的当前保存内容";
  const savedBriefB = "B 草稿的当前保存内容";
  await page.addInitScript(({legacyKey, legacyValue, draftKey, draftValue}) => {
    localStorage.setItem(legacyKey, legacyValue);
    localStorage.setItem(draftKey, draftValue);
  }, {
    legacyKey: creativeBriefKey,
    legacyValue: historicalBrief,
    draftKey: draftCreativeBriefKey(draftIdA),
    draftValue: pendingBriefA,
  });
  await installSyntheticApi(page, {
    drafts: [listItem(draftIdA, "A 草稿", 23), listItem(draftIdB, "B 草稿", 5)],
    authoringReads: {
      [draftIdA]: async (route) => json(route, syntheticAuthoringDraft(
        draftIdA,
        "A 草稿",
        23,
        characterId,
        {creativeBrief: savedBriefA, linkedGenerationRun: syntheticFailedRun(historicalBrief)},
      )),
      [draftIdB]: async (route) => json(route, syntheticAuthoringDraft(
        draftIdB,
        "B 草稿",
        5,
        characterId,
        {creativeBrief: savedBriefB, linkedGenerationRun: syntheticFailedRun(historicalBrief, `run-${draftIdB}`)},
      )),
    },
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftIdA}`);
  const briefInput = page.getByLabel("角色战斗设计要求");
  await expect(briefInput).toHaveValue(pendingBriefA);
  await briefInput.fill("A 草稿新的本机暂存");
  await expect.poll(() => page.evaluate((key) => localStorage.getItem(key), draftCreativeBriefKey(draftIdA)))
    .toBe("A 草稿新的本机暂存");

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftIdB}`);
  await expect(page.getByLabel("角色战斗设计要求")).toHaveValue(savedBriefB);
  await page.reload();
  await expect(page.getByLabel("角色战斗设计要求")).toHaveValue(savedBriefB);
});

test("a role with no saved draft shows a normal empty state", async ({page}) => {
  const requests: string[] = [];
  const writes: string[] = [];
  await installSyntheticApi(page, {requests, writes});

  await page.goto(`/skills?character_id=${characterId}`);

  await expect(page.getByText("该角色目前没有已保存设计草稿。", {exact: true})).toBeVisible();
  await expect(page.locator(".combat-feedback-error")).toHaveCount(0);
  expect(requests.some((request) => request.includes("authoring-drafts/"))).toBe(false);
  expect(writes).toEqual([]);
});

test("an expired remembered selection is retained and not opened as a draft", async ({page}) => {
  const requests: string[] = [];
  const writes: string[] = [];
  await page.addInitScript(({key, value}) => localStorage.setItem(key, value), {
    key: storageKey,
    value: JSON.stringify({kind: "authoring", draftId: "missing-from-list"}),
  });
  await installSyntheticApi(page, {requests, writes});

  await page.goto(`/skills?character_id=${characterId}`);

  await expect(page.getByText(/上次打开的创作草稿不在当前角色的已保存列表中/)).toBeVisible();
  await expect(page.getByText("该角色目前没有已保存设计草稿。", {exact: true})).toHaveCount(0);
  expect(requests.some((request) => request.includes("authoring-drafts/missing-from-list"))).toBe(false);
  expect(await page.evaluate((key) => localStorage.getItem(key), storageKey)).toBe(
    JSON.stringify({kind: "authoring", draftId: "missing-from-list"}),
  );
  expect(writes).toEqual([]);
});

test("an expired URL draft ID is reported as unavailable instead of an empty history", async ({page}) => {
  const requests: string[] = [];
  const writes: string[] = [];
  const expiredDraftId = "expired-url-draft";
  await installSyntheticApi(page, {requests, writes});

  await page.goto(`/skills?character_id=${characterId}&draft_id=${expiredDraftId}`);

  const error = page.locator(".combat-feedback-error");
  await expect(error).toContainText("链接指定的草稿不在已保存列表中");
  await expect(error).toContainText("没有打开其他角色或创建新草稿");
  await expect(page.getByText("该角色目前没有已保存设计草稿。", {exact: true})).toHaveCount(0);
  await expect(page.getByRole("combobox", {name: "打开已保存的战斗设计草稿"})).toBeVisible();
  expect(requests.some((request) => request.includes(`authoring-drafts/${expiredDraftId}`))).toBe(false);
  expect(writes).toEqual([]);
});

test("a backend draft read failure preserves selection and recovers with retry", async ({page}) => {
  const requests: string[] = [];
  const writes: string[] = [];
  let allowRead = false;
  await installSyntheticApi(page, {
    drafts: [listItem(draftIdA, "合成角色 A", 4)],
    requests,
    writes,
    authoringReads: {
      [draftIdA]: async (route) => {
        if (!allowRead) {
          await json(route, {error: {code: "TEMPORARY_BACKEND_FAILURE", message: "temporary", retryable: true, details: {}}}, 503);
          return;
        }
        await json(route, syntheticAuthoringDraft(draftIdA, "合成角色 A", 4));
      },
    },
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftIdA}`);
  const alert = page.locator(".combat-feedback-error");
  await expect(alert).toContainText("HTTP 503");
  await expect(alert).toContainText("草稿选择已保留，可重试");
  await expect(page.getByText("该角色目前没有已保存设计草稿。", {exact: true})).toHaveCount(0);

  allowRead = true;
  await alert.getByRole("button", {name: "重试加载草稿", exact: true}).click();
  const loadedDraft = page.locator(`[data-draft-id="${draftIdA}"]`);
  await expect(loadedDraft).toBeVisible();
  await expect(loadedDraft.getByRole("heading", {name: "合成角色 A · Combat 创作草稿"})).toBeVisible();
  await expect(page.getByRole("combobox", {name: "打开已保存的战斗设计草稿"}))
    .toHaveValue(`authoring:${draftIdA}`);
  expect(requests.filter((request) => request.includes(`authoring-drafts/${draftIdA}`))).toHaveLength(2);
  expect(writes).toEqual([]);
});

test("a URL draft for another character is blocked before its contents are applied", async ({page}) => {
  const requests: string[] = [];
  const writes: string[] = [];
  await installSyntheticApi(page, {
    drafts: [listItem(draftIdA, "其他角色草稿", 3)],
    requests,
    writes,
    authoringReads: {
      [draftIdA]: async (route) => json(route, syntheticAuthoringDraft(draftIdA, "其他角色", 3, otherCharacterId)),
    },
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftIdA}`);

  await expect(page.locator(".combat-feedback-error")).toContainText("所选草稿与当前角色不匹配");
  await expect(page.locator(`[data-draft-id="${draftIdA}"]`)).toHaveCount(0);
  expect(requests.some((request) => request.endsWith(`/characters/${otherCharacterId}`))).toBe(false);
  expect(writes).toEqual([]);
});

test("a late response cannot replace the draft selected while the first read is pending", async ({page}) => {
  const requests: string[] = [];
  const writes: string[] = [];
  let releaseA!: () => void;
  let startedA!: () => void;
  const pendingA = new Promise<void>((resolve) => { releaseA = resolve; });
  const requestAStarted = new Promise<void>((resolve) => { startedA = resolve; });
  const drafts = [listItem(draftIdA, "合成角色 A", 1), listItem(draftIdB, "合成角色 B", 2)];
  await installSyntheticApi(page, {
    drafts,
    requests,
    writes,
    authoringReads: {
      [draftIdA]: async (route) => {
        startedA();
        await pendingA;
        await json(route, syntheticAuthoringDraft(draftIdA, "合成角色 A", 1));
      },
      [draftIdB]: async (route) => json(route, syntheticAuthoringDraft(draftIdB, "合成角色 B", 2)),
    },
  });

  await page.goto(`/skills?character_id=${characterId}&draft_id=${draftIdA}`);
  await requestAStarted;
  await page.getByRole("combobox", {name: "打开已保存的战斗设计草稿"}).selectOption(`authoring:${draftIdB}`);
  const draftB = page.locator(`[data-draft-id="${draftIdB}"]`);
  await expect(draftB.getByRole("heading", {name: "合成角色 B · Combat 创作草稿"})).toBeVisible();
  await expect(page.getByRole("combobox", {name: "打开已保存的战斗设计草稿"}))
    .toHaveValue(`authoring:${draftIdB}`);
  const delayedRead = page.waitForResponse((response) => new URL(response.url()).pathname.endsWith(`/authoring-drafts/${draftIdA}`));
  releaseA();
  await delayedRead;
  await expect(draftB.getByRole("heading", {name: "合成角色 B · Combat 创作草稿"})).toBeVisible();
  await expect(page.getByRole("combobox", {name: "打开已保存的战斗设计草稿"}))
    .toHaveValue(`authoring:${draftIdB}`);
  await expect(page.locator(`[data-draft-id="${draftIdA}"]`)).toHaveCount(0);
  expect(writes).toEqual([]);
});

