import {createHash} from "node:crypto";
import {mkdirSync, writeFileSync} from "node:fs";
import {dirname, resolve} from "node:path";
import {expect, test, type APIRequestContext, type Page} from "@playwright/test";

const FAKE_API = process.env.FAKE_API_BASE ?? "http://127.0.0.1:18501";

function fakeApi(path: string): string {
  return `${FAKE_API}${path}`;
}

async function createSkillKitDraft(request: APIRequestContext, characterId: string) {
  const characterResponse = await request.get(fakeApi(`/api/combat-designer/characters/${characterId}`));
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json();
  const response = await request.post(fakeApi("/api/combat-designer/drafts"), {
    data: {kit: character.kit, source_fingerprint: character.source_fingerprint},
  });
  expect(response.status()).toBe(201);
  return response.json() as Promise<{draft_id: string; character_id: string}>;
}

function recordPageWrites(page: Page): string[] {
  const writes: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (request.method() !== "GET" && url.pathname.startsWith("/api/combat-designer/")) {
      writes.push(request.method() + " " + url.pathname);
    }
  });
  return writes;
}

function sha256Json(value: unknown): string {
  return createHash("sha256").update(JSON.stringify(value) ?? "null", "utf8").digest("hex");
}

function evidenceScreenshot(filename: string): string {
  const outputPath = resolve(process.env.COMBAT_DESIGNER_EVIDENCE_DIR ?? "test-results", filename);
  mkdirSync(dirname(outputPath), {recursive: true});
  return outputPath;
}

async function configureIsolatedPage(page: Page): Promise<void> {
  await page.route("**/api/**", async (route) => {
    const incoming = new URL(route.request().url());
    let response;
    for (let attempt = 0; ; attempt += 1) {
      try {
        response = await route.fetch({url: fakeApi(`${incoming.pathname}${incoming.search}`)});
        break;
      } catch (error) {
        if (route.request().method() !== "GET" || attempt >= 1) throw error;
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
    }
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
}

test.beforeEach(async ({page}) => {
  await configureIsolatedPage(page);
});

test.afterEach(async ({page}) => {
  if (!page.isClosed()) await page.unrouteAll({behavior: "ignoreErrors"});
});

function acceptProviderConsent(page: import("@playwright/test").Page, verify?: (message: string) => void) {
  page.once("dialog", async (dialog) => {
    verify?.(dialog.message());
    await dialog.accept();
  });
}

async function prepareNewWorkspace(page: import("@playwright/test").Page, brief: string) {
  await page.goto("/skills?character_id=char_launch_001");
  await expect(page.getByLabel("角色与草稿")).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue("char_launch_001", {timeout: 20000});
  await page.getByRole("button", {name: "新建角色草稿"}).click();
  await expect(page.getByText("空白角色草稿已保存；可填写角色需求并启动 AI 创作。不会写入正式 Canon。")).toBeVisible({timeout: 20000});
  await expect(page.getByLabel("角色战斗设计要求")).toBeVisible();
  await page.getByLabel("角色战斗设计要求").fill(brief);
  await page.getByRole("button", {name: "保存草稿", exact: true}).click();
  // Saving the SkillKit Draft does not persist the separate creative brief;
  // it remains browser-staged until a matching Authoring Draft or Generation Run owns it.
  await expect(page.locator(".combat-save-state")).toContainText("本机暂存 · 未写入 Draft", {timeout: 20000});
  const characterId = new URL(page.url()).searchParams.get("character_id");
  if (characterId === null) throw new Error("New character draft URL did not retain its character ID.");
  expect(characterId).toMatch(/^combat_candidate_/);
  const draftsResponse = await page.request.get(fakeApi("/api/combat-designer/drafts"));
  const draftList = await draftsResponse.json();
  const draft = draftList.drafts.find((item: {character_id: string}) =>
    item.character_id === characterId,
  );
  expect(draft).toBeTruthy();
  return {characterId, kit: draft.kit};
}

async function startFromWorkspace(page: import("@playwright/test").Page, brief: string) {
  const {characterId, kit} = await prepareNewWorkspace(page, brief);
  const response = await page.request.post(fakeApi("/api/combat-designer/ai/generation-runs"), {
    data: {character_id: characterId, brief, scope: ["all"], current_kit: kit, workflow_mode: "legacy_full"},
  });
  expect(response.status()).toBe(202);
  const accepted = await response.json();
  const runId = accepted.run_id as string;
  await page.evaluate(({id, generationRunId}) => {
    sessionStorage.setItem(`combat-skillkit-generation:${id}`, generationRunId);
  }, {id: characterId, generationRunId: runId});
  await expect.poll(async () => {
    const stateResponse = await page.request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`));
    return (await stateResponse.json()).status;
  }, {timeout: 30000}).not.toMatch(/QUEUED|RUNNING/);
  await page.reload();
  await openAuthoringDraft(page);
  await expect(page.locator(".combat-current-task")).not.toHaveAttribute("data-status", "running", {timeout: 30000});
  return {runId, characterId};
}

async function startProductFromWorkspace(page: import("@playwright/test").Page, brief: string) {
  // These cases exercise the historical VNext pipeline-5 behavior. The
  // production button now sends V6; this route shim removes only that explicit
  // contract so the same UI can verify the backward-compatible branch.
  const {characterId} = await prepareNewWorkspace(page, brief);
  await page.route("**/api/combat-designer/ai/generation-runs", async (route) => {
    const payload = route.request().postDataJSON() as Record<string, unknown>;
    delete payload.generation_contract;
    const response = await route.fetch({postData: JSON.stringify(payload)});
    await route.fulfill({response});
  });
  const requestPromise = page.waitForRequest((request) =>
    request.method() === "POST"
    && request.url().endsWith("/api/combat-designer/ai/generation-runs"),
  );
  acceptProviderConsent(page, (message) => expect(message).toContain("最多发送 6 次"));
  await page.getByRole("button", {name: "生成完整技能方案", exact: true}).click();
  const browserRequest = await requestPromise;
  const response = await browserRequest.response();
  expect(response?.status()).toBe(202);
  const accepted = await response!.json();
  const runId = accepted.run_id as string;
  await expect.poll(async () => {
    const state = await page.request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`));
    return (await state.json()).status;
  }, {timeout: 30000}).not.toMatch(/QUEUED|RUNNING/);
  await expect(page.getByLabel("可编辑创作草稿")).toBeVisible({timeout: 30000});
  await expect.poll(async () => page.locator(".combat-current-task").getAttribute("data-status"), {timeout: 30000}).not.toBe("running");
  return {runId, characterId};
}

async function startProductForCanonRole(
  page: import("@playwright/test").Page,
  request: import("@playwright/test").APIRequestContext,
  characterId: string,
  brief: string,
) {
  const characterResponse = await request.get(fakeApi(`/api/combat-designer/characters/${characterId}`));
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json();
  const response = await request.post(fakeApi("/api/combat-designer/ai/generation-runs"), {
    data: {
      character_id: characterId,
      brief,
      scope: ["all"],
      current_kit: character.kit,
      workflow_mode: "product_workbench_vnext",
    },
  });
  expect(response.status()).toBe(202);
  const runId = (await response.json()).run_id as string;
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  await expect.poll(async () => (await (await request.get(runUrl)).json()).status, {timeout: 30000})
    .not.toMatch(/QUEUED|RUNNING/);

  await page.goto(`/skills?character_id=${encodeURIComponent(characterId)}`);
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  await page.evaluate(({id, generationRunId}) => {
    sessionStorage.setItem(`combat-skillkit-generation:${id}`, generationRunId);
  }, {id: characterId, generationRunId: runId});
  await page.reload();
  await expect(page.getByLabel("可编辑创作草稿")).toBeVisible({timeout: 30000});
  await expect(page.locator(".combat-current-task")).not.toHaveAttribute("data-status", "running", {timeout: 30000});
  return {runId, characterId};
}

async function openAuthoringDraft(page: import("@playwright/test").Page) {
  const disclosure = page.locator(".combat-authoring-container");
  if (await disclosure.count()) {
    const isOpen = await disclosure.evaluate((element) => (element as HTMLDetailsElement).open);
    if (!isOpen) await disclosure.locator(":scope > summary").click();
  }
  const panel = page.getByLabel("可编辑创作草稿");
  await expect(panel).toBeVisible({timeout: 30000});
  return panel;
}

async function openRunHistory(page: import("@playwright/test").Page) {
  const advanced = page.locator(".combat-workbench-history");
  if (await advanced.count()) {
    const isOpen = await advanced.evaluate((element) => (element as HTMLDetailsElement).open);
    if (!isOpen) await advanced.locator(":scope > summary").click();
  }
  const history = page.locator(".combat-run-history");
  if (await history.count()) {
    const isOpen = await history.evaluate((element) => (element as HTMLDetailsElement).open);
    if (!isOpen) await history.locator(":scope > summary").click();
  }
}

test("new character brief is available in the role workspace before a saved draft exists", async ({page}) => {
  await page.goto("/skills?character_id=char_launch_001");
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue("char_launch_001", {timeout: 20000});

  const sidebar = page.locator(".combat-designer-sidebar");
  const brief = sidebar.getByLabel("角色战斗设计要求");
  await expect(brief).toBeVisible();
  await expect(brief).toHaveAttribute("rows", "6");
  const generate = sidebar.getByRole("button", {name: "生成完整技能方案", exact: true});
  await expect(generate).toBeDisabled();
  await brief.fill("先确认唐栖的战斗协作定位，再设计完整技能组。");
  await expect(generate).toBeEnabled();
});

test("skill redesign opens the existing Draft workflow without creating a new Draft", async ({page, request}) => {
  const characterId = "char_launch_001";
  const characterResponse = await request.get(fakeApi(`/api/combat-designer/characters/${characterId}`));
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json();
  const createDraftResponse = await request.post(fakeApi("/api/combat-designer/drafts"), {
    data: {kit: character.kit, source_fingerprint: character.source_fingerprint},
  });
  expect(createDraftResponse.status()).toBe(201);
  const savedDraft = await createDraftResponse.json();
  expect(savedDraft.character_id).toBe(characterId);

  const pageWrites: string[] = [];
  page.on("request", (browserRequest) => {
    const url = new URL(browserRequest.url());
    if (browserRequest.method() !== "GET" && url.pathname.startsWith("/api/combat-designer/")) {
      pageWrites.push(browserRequest.method() + " " + url.pathname);
    }
  });
  await page.goto(`/skills?character_id=${characterId}&draft_id=${savedDraft.draft_id}&view=generation&from=studio`);
  await expect(page.getByTestId("combat-character-context")).toContainText(`角色 ID · ${characterId}`);
  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${savedDraft.draft_id}`);
  await page.getByRole("tab", {name: "方案审核", exact: true}).click();
  await expect(page.locator(".combat-skill-editor-layout")).toBeVisible();
  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${savedDraft.draft_id}`);
  expect(new URL(page.url()).searchParams.get("intent")).toBeNull();
  await page.getByRole("tab", {name: "AI 生成", exact: true}).click();
  const redesignButton = page.getByTestId("combat-redesign-existing-start");
  await expect(redesignButton).toBeEnabled({timeout: 30_000});

  await redesignButton.click();

  await expect(page.getByTestId("skill-redesign-intent")).toBeVisible();
  await expect(page.getByTestId("combat-redesign-existing-confirm")).toHaveCount(0);
  const route = new URL(page.url());
  expect(route.searchParams.get("character_id")).toBe(characterId);
  expect(route.searchParams.get("draft_id")).toBe(savedDraft.draft_id);
  expect(route.searchParams.get("view")).toBe("generation");
  expect(route.searchParams.get("intent")).toBe("redesign_skills");
  expect(pageWrites).toEqual([]);

  await page.goBack();
  await expect.poll(() => new URL(page.url()).searchParams.get("draft_id")).toBe(savedDraft.draft_id);
  await expect.poll(() => new URL(page.url()).searchParams.get("intent")).toBeNull();
  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${savedDraft.draft_id}`);

  await page.goForward();
  await expect.poll(() => new URL(page.url()).searchParams.get("intent")).toBe("redesign_skills");
  await page.reload();
  await expect(page.getByTestId("skill-redesign-intent")).toBeVisible();
  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${savedDraft.draft_id}`);
  await page.goto(route.toString());
  await expect(page.getByTestId("skill-redesign-intent")).toBeVisible();
  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${savedDraft.draft_id}`);
  expect(pageWrites).toEqual([]);
});

test("switching the selected role clears the previous skill redesign intent", async ({page, request}) => {
  const characterId = "char_launch_001";
  const nextCharacterId = "char_office_006";
  const currentDraft = await createSkillKitDraft(request, characterId);
  const pageWrites = recordPageWrites(page);
  await page.goto(`/skills?character_id=${characterId}&draft_id=${currentDraft.draft_id}&view=generation&from=studio&intent=redesign_skills`);
  await expect(page.getByTestId("skill-redesign-intent")).toBeVisible();
  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${currentDraft.draft_id}`);

  await page.getByLabel("选择世界观角色").selectOption(nextCharacterId);

  await expect(page.getByTestId("combat-selected-character")).toHaveAttribute("data-character-id", nextCharacterId);
  await expect(page.getByTestId("skill-redesign-intent")).toHaveCount(0);
  const route = new URL(page.url());
  expect(route.searchParams.get("character_id")).toBe(nextCharacterId);
  expect(route.searchParams.get("draft_id")).not.toBe(currentDraft.draft_id);
  expect(route.searchParams.get("intent")).toBeNull();
  expect(pageWrites).toEqual([]);
});

test("switching the selected Draft clears the old redesign intent", async ({page, request}) => {
  const characterId = "char_launch_001";
  const currentDraft = await createSkillKitDraft(request, characterId);
  const nextDraft = await createSkillKitDraft(request, characterId);
  const pageWrites = recordPageWrites(page);
  await page.goto(`/skills?character_id=${characterId}&draft_id=${currentDraft.draft_id}&view=generation&from=studio&intent=redesign_skills`);
  await expect(page.getByTestId("skill-redesign-intent")).toBeVisible();
  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${currentDraft.draft_id}`);

  await page.getByLabel("打开已保存的战斗设计草稿").selectOption(`skillkit:${nextDraft.draft_id}`);

  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${nextDraft.draft_id}`);
  await expect(page.getByTestId("skill-redesign-intent")).toHaveCount(0);
  const route = new URL(page.url());
  expect(route.searchParams.get("character_id")).toBe(characterId);
  expect(route.searchParams.get("draft_id")).toBe(nextDraft.draft_id);
  expect(route.searchParams.get("intent")).toBeNull();
  expect(pageWrites).toEqual([]);
});

test("invalid Draft deep links do not create Drafts or start generation", async ({page}) => {
  const pageWrites = recordPageWrites(page);
  await page.goto("/skills?character_id=char_launch_001&draft_id=missing-navigation-draft&view=generation&from=studio&intent=redesign_skills");
  await expect(page.locator(".combat-feedback-error")).toContainText("链接指定的草稿不在已保存列表中");
  expect(pageWrites).toEqual([]);
});

test("new role Draft remains an explicit separate action", async ({page}) => {
  const generationRequests: string[] = [];
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs")) {
      generationRequests.push(browserRequest.url());
    }
  });

  const {characterId} = await prepareNewWorkspace(page, "只用于验证独立的新角色草稿入口。");
  expect(characterId).toMatch(/^combat_candidate_/);
  const url = new URL(page.url());
  expect(url.searchParams.get("character_id")).toBe(characterId);
  expect(url.searchParams.get("intent")).toBeNull();
  expect(generationRequests).toEqual([]);
});

test("new character's V6 candidate supports review, explicit acceptance, cancellation, and refresh recovery", async ({page, request, browser}) => {
  test.setTimeout(180_000);
  const brief = [
    "V6_NEW_CHARACTER_E2E：先确认角色的战斗协作定位，再设计完整技能组。",
    "普攻、被动、E、Q 与 Support 应分工明确；按当前契约配置可选 R、核心资源、初始数值和 C1–C6。",
  ].join("\n\n");
  const {characterId} = await prepareNewWorkspace(page, brief);
  const beforeResponse = await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId},
  });
  expect(beforeResponse.ok()).toBeTruthy();
  const beforeEvidence = await beforeResponse.json();
  expect(beforeEvidence.integrity_check).toBe("ok");
  expect(beforeEvidence.drafts.length).toBeGreaterThan(0);
  const beforeDrafts = beforeEvidence.drafts.map((draft: Record<string, unknown>) => ({
    draft_id: draft.draft_id,
    revision: draft.revision,
    payload: draft.payload,
  }));

  const startRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"),
  );
  acceptProviderConsent(page, (message) => expect(message).toContain("最多发送 6 次"));
  await page.getByRole("button", {name: "前往 AI 生成", exact: true}).click();
  await expect(page.locator(".combat-designer-layout")).toHaveAttribute("data-module-view", "generation");
  const generateButton = page.getByRole("button", {name: "生成完整技能方案", exact: true});
  await expect(generateButton).toBeVisible();
  await expect(generateButton).toBeEnabled();
  await generateButton.click();
  const startRequest = await startRequestPromise;
  const requestPayload = startRequest.postDataJSON();
  expect(requestPayload).toMatchObject({
    character_id: characterId,
    brief,
    scope: ["all"],
    workflow_mode: "product_workbench_vnext",
    generation_contract: "combat_designer_v6_unified",
  });
  const startResponse = await startRequest.response();
  if (!startResponse) throw new Error("V6 generation request received no response.");
  expect(startResponse.status()).toBe(202);
  const acceptedRun = await startResponse.json();
  const runId = acceptedRun.run_id as string;
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  await expect.poll(async () => (await (await request.get(runUrl)).json()).status, {timeout: 60_000})
    .toBe("SUCCEEDED");
  await expect(page.getByTestId("v6-candidate-isolation")).toBeVisible({timeout: 30_000});

  const run = await (await request.get(runUrl)).json();
  expect(run.pipeline_version).toBe(6);
  expect(run.generation_contract).toBe("combat_designer_v6_unified");
  expect(run.workflow_mode).toBe("product_workbench_vnext");
  expect(run.stage_status.core_concept).toBe("SUCCEEDED");
  expect(run.stage_status.skill_mechanics).toBe("SUCCEEDED");
  expect(run.stage_status.initial_numeric_design).toBe("SUCCEEDED");
  expect(run.stage_status.numeric_constellations).toBe("SUCCEEDED");
  expect(run.integrated_numeric_design.status).toBe("CALIBRATED");
  expect(run.integrated_numeric_design.initial.proposal.constellations).toHaveLength(6);
  expect(run.integrated_numeric_design.initial.proposal.values.length).toBeGreaterThan(0);
  expect(run.integrated_numeric_design.calibrated.proposal.values.length).toBeGreaterThan(0);
  const stageBSkills = run.skill_proposal.skills as Record<string, {
    status: string;
    actions?: Array<{
      kind: string;
      reference_id?: string;
      resource?: {namespace?: string; id?: string};
    }>;
  }>;
  for (const slot of ["basic_attack", "passive", "e", "q", "support"]) {
    expect(stageBSkills[slot].status, `${slot} must be present in Stage B`).toBe("DEFINED");
    expect(stageBSkills[slot].actions?.length, `${slot} must include generated actions`).toBeGreaterThan(0);
  }
  expect(stageBSkills.basic_attack.actions?.some((action) =>
    action.kind === "resource_gain" && (action.reference_id ?? action.resource?.id) === "frost_momentum",
  )).toBeTruthy();
  expect(stageBSkills.e.actions?.some((action) =>
    action.kind === "resource_gain" && (action.reference_id ?? action.resource?.id) === "frost_momentum",
  )).toBeTruthy();
  expect(stageBSkills.q.actions?.some((action) =>
    action.kind === "resource_spend" && (action.reference_id ?? action.resource?.id) === "frost_momentum",
  )).toBeTruthy();
  expect(run.skill_proposal.states.length).toBeGreaterThan(0);
  const initialResourceCap = run.integrated_numeric_design.initial.proposal.values.find(
    (item: {target_id?: string; authoring_id?: string}) =>
      (item.target_id ?? item.authoring_id) === "resource_frost_momentum_cap",
  );
  expect(initialResourceCap, "Stage B initial values must bind the declared resource-cap target").toBeTruthy();
  expect(initialResourceCap.value).toBeTruthy();
  const initialTargetIds: string[] = (
    run.integrated_numeric_design.initial.proposal.values as Array<{
      target_id?: string;
      authoring_id?: string;
    }>
  ).flatMap((item) => {
    const targetId = item.target_id ?? item.authoring_id;
    return typeof targetId === "string" ? [targetId] : [];
  });
  expect(initialTargetIds).toContain("skill_basic_attack_action_time_seconds");
  expect(initialTargetIds).toContain("skill_e_cooldown_seconds");
  expect(initialTargetIds).toContain("skill_q_cooldown_seconds");
  expect(initialTargetIds.some((targetId) => targetId.startsWith("resource_basic_attack_main_"))).toBeTruthy();
  expect(initialTargetIds.some((targetId) => targetId.startsWith("resource_e_main_"))).toBeTruthy();
  expect(initialTargetIds.some((targetId) => targetId.startsWith("resource_q_main_"))).toBeTruthy();
  expect(run.audits.map((audit: {stage: string}) => audit.stage)).toEqual([
    "provider_transport_budget", "core_concept", "skill_mechanics", "initial_numeric_design", "numeric_constellations",
  ]);
  expect(requestPayload.authoring_draft_id).toBeUndefined();
  expect(requestPayload.authoring_draft_revision).toBeUndefined();
  expect(run.input_authoring_draft).toBeNull();

  const candidate = page.getByTestId("ai-proposal-preview");
  await expect(candidate).toBeVisible();
  await expect(candidate).toContainText("完整技能组");
  await expect(candidate).toContainText("普通攻击");
  await expect(candidate).toContainText("Support");
  await expect(candidate).toContainText("资源规则");
  await expect(candidate).toContainText("状态规则");
  await expect(candidate).toContainText("第 6 命座");
  await expect(page.getByTestId("integrated-numeric-design-review")).toContainText("Stage B 初始值");
  await expect(candidate.getByRole("button", {name: "接受并保存完整提案"})).toHaveCount(0);
  await expect(page.getByTestId("combat-generation-run")).toContainText("初始数值与 C1–C6");
  await expect(page.getByTestId("combat-generation-run")).toContainText("数值校准");

  const afterResponse = await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: runId},
  });
  const afterEvidence = await afterResponse.json();
  expect(afterEvidence.integrity_check).toBe("ok");
  expect(afterEvidence.run.final_kit.skills).toEqual(run.final_kit.skills);
  expect(afterEvidence.drafts.map((draft: Record<string, unknown>) => ({
    draft_id: draft.draft_id,
    revision: draft.revision,
    payload: draft.payload,
  }))).toEqual(beforeDrafts);
  expect(await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`))).json()).toBeNull();

  await page.reload();
  await expect(page.getByTestId("v6-candidate-isolation")).toBeVisible({timeout: 30_000});
  await expect(page.getByTestId("ai-proposal-preview")).toContainText("第 6 命座");
  const reviewUrl = new URL(page.url());
  reviewUrl.searchParams.set("view", "review");
  reviewUrl.searchParams.set("from", "studio");
  await page.goto(`${reviewUrl.pathname}${reviewUrl.search}`);
  await expect(page.getByRole("tab", {name: "方案审核"})).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("v6-candidate-isolation")).toBeVisible({timeout: 30_000});
  await expect(page.getByTestId("combat-selected-character").getByTestId("combat-character-context"))
    .toHaveAttribute("data-character-id", characterId);
  await page.setViewportSize({width: 1440, height: 900});
  await page.screenshot({path: evidenceScreenshot("combat-designer-v6-candidate-review.png"), fullPage: true});
  const candidateReview = page.getByTestId("ai-proposal-preview");
  await expect(candidateReview).toContainText("普通攻击");
  await expect(candidateReview).toContainText("Support");
  await expect(candidateReview).toContainText("资源规则");
  await expect(page.getByTestId("integrated-numeric-design-review")).toContainText("Stage B 初始值");
  await expect(page.getByTestId("integrated-numeric-design-review")).toContainText("Stage C 校准值");
  await candidateReview.getByRole("button", {name: "与生成前方案对比", exact: true}).click();
  const comparison = candidateReview.getByTestId("skillkit-comparison");
  await expect(comparison.locator(".combat-kit-comparison-slot")).toHaveCount(6);
  const qComparison = comparison.locator(".combat-kit-comparison-slot").filter({
    has: page.getByRole("heading", {name: "Q", exact: true}),
  });
  await expect(qComparison).toContainText("生成前方案");
  await expect(qComparison).toContainText("AI 方案");
  await page.screenshot({path: evidenceScreenshot("combat-designer-q-version-comparison.png"), fullPage: true});
  await candidateReview.getByRole("button", {name: "返回提案概览", exact: true}).click();
  const technicalDetails = candidateReview.locator(".combat-proposal-details");
  await technicalDetails.locator(":scope > summary").click();
  await expect(technicalDetails.locator(".combat-proposal-json")).toBeVisible();
  await technicalDetails.locator(":scope > summary").click();
  const restoredRun = await (await request.get(runUrl)).json();
  expect(restoredRun.run_id).toBe(runId);
  expect(restoredRun.input_authoring_draft).toEqual(run.input_authoring_draft);
  expect(restoredRun.integrated_numeric_design).toEqual(run.integrated_numeric_design);

  const acceptance = page.getByTestId("v6-candidate-acceptance");
  const beforeReviewEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: runId},
  })).json();
  // Keep this mixed-source test explicit now that complete kits prefer calibrated values.
  const defaultSource = acceptance.getByLabel("默认数值来源");
  await expect(defaultSource).toHaveValue("CALIBRATED");
  await defaultSource.selectOption("INITIAL");
  await acceptance.getByTestId("v6-check-impact").click();
  const impact = page.getByTestId("v6-candidate-impact");
  await expect(impact).toContainText("创建新的独立 Authoring Draft");
  await expect(impact).toContainText("Runtime 机制验证尚未执行");
  const changedTargetId = run.integrated_numeric_design.calibration_changes[0].target_id as string;
  const changedEntry = run.integrated_numeric_design.initial.proposal.values.find(
    (item: {target_id: string; authoring_id: string}) => (item.target_id ?? item.authoring_id) === changedTargetId,
  );
  expect(changedEntry).toBeTruthy();
  const unchangedEntry = run.integrated_numeric_design.initial.proposal.values.find(
    (item: {target_id: string; authoring_id: string}) => (item.target_id ?? item.authoring_id) !== changedTargetId,
  );
  expect(unchangedEntry).toBeTruthy();
  await expect(acceptance.getByTestId(`v6-numeric-row-${unchangedEntry.target_id ?? unchangedEntry.authoring_id}`).getByRole("combobox")).toHaveValue("INITIAL");
  await acceptance.getByTestId("v6-cancel-review").click();
  const afterCancellation = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: runId},
  })).json();
  expect(afterCancellation.integrity_check).toBe("ok");
  expect(afterCancellation.drafts).toEqual(beforeReviewEvidence.drafts);
  expect(afterCancellation.run.audits.some((audit: {stage: string}) => audit.stage === "v6_candidate_acceptance"))
    .toBeFalsy();

  await acceptance.getByTestId(`v6-numeric-row-${changedEntry.target_id ?? changedEntry.authoring_id}`).getByRole("combobox").selectOption("CALIBRATED");
  await acceptance.getByTestId("v6-check-impact").click();
  await expect(page.getByTestId("v6-candidate-impact")).toContainText("创建新的独立 Authoring Draft");
  await acceptance.getByTestId("v6-save-draft").click();
  await expect(page.getByTestId("v6-candidate-history-status")).toContainText("revision 1", {timeout: 30_000});
  const savedEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: runId},
  })).json();
  expect(savedEvidence.integrity_check).toBe("ok");
  expect(savedEvidence.run.final_kit).toEqual(run.final_kit);
  const acceptedDraft = savedEvidence.drafts.find(
    (draft: {schema_version: string}) => draft.schema_version === "combat_authoring_draft_v1",
  );
  expect(acceptedDraft).toBeTruthy();
  expect(acceptedDraft.revision).toBe(1);
  expect(Object.keys(acceptedDraft.payload.skills).sort()).toEqual(["basic_attack", "e", "passive", "q", "r", "support"]);
  expect(acceptedDraft.payload.numeric.values).toHaveLength(run.integrated_numeric_design.initial.proposal.values.length);
  expect(acceptedDraft.payload.numeric.constellations).toHaveLength(6);
  expect(acceptedDraft.payload.finalization.status).toBe("IN_PROGRESS");
  const savedNumeric = new Map(acceptedDraft.payload.numeric.values.map(
    (item: {target_id: string; authoring_id: string; value: string}) => [item.target_id ?? item.authoring_id, String(item.value)],
  ));
  const calibration = run.integrated_numeric_design.calibration_changes[0];
  expect(savedNumeric.get(calibration.target_id)).toBe(String(calibration.after));
  const unchangedTargetId = unchangedEntry.target_id ?? unchangedEntry.authoring_id;
  expect(savedNumeric.get(unchangedTargetId)).toBe(String(unchangedEntry.value));
  expect(savedNumeric.get("resource_frost_momentum_cap")).toBe(String(initialResourceCap.value));
  const acceptanceAudit = savedEvidence.run.audits.find((audit: {stage: string}) => audit.stage === "v6_candidate_acceptance");
  expect(acceptanceAudit.selection.mode).toBe("FULL");
  expect(acceptanceAudit.numeric_sources[calibration.target_id]).toBe("CALIBRATED");

  await page.reload();
  await expect(page.getByTestId("v6-candidate-history")).toBeVisible({timeout: 30_000});
  await expect(page.getByTestId("combat-ai-candidate-state")).toHaveText("AI 方案已采纳到 Draft");
  await expect(page.getByTestId("combat-module-review-status")).toContainText("已采纳的 AI 方案");
  await expect(page.getByTestId("combat-module-review-status")).not.toContainText(/待接受候选|仍与 Draft 分离|尚未采纳/);
  await expect(page.getByTestId("v6-candidate-acceptance")).toHaveCount(0);
  await expect(page.getByTestId("v6-save-draft")).toHaveCount(0);
  await expect(page.getByTestId("v6-candidate-history").getByTestId("v6-candidate-acceptance-audit")).toHaveCount(1);
  await expect(page.getByTestId("v6-candidate-history")).toBeVisible();
  await page.getByRole("tab", {name: "技能编辑"}).click();
  await expect(page.locator(".combat-authoring-draft").first()).toBeVisible({timeout: 30_000});
  const selectedCharacterContext = page.getByTestId("combat-selected-character").getByTestId("combat-character-context");
  await expect(selectedCharacterContext).toContainText(acceptedDraft.draft_id);
  await expect(selectedCharacterContext).toContainText("revision 1");
  const restoredAuthoringDraft = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${acceptedDraft.draft_id}`))).json();
  expect(restoredAuthoringDraft.revision).toBe(1);
  expect(restoredAuthoringDraft.draft.numeric).toEqual(acceptedDraft.payload.numeric);
  await page.goto(`/skills?character_id=${encodeURIComponent(characterId)}&draft_id=${encodeURIComponent(acceptedDraft.draft_id)}&view=generation&from=studio`);
  await expect(page.locator(".combat-designer-layout")).toHaveAttribute("data-module-view", "generation");
  await expect(page.getByRole("region", {name: "AI 生成任务"})).toBeVisible({timeout: 30_000});
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(acceptedDraft.draft_id);
  await expect(page.getByRole("button", {name: "为当前 Draft 生成 V6 完整候选", exact: true}))
    .toBeEnabled({timeout: 30_000});

  const boundDraft = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${acceptedDraft.draft_id}`))).json();
  const boundDraftHash = sha256Json({revision: boundDraft.revision, draft: boundDraft.draft});
  const boundRunRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"),
  );
  acceptProviderConsent(page, (message) => expect(message).toContain("最多发送 6 次"));
  await page.getByRole("button", {name: "为当前 Draft 生成 V6 完整候选", exact: true}).click();
  const boundRunRequest = await boundRunRequestPromise;
  const boundRunPayload = boundRunRequest.postDataJSON();
  expect(boundRunPayload).toMatchObject({
    generation_contract: "combat_designer_v6_unified",
    authoring_draft_id: acceptedDraft.draft_id,
    authoring_draft_revision: boundDraft.revision,
  });
  const boundRunResponse = await boundRunRequest.response();
  if (!boundRunResponse) throw new Error("Bound V6 generation request received no response.");
  const boundRunId = (await boundRunResponse.json()).run_id as string;
  expect(boundRunId).not.toBe(runId);
  const boundRunUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${boundRunId}`);
  await expect.poll(async () => (await (await request.get(boundRunUrl)).json()).status, {timeout: 60_000})
    .toBe("SUCCEEDED");
  const boundRun = await (await request.get(boundRunUrl)).json();
  expect(boundRun.input_authoring_draft).toMatchObject({draft_id: acceptedDraft.draft_id, revision: boundDraft.revision});
  const afterBoundGeneration = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${acceptedDraft.draft_id}`))).json();
  expect(sha256Json({revision: afterBoundGeneration.revision, draft: afterBoundGeneration.draft})).toBe(boundDraftHash);

  await page.goto(`/skills?character_id=${encodeURIComponent(characterId)}&draft_id=${encodeURIComponent(acceptedDraft.draft_id)}&view=review&from=studio`);
  await expect(page.getByTestId("v6-candidate-acceptance")).toBeVisible({timeout: 30_000});
  await expect(page.getByTestId("combat-ai-candidate-state")).toHaveAttribute("data-candidate-state", "REVIEWING");
  await expect(page.getByTestId("combat-ai-candidate-state")).not.toHaveText("AI 方案已采纳到 Draft");
  await page.screenshot({path: evidenceScreenshot("combat-designer-v6-partial-candidate-review.png"), fullPage: true});
  const partialAcceptance = page.getByTestId("v6-candidate-acceptance");
  await partialAcceptance.getByRole("radio", {name: "选择局部内容"}).check();
  await partialAcceptance.getByLabel("采纳技能 Support").check();
  await partialAcceptance.getByTestId("v6-check-impact").click();
  const supportImpact = page.getByTestId("v6-candidate-impact");
  await expect(supportImpact.getByRole("alert")).toHaveCount(0);
  await expect(supportImpact).toContainText("Support技能");
  const saveSupport = partialAcceptance.getByTestId("v6-save-draft");
  expect(await saveSupport.isEnabled(), await supportImpact.innerText()).toBe(true);
  const draftBeforeSupport = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${acceptedDraft.draft_id}`))).json();
  await saveSupport.click();
  const partialAcceptanceAudit = partialAcceptance.getByTestId("v6-candidate-acceptance-audit");
  await partialAcceptanceAudit.locator(":scope > summary").click();
  await expect(partialAcceptanceAudit).toContainText("revision 1 → 2");
  await expect(page.getByTestId("combat-ai-candidate-state")).toHaveAttribute("data-candidate-state", "PARTIALLY_APPLIED");
  await expect(page.getByTestId("persisted-v6-candidate")).toContainText("AI 方案部分采纳");
  await expect(page.getByTestId("persisted-v6-candidate")).not.toContainText("AI 技能方案已采纳到 Draft");
  await expect(page.getByTestId("combat-module-review-status")).toContainText("部分采纳的 AI 方案");
  await expect(page.getByTestId("v6-skill-review-support")).toHaveAttribute("data-candidate-acceptance", "APPLIED");
  await expect(page.getByTestId("v6-skill-review-e")).toHaveAttribute("data-candidate-acceptance", "PENDING");
  await expect(partialAcceptance.getByLabel("采纳技能 Support")).toBeChecked();
  await expect(partialAcceptance.getByLabel("采纳技能 Support")).toBeDisabled();
  await expect(partialAcceptance.getByLabel("采纳技能 E")).not.toBeChecked();
  await expect(partialAcceptance.getByLabel("采纳技能 E")).toBeEnabled();
  await expect(partialAcceptance.getByTestId("v6-check-impact")).toBeDisabled();
  await page.screenshot({path: evidenceScreenshot("combat-designer-v6-partially-applied.png"), fullPage: true});
  const partialEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: boundRunId},
  })).json();
  expect(partialEvidence.integrity_check).toBe("ok");
  const partialDraft = partialEvidence.drafts.find((draft: {draft_id: string}) => draft.draft_id === acceptedDraft.draft_id);
  expect(partialDraft.revision).toBe(draftBeforeSupport.revision + 1);
  expect(partialDraft.payload.skills.support.typed_mechanic).toEqual(boundRun.skill_proposal.skills.support);
  for (const slot of ["basic_attack", "passive", "e", "q", "r"]) {
    expect(partialDraft.payload.skills[slot]).toEqual(draftBeforeSupport.draft.skills[slot]);
  }
  const partialAudit = partialEvidence.run.audits.find((audit: {stage: string}) => audit.stage === "v6_candidate_acceptance");
  expect(partialAudit.selection).toMatchObject({mode: "PARTIAL", skill_slots: ["support"]});
  writeFileSync(evidenceScreenshot("combat-designer-partial-acceptance-sqlite.json"), JSON.stringify({
    character_id: characterId,
    prior_full_run_id: runId,
    partial_run_id: boundRunId,
    integrity_check: partialEvidence.integrity_check,
    draft_id: partialDraft.draft_id,
    from_revision: draftBeforeSupport.revision,
    to_revision: partialDraft.revision,
    acceptance_selection: partialAudit.selection,
    saved_support_mechanic_sha256: sha256Json(partialDraft.payload.skills.support.typed_mechanic),
    candidate_support_mechanic_sha256: sha256Json(boundRun.skill_proposal.skills.support),
    unchanged_skill_slots: ["basic_attack", "passive", "e", "q", "r"],
  }, null, 2));

  const draftAfterSupport = await (await request.get(fakeApi(`/api/combat-designer/authoring-drafts/${acceptedDraft.draft_id}`))).json();
  const latestParams = new URLSearchParams({
    character_id: characterId,
    generation_contract: "combat_designer_v6_unified",
    source_fingerprint: boundRun.source_fingerprint,
    authoring_draft_id: acceptedDraft.draft_id,
  });
  const latestRunResponse = await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/latest?${latestParams}`));
  expect(latestRunResponse.ok()).toBeTruthy();
  const latestRun = await latestRunResponse.json();
  expect(latestRun.run_id).toBe(boundRunId);
  expect(latestRun.candidate_recovery).toMatchObject({status: "ACCEPTED", draft_id: acceptedDraft.draft_id});
  const latestAcceptance = [...latestRun.audits].reverse().find((audit: {stage: string; outcome: string}) =>
    audit.stage === "v6_candidate_acceptance" && audit.outcome === "SUCCEEDED",
  );
  expect(latestAcceptance.selection).toMatchObject({mode: "PARTIAL", skill_slots: ["support"]});
  const stateBeforeFreshContext = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: boundRunId},
  })).json();
  expect(page.isClosed()).toBe(false);
  await page.context().close();
  expect(page.isClosed()).toBe(true);

  const freshContext = await browser.newContext({baseURL: "http://127.0.0.1:3100"});
  try {
    const freshPage = await freshContext.newPage();
    await configureIsolatedPage(freshPage);
    await freshPage.goto(`/skills?character_id=${encodeURIComponent(characterId)}&draft_id=${encodeURIComponent(acceptedDraft.draft_id)}&view=review&from=studio`);
    await expect(freshPage.getByTestId("combat-selected-character").getByTestId("combat-character-context"))
      .toContainText(`Draft ${acceptedDraft.draft_id}`, {timeout: 30_000});
    const restoredCandidatePanel = freshPage.locator('[data-testid="v6-candidate-acceptance"], [data-testid="v6-candidate-history"]');
    await expect(restoredCandidatePanel).toBeVisible({timeout: 30_000});
    await expect(restoredCandidatePanel).toHaveAttribute("data-run-id", boundRunId);
    await expect(restoredCandidatePanel).toHaveAttribute("data-acceptance-state", "PARTIAL");
    await expect(freshPage.getByTestId("combat-ai-candidate-state")).toHaveAttribute("data-candidate-state", "PARTIALLY_APPLIED");
    await expect(freshPage.getByTestId("combat-ai-candidate-state")).not.toHaveText("AI 方案已采纳到 Draft");
    await expect(freshPage.getByTestId("v6-skill-review-support")).toHaveAttribute("data-candidate-acceptance", "APPLIED");
    await expect(freshPage.getByTestId("v6-skill-review-e")).toHaveAttribute("data-candidate-acceptance", "PENDING");
    await expect(freshPage.getByTestId("v6-candidate-acceptance").getByLabel("采纳技能 E")).toBeEnabled();
    await expect(restoredCandidatePanel.getByTestId("v6-candidate-acceptance-audit")).toContainText(/局部采纳.*技能 Support/);
    await freshPage.screenshot({path: evidenceScreenshot("combat-designer-partial-run-fresh-context.png"), fullPage: true});

    const stateAfterFreshContext = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
      params: {character_id: characterId, run_id: boundRunId},
    })).json();
    expect(stateAfterFreshContext.integrity_check).toBe("ok");
    expect(stateAfterFreshContext.run.audits).toEqual(stateBeforeFreshContext.run.audits);
    const persistedDraftAfterFreshContext = stateAfterFreshContext.drafts.find((draft: {draft_id: string}) => draft.draft_id === acceptedDraft.draft_id);
    expect(persistedDraftAfterFreshContext.revision).toBe(partialDraft.revision);
    expect(persistedDraftAfterFreshContext.payload).toEqual(partialDraft.payload);
    await freshPage.reload();
    const reloadedPartialPanel = freshPage.getByTestId("v6-candidate-acceptance");
    await expect(reloadedPartialPanel).toHaveAttribute("data-run-id", boundRunId, {timeout: 30_000});
    await expect(freshPage.getByTestId("combat-ai-candidate-state")).toHaveAttribute("data-candidate-state", "PARTIALLY_APPLIED");
    await expect(freshPage.getByTestId("v6-skill-review-support")).toHaveAttribute("data-candidate-acceptance", "APPLIED");
    await expect(freshPage.getByTestId("v6-skill-review-e")).toHaveAttribute("data-candidate-acceptance", "PENDING");

    // Explicit history selection remains pinned to its own Run even while discovery returns the newer partial Run.
    let releaseLatestDiscovery = () => {};
    const latestDiscoveryGate = new Promise<void>((resolveGate) => { releaseLatestDiscovery = resolveGate; });
    await freshPage.route("**/api/combat-designer/ai/generation-runs/latest**", async (route) => {
      await latestDiscoveryGate;
      await route.fallback();
    });
    const latestRequest = freshPage.waitForRequest((browserRequest) =>
      browserRequest.method() === "GET"
      && new URL(browserRequest.url()).pathname.endsWith("/api/combat-designer/ai/generation-runs/latest"),
    );
    const latestResponse = freshPage.waitForResponse((response) =>
      response.request().method() === "GET"
      && new URL(response.url()).pathname.endsWith("/api/combat-designer/ai/generation-runs/latest"),
    );
    await freshPage.goto(`/skills?character_id=${encodeURIComponent(characterId)}&draft_id=${encodeURIComponent(acceptedDraft.draft_id)}&run_id=${encodeURIComponent(runId)}&view=review&from=studio`);
    const historicalPanel = freshPage.getByTestId("v6-candidate-history");
    await expect(historicalPanel).toBeVisible({timeout: 30_000});
    await expect(historicalPanel).toHaveAttribute("data-run-id", runId);
    await expect(historicalPanel.getByTestId("v6-candidate-acceptance-audit")).toContainText("完整采纳");
    await expect(historicalPanel.getByTestId("v6-candidate-acceptance-audit")).not.toContainText("局部采纳 · 技能 Support");
    await historicalPanel.getByTestId("v6-candidate-acceptance-audit").locator(":scope > summary").click();
    releaseLatestDiscovery();
    expect((await latestResponse).ok()).toBeTruthy();
    await expect(historicalPanel).toHaveAttribute("data-run-id", runId);
    expect(new URL(freshPage.url()).searchParams.get("run_id")).toBe(runId);

    // Removing the explicit historical selection returns to scoped default discovery, not sessionStorage's old Run.
    await freshPage.goto(`/skills?character_id=${encodeURIComponent(characterId)}&draft_id=${encodeURIComponent(acceptedDraft.draft_id)}&view=review&from=studio`);
    await expect(freshPage.getByTestId("v6-candidate-acceptance")).toHaveAttribute("data-run-id", boundRunId, {timeout: 30_000});

    const editedAfterAcceptance = {
      ...draftAfterSupport.draft,
      mechanism_notes: [...draftAfterSupport.draft.mechanism_notes, "E2E 外部修订，用于验证候选 CAS 保护。"],
    };
    const externalEdit = await request.put(fakeApi(`/api/combat-designer/authoring-drafts/${acceptedDraft.draft_id}`), {
      data: {expected_revision: draftAfterSupport.revision, draft: editedAfterAcceptance},
    });
    expect(externalEdit.ok()).toBeTruthy();
    await freshPage.reload();
    await expect(freshPage.getByTestId("v6-candidate-isolation").getByRole("alert"))
      .toContainText("最近一次采纳后再次变化");
    await expect(freshPage.getByTestId("combat-ai-candidate-state")).toHaveAttribute("data-candidate-state", "STALE");
    await freshPage.getByTestId("v6-candidate-acceptance").getByLabel("采纳技能 E").check();
    const staleImpactResponsePromise = freshPage.waitForResponse((response) =>
      response.request().method() === "POST"
      && new URL(response.url()).pathname.endsWith("/authoring-draft/candidate-impact"),
    );
    await freshPage.getByTestId("v6-candidate-acceptance").getByTestId("v6-check-impact").click();
    const staleImpactResponse = await staleImpactResponsePromise;
    expect(staleImpactResponse.status()).toBe(200);
    const staleImpact = await staleImpactResponse.json();
    expect(staleImpact.draft_state).toBe("STALE");
    expect(staleImpact.blockers[0].code).toBe("V6_CANDIDATE_STALE");
    await expect(freshPage.getByTestId("v6-candidate-impact")).toContainText("候选来源修订与当前 Draft 不一致");
    await expect(freshPage.getByTestId("v6-candidate-acceptance").getByTestId("v6-save-draft")).toBeDisabled();
  } finally {
    await freshContext.close();
  }
});

test("V6 saved Draft can revise a single skill and recover its review", async ({page, request}) => {
  const brief = "V6_NEW_CHARACTER_E2E：创建用于验证单技能修订的合成人物。";
  const {characterId, kit} = await prepareNewWorkspace(page, brief);
  const started = await request.post(fakeApi("/api/combat-designer/ai/generation-runs"), {
    data: {character_id: characterId, current_kit: kit, brief, scope: ["all"], workflow_mode: "product_workbench_vnext", generation_contract: "combat_designer_v6_unified"},
  });
  expect(started.status()).toBe(202);
  const {run_id: runId} = await started.json();
  const runPath = `/api/combat-designer/ai/generation-runs/${runId}`;
  const readRun = async () => (await request.get(fakeApi(runPath))).json();
  await expect.poll(async () => (await readRun()).status, {timeout: 30_000}).toBe("SUCCEEDED");
  const generated = await readRun();
  const apply = await request.post(fakeApi(`${runPath}/authoring-draft/apply-candidate`), {
    data: {expected_draft_revision: null, selection: {mode: "FULL", numeric_source_default: "INITIAL"}},
  });
  expect(apply.status(), await apply.text()).toBe(200);
  const {draft: original} = await apply.json();
  const draftUrl = fakeApi(`/api/combat-designer/authoring-drafts/${original.draft_id}`);
  await page.goto(`/skills?character_id=${characterId}&draft_id=${original.draft_id}&run_id=${runId}&view=review&skill=sk-e&from=studio`);
  const panel = page.getByTestId("saved-skill-revision");
  await expect(panel).toBeVisible();
  await panel.getByLabel("修订目标").selectOption("e");
  await panel.getByLabel("修改要求").fill("离线验收：调整 E 说明，保留机制。");
  const generateRevision = panel.getByRole("button", {name: "生成修订提案"});
  await expect(generateRevision).toBeEnabled();
  acceptProviderConsent(page, (message) => expect(message).toContain("最多 2 次逻辑调用"));
  const [proposalResponse] = await Promise.all([
    page.waitForResponse((response) => new URL(response.url()).pathname === `${runPath}/authoring-draft/propose-skill`),
    generateRevision.click(),
  ]);
  expect(proposalResponse.status(), await proposalResponse.text()).toBe(200);
  expect(proposalResponse.request().postDataJSON()).toMatchObject({slot: "e", draft_id: original.draft_id, expected_revision: original.revision, authorized_provider_call: true});
  const proposal = await proposalResponse.json();
  await expect(panel).toHaveAttribute("data-run-id", runId);
  await expect(panel).toHaveAttribute("data-proposal-id", proposal.attempt_id);
  const diff = panel.getByTestId("saved-skill-revision-diff");
  await expect(diff).toContainText("隔离测试：修订后的 E 技能说明。");
  await expect(diff.getByRole("note")).toContainText("不会增加 Runtime 行为");
  const pending = await (await request.get(draftUrl)).json();
  expect(pending.revision).toBe(original.revision);
  expect(pending.draft).toEqual(original.draft);

  await page.reload();
  await expect(diff).toContainText("隔离测试：修订后的 E 技能说明。");
  const typedReview = diff.getByTestId("v6-typed-review");
  await expect(typedReview.getByTestId("typed-review-current-status")).toContainText("待审核");
  await expect(diff.getByTestId("apply-skill-revision")).toBeDisabled();
  await typedReview.getByLabel("审核结论").selectOption("MAPPED");
  const mapping = typedReview.getByTestId("typed-review-mapping");
  await mapping.getByLabel("文案中的玩法效果").fill("E 的既有直接命中动作按当前 Typed 结构执行。");
  const typedPath = mapping.locator('input[type="checkbox"]').first();
  await expect(typedPath).toBeVisible();
  await typedPath.check();
  await mapping.getByLabel("映射依据").fill("已核对提案中的结构化动作字段与该效果一致。");
  await typedReview.getByTestId("save-typed-review").click();
  await expect(typedReview.getByTestId("typed-review-current-status")).toContainText("玩法效果已映射到 Typed 机制");
  await page.reload();
  await expect(typedReview.getByTestId("typed-review-current-status")).toContainText("玩法效果已映射到 Typed 机制");
  await expect(diff.getByTestId("apply-skill-revision")).toBeEnabled();
  await panel.screenshot({path: evidenceScreenshot("v6-single-skill-revision-review.png")});
  const [saveResponse] = await Promise.all([
    page.waitForResponse((response) => response.request().method() === "PUT" && new URL(response.url()).pathname === `${runPath}/authoring-draft`),
    diff.getByRole("button", {name: "采纳并保存技能修订"}).click(),
  ]);
  expect(saveResponse.status(), await saveResponse.text()).toBe(200);
  expect(saveResponse.request().postDataJSON()).toMatchObject({accepted_skill_proposal_id: proposal.attempt_id});

  await page.reload();
  await expect(page.getByLabel("E创作描述", {exact: true})).toHaveValue("隔离测试：修订后的 E 技能说明。");
  await expect(panel.getByTestId("recent-applied-change")).toContainText(original.draft.skills.e.description);
  await expect(panel.getByTestId("recent-applied-change").getByTestId("applied-typed-review"))
    .toContainText("玩法效果已映射到 Typed 机制");
  const sqlite = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {params: {character_id: characterId, run_id: runId}})).json();
  expect(sqlite.integrity_check).toBe("ok");
  const persisted = sqlite.drafts.find((draft: {draft_id: string}) => draft.draft_id === original.draft_id);
  expect(persisted.revision).toBe(original.revision + 1);
  expect(sqlite.run.run_id).toBe(runId);
  const persistedReviewAudit = sqlite.run.audits.find((audit: {attempt_id: string}) => audit.attempt_id === proposal.attempt_id);
  expect(persistedReviewAudit.typed_text_review.status).toBe("MAPPED");
  writeFileSync(evidenceScreenshot("v6-typed-review-gate-sqlite-proof.json"), JSON.stringify({
    synthetic_fixture: true,
    character_id: characterId,
    run_id: runId,
    draft_id: original.draft_id,
    proposal_attempt_id: proposal.attempt_id,
    sqlite_integrity_check: sqlite.integrity_check,
    run_status: sqlite.run.status,
    draft_revision_before: original.revision,
    draft_revision_after: persisted.revision,
    review_status: persistedReviewAudit.typed_text_review.status,
    review_draft_revision: persistedReviewAudit.typed_text_review.draft_revision,
    review_source_fingerprint: persistedReviewAudit.typed_text_review.source_fingerprint,
    proposal_applied: persistedReviewAudit.proposal_applied,
  }, null, 2), "utf8");
  const saved = await (await request.get(draftUrl)).json();
  // The unchanged Program is rebound to the revised skill's source digest.
  expect(saved.typed_mechanic_sync.generic_program).toBe("CURRENT");
  expect(persisted.payload.typed_mechanic_source_fingerprint).not.toBe(original.draft.typed_mechanic_source_fingerprint);
  expect(persisted.payload).toEqual({
    ...original.draft,
    typed_mechanic_source_fingerprint: saved.draft.typed_mechanic_source_fingerprint,
    skills: {...original.draft.skills, e: proposal.skill},
  });
  const after = await readRun();
  expect(after.skill_proposal).toEqual(generated.skill_proposal);
  expect(after.final_kit).toEqual(generated.final_kit);
  expect(after.recent_authoring_change).toMatchObject({target_slot: "e", applied_draft_revision: persisted.revision});
  expect(after.provider_transport_budget.used).toBe(generated.provider_transport_budget.used + 1);
});

test("V6 text claims without Typed effects require a persisted human decision", async ({page, request}) => {
  const brief = "V6_TYPED_REVIEW_GATE_E2E：创建用于审核未结构化玩法文案的合成人物。";
  const {characterId, kit} = await prepareNewWorkspace(page, brief);
  const started = await request.post(fakeApi("/api/combat-designer/ai/generation-runs"), {
    data: {character_id: characterId, current_kit: kit, brief, scope: ["all"], workflow_mode: "product_workbench_vnext", generation_contract: "combat_designer_v6_unified"},
  });
  expect(started.status()).toBe(202);
  const {run_id: runId} = await started.json();
  const runPath = `/api/combat-designer/ai/generation-runs/${runId}`;
  const readRun = async () => (await request.get(fakeApi(runPath))).json();
  await expect.poll(async () => (await readRun()).status, {timeout: 30_000}).toBe("SUCCEEDED");
  const initialRun = await readRun();
  const applied = await request.post(fakeApi(`${runPath}/authoring-draft/apply-candidate`), {
    data: {expected_draft_revision: null, selection: {mode: "FULL", numeric_source_default: "INITIAL"}},
  });
  expect(applied.status(), await applied.text()).toBe(200);
  const {draft: original} = await applied.json();
  const draftUrl = fakeApi(`/api/combat-designer/authoring-drafts/${original.draft_id}`);
  await page.goto(`/skills?character_id=${characterId}&draft_id=${original.draft_id}&run_id=${runId}&view=review&skill=sk-e&from=studio`);
  const panel = page.getByTestId("saved-skill-revision");
  await expect(panel).toBeVisible();
  await panel.getByLabel("修订目标").selectOption("e");
  await panel.getByLabel("修改要求").fill("V6_TYPED_REVIEW_GATE_E2E");
  acceptProviderConsent(page, (message) => expect(message).toContain("最多 2 次逻辑调用"));
  const [proposalResponse] = await Promise.all([
    page.waitForResponse((response) => new URL(response.url()).pathname === `${runPath}/authoring-draft/propose-skill`),
    panel.getByRole("button", {name: "生成修订提案"}).click(),
  ]);
  expect(proposalResponse.status(), await proposalResponse.text()).toBe(200);
  const proposal = await proposalResponse.json();
  expect(proposal.skill.description).toContain("再次命中可以提前引爆");
  expect(proposal.skill.description).toContain("返还此次消耗的全部资源");
  expect(proposal.skill.typed_mechanic.actions).toEqual(original.draft.skills.e.typed_mechanic.actions);
  expect(proposal.typed_text_review.status).toBe("PENDING");
  await page.reload();
  const diff = panel.getByTestId("saved-skill-revision-diff");
  await expect(diff).toContainText("再次命中可以提前引爆");
  await expect(diff.getByTestId("typed-review-current-status")).toContainText("待审核");
  await expect(diff.getByTestId("apply-skill-revision")).toBeDisabled();
  await panel.screenshot({path: evidenceScreenshot("v6-unmapped-prose-pending-review.png")});

  const directApply = await request.put(fakeApi(`${runPath}/authoring-draft`), {
    data: {draft_id: original.draft_id, expected_revision: original.revision, accepted_skill_proposal_id: proposal.attempt_id},
  });
  expect(directApply.status()).toBe(409);
  expect((await directApply.json()).error.message).toContain("尚未审核");

  const review = diff.getByTestId("v6-typed-review");
  await review.getByLabel("审核结论").selectOption("UNVERIFIED");
  await review.getByLabel("审核依据或待解决问题").fill("文案声称二次命中引爆并返还资源，但提案 Typed actions 中没有相应触发与返还动作。");
  await review.getByTestId("save-typed-review").click();
  await expect(review.getByTestId("typed-review-current-status")).toContainText("仍有未验证效果");
  await panel.screenshot({path: evidenceScreenshot("v6-unmapped-prose-unverified-review.png")});
  await page.reload();
  await expect(diff.getByTestId("typed-review-current-status")).toContainText("仍有未验证效果");
  await expect(diff.getByTestId("apply-skill-revision")).toBeDisabled();
  const blocked = await request.put(fakeApi(`${runPath}/authoring-draft`), {
    data: {draft_id: original.draft_id, expected_revision: original.revision, accepted_skill_proposal_id: proposal.attempt_id},
  });
  expect(blocked.status()).toBe(409);
  expect((await blocked.json()).error.message).toContain("未验证的玩法效果");
  const unchanged = await (await request.get(draftUrl)).json();
  expect(unchanged.revision).toBe(original.revision);
  expect(unchanged.draft).toEqual(original.draft);
  expect((await readRun()).skill_proposal).toEqual(initialRun.skill_proposal);
});

test("V6 single-skill revision exposes shared-state blockers and does not claim prose is executable", async ({page, request}) => {
  const brief = "V6_SHARED_REVISION_E2E：创建用于共享状态保护验收的合成人物。";
  const {characterId, kit} = await prepareNewWorkspace(page, brief);
  const started = await request.post(fakeApi("/api/combat-designer/ai/generation-runs"), {
    data: {character_id: characterId, current_kit: kit, brief, scope: ["all"], workflow_mode: "product_workbench_vnext", generation_contract: "combat_designer_v6_unified"},
  });
  expect(started.status()).toBe(202);
  const {run_id: runId} = await started.json();
  const runPath = `/api/combat-designer/ai/generation-runs/${runId}`;
  const readRun = async () => (await request.get(fakeApi(runPath))).json();
  await expect.poll(async () => (await readRun()).status, {timeout: 30_000}).toBe("SUCCEEDED");
  const generated = await readRun();
  const apply = await request.post(fakeApi(`${runPath}/authoring-draft/apply-candidate`), {
    data: {expected_draft_revision: null, selection: {mode: "FULL", numeric_source_default: "INITIAL"}},
  });
  expect(apply.status(), await apply.text()).toBe(200);
  const {draft: original} = await apply.json();
  const draftUrl = fakeApi(`/api/combat-designer/authoring-drafts/${original.draft_id}`);
  await page.goto(`/skills?character_id=${characterId}&draft_id=${original.draft_id}&view=review&skill=sk-e&from=studio`);
  const panel = page.getByTestId("saved-skill-revision");
  await expect(panel).toBeVisible();
  const proposalResponse = await request.post(fakeApi(`${runPath}/authoring-draft/propose-skill`), {
    data: {
      draft_id: original.draft_id,
      expected_revision: original.revision,
      slot: "e",
      instruction: "离线验收：移除 E 的共享状态动作。",
      request_id: "a764a764a764a764a764a764a764a764",
      authorized_provider_call: true,
    },
  });
  expect(proposalResponse.status(), await proposalResponse.text()).toBe(200);
  const proposal = await proposalResponse.json();
  expect(proposal.scope_conflicts.length).toBeGreaterThan(0);
  const scopeConflict = proposal.scope_conflicts[0];
  // The proposal is persisted on the Run. Reload before asserting the UI's
  // recovery path so this case does not race the separate browser readiness
  // state used by the live Provider consent button.
  await page.reload();
  const diff = panel.getByTestId("saved-skill-revision-diff");
  await expect(diff.getByRole("note")).toContainText("不会增加 Runtime 行为");
  await expect(diff.getByTestId("skill-revision-scope-conflict")).toContainText(scopeConflict.reference_label);
  const skillLabels: Record<string, string> = {basic_attack: "普通攻击", passive: "被动", e: "E", q: "Q", support: "Support", r: "R"};
  for (const dependentSlot of scopeConflict.dependent_skill_slots as string[]) {
    await expect(diff.getByTestId("skill-revision-scope-conflict")).toContainText(skillLabels[dependentSlot]);
  }
  await expect(diff.getByTestId("skill-revision-scope-conflict")).toContainText("联合设计审核");
  await expect(diff.getByRole("button", {name: "采纳并保存技能修订"})).toBeDisabled();

  const blocked = await request.put(fakeApi(`${runPath}/authoring-draft`), {
    data: {draft_id: original.draft_id, expected_revision: original.revision, accepted_skill_proposal_id: proposal.attempt_id},
  });
  expect(blocked.status()).toBe(409);
  expect((await blocked.json()).error.message).toContain("联合设计审核");
  const unchanged = await (await request.get(draftUrl)).json();
  expect(unchanged.revision).toBe(original.revision);
  expect(unchanged.draft).toEqual(original.draft);
  expect((await readRun()).skill_proposal).toEqual(generated.skill_proposal);
});

for (const changingSelection of [false, true]) {
  test(`creative writeback syncs once with ${changingSelection ? "a pending navigation" : "the active draft"}`, async ({page, request}) => {
    test.setTimeout(60_000);
    const fixture = await (await request.get(fakeApi("/__test__/mechanic-recovery/fixture"))).json();
    const path = `/api/combat-designer/authoring-drafts/${fixture.draft_id}`;
    const draft = await (await request.get(fakeApi(path))).json();
    const finalized = {...draft, creative_finalized: true, creative_status: "FINALIZED"};
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => {
      if (message.text().includes("Maximum update depth")) errors.push(message.text());
    });
    await page.route(`**${path}`, (route) => route.fulfill({json: finalized}));
    await page.route(`**${path}/publish-creative-design`, async (route) => {
      expect(route.request().postDataJSON().expected_revision).toBe(draft.revision);
      if (changingSelection) {
        // The URL may already have changed before the old panel unmounts.
        // Its parent must not reselect that draft or keep retrying its notice.
        await page.evaluate(() => {
          const url = new URL(location.href);
          url.searchParams.delete("draft_id");
          history.replaceState(history.state, "", url);
        });
      }
      await route.fulfill({json: {
        ...finalized, revision: draft.revision + 1, canon_publication_status: "CREATIVE_DESIGN_WRITTEN",
      }});
    });
    await page.goto(`/skills?character_id=${fixture.character_id}&draft_id=${fixture.draft_id}&view=review&from=studio`);
    const button = page.getByTestId("publish-creative-design-to-canon");
    const discovery = page.getByTestId("combat-ai-candidate-state");
    await expect(button).toBeVisible({timeout: 25_000});
    await expect(discovery).toHaveAttribute("data-discovery-state", "loaded");
    const writes = recordPageWrites(page);
    let rosterReads = 0;
    let lookups = 0;
    page.on("request", (req) => {
      const pathname = new URL(req.url()).pathname;
      if (pathname === "/api/combat-designer/characters") rosterReads++;
      if (pathname.endsWith("/generation-runs/latest")) lookups++;
    });
    acceptProviderConsent(page);
    await button.click();
    await expect(button).toContainText("重新同步到正式角色库");
    await expect(page.getByLabel("创作定稿与 Runtime 状态")).toContainText(`修订 ${draft.revision + 1}`);
    await expect.poll(() => rosterReads).toBe(1);
    await expect.poll(() => lookups).toBe(1);
    await expect(discovery).toHaveAttribute("data-discovery-state", "loaded");
    expect(new URL(page.url()).searchParams.get("draft_id")).toBe(changingSelection ? null : fixture.draft_id);
    expect(writes).toEqual([`POST ${path}/publish-creative-design`]);
    expect(errors).toEqual([]);
    expect([rosterReads, lookups]).toEqual([1, 1]);
  });
}

test("pending VNext Stage B mechanics block V6 regeneration until explicitly saved", async ({page, request}) => {
  test.setTimeout(180_000);
  const characterId = "char_combat_review_e2e";
  const seedBrief = "V6_DRAFT_BINDING_GATE：生成一份带有待审核 Stage B 机制的 VNext 草稿。";
  const {runId: sourceRunId} = await startProductForCanonRole(page, request, characterId, seedBrief);
  const sourceRun = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${sourceRunId}`))).json();
  expect(sourceRun.pipeline_version).toBe(5);
  const linkedDraft = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${sourceRunId}/authoring-draft`))).json();
  expect(linkedDraft).toBeTruthy();
  const sourceDraftUrl = fakeApi(`/api/combat-designer/authoring-drafts/${linkedDraft.draft_id}`);
  const draftBefore = await (await request.get(sourceDraftUrl)).json();
  const callsBefore = await (await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls"))).json();

  let runCreationRequests = 0;
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs")) {
      runCreationRequests += 1;
    }
  });
  await page.goto(`/skills?character_id=${encodeURIComponent(characterId)}&draft_id=${encodeURIComponent(linkedDraft.draft_id)}&view=generation&from=studio`);
  await expect(page.getByTestId("combat-generation-start")).toBeVisible({timeout: 30_000});
  const boundDraftGeneration = page.getByRole("button", {name: "为当前 Draft 生成 V6 完整候选", exact: true});
  await expect(boundDraftGeneration).toBeDisabled();
  await expect(page.getByTestId("v6-bound-draft-generation").getByRole("status"))
    .toContainText("待确认的机制修改");
  expect(runCreationRequests).toBe(0);
  const callsAfter = await (await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls"))).json();
  expect(callsAfter.calls).toBe(callsBefore.calls);
  const draftAfter = await (await request.get(sourceDraftUrl)).json();
  expect(draftAfter.revision).toBe(draftBefore.revision);
  expect(draftAfter.draft).toEqual(draftBefore.draft);

  const nextAction = page.locator(".combat-current-task");
  await expect(nextAction).toHaveAttribute("data-next-action", "REVIEW_AUTHORING_MECHANICS");
  await nextAction.getByRole("button", {name: "审核 Stage B 结构化候选"}).click();
  const authoringEditor = page.getByLabel("可编辑创作草稿");
  await authoringEditor.locator('[data-product-step="skills"]').click();
  await authoringEditor.getByLabel("确认全部 AI 预填技能机制").check();
  const stateConfirmation = authoringEditor.getByLabel("确认 AI 预填的全部状态来源");
  if (await stateConfirmation.count()) await stateConfirmation.check();
  const mechanicSaveResponse = page.waitForResponse((response) =>
    response.request().method() === "PUT"
    && response.url().endsWith(`/generation-runs/${sourceRunId}/authoring-draft`),
  );
  await authoringEditor.getByRole("button", {name: "保存创作草稿", exact: true}).click();
  expect((await mechanicSaveResponse).ok()).toBeTruthy();
  await expect(nextAction).toHaveAttribute("data-next-action", "COMPLETE_AUTHORING_MECHANICS", {timeout: 30_000});

  const reviewedDraft = await (await request.get(sourceDraftUrl)).json();
  expect(reviewedDraft.revision).toBe(draftBefore.revision + 1);
  const callsBeforeV6 = await (await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls"))).json();
  await page.getByRole("tab", {name: "AI 生成"}).click();
  const v6Generation = page.getByRole("button", {name: "为当前 Draft 生成 V6 完整候选", exact: true});
  await expect(v6Generation).toBeEnabled({timeout: 30_000});
  const v6RunRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"),
  );
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 6 次"));
  await v6Generation.click();
  const v6RunRequest = await v6RunRequestPromise;
  const v6Payload = v6RunRequest.postDataJSON();
  expect(v6Payload).toMatchObject({
    generation_contract: "combat_designer_v6_unified",
    authoring_draft_id: linkedDraft.draft_id,
    authoring_draft_revision: reviewedDraft.revision,
  });
  const v6Response = await v6RunRequest.response();
  if (!v6Response) throw new Error("V6 regeneration request did not return a response.");
  const v6RunId = (await v6Response.json()).run_id as string;
  const v6RunUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${v6RunId}`);
  await expect.poll(async () => (await (await request.get(v6RunUrl)).json()).status, {timeout: 60_000})
    .toBe("SUCCEEDED");
  const v6Run = await (await request.get(v6RunUrl)).json();
  expect(v6Run.input_authoring_draft).toMatchObject({draft_id: linkedDraft.draft_id, revision: reviewedDraft.revision});
  const draftAfterV6Generation = await (await request.get(sourceDraftUrl)).json();
  expect(draftAfterV6Generation.revision).toBe(reviewedDraft.revision);
  const callsAfterV6 = await (await request.get(fakeApi("/__test__/mechanic-recovery/provider-calls"))).json();
  expect(callsAfterV6.calls).toBeGreaterThan(callsBeforeV6.calls);

  await page.goto(`/skills?character_id=${encodeURIComponent(characterId)}&draft_id=${encodeURIComponent(linkedDraft.draft_id)}&view=review&from=studio`);
  await expect(page.getByTestId("combat-character-context")).toContainText(`Draft ${linkedDraft.draft_id}`, {timeout: 30_000});
  await expect(page.getByTestId("combat-character-context")).toContainText(`revision ${reviewedDraft.revision}`);
  await expect(page.getByTestId("v6-candidate-acceptance")).toBeVisible({timeout: 30_000});
  const v6Acceptance = page.getByTestId("v6-candidate-acceptance");
  await v6Acceptance.getByRole("radio", {name: "选择局部内容"}).check();
  await v6Acceptance.getByLabel("采纳技能 E").check();
  const impactResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname.endsWith("/authoring-draft/candidate-impact"),
  );
  await v6Acceptance.getByTestId("v6-check-impact").click();
  const impactResponse = await impactResponsePromise;
  expect(impactResponse.ok()).toBeTruthy();
  const blockedImpact = page.getByTestId("v6-candidate-impact");
  await expect(blockedImpact.getByRole("alert")).toContainText("q");
  await expect(blockedImpact).toContainText("resource");
  await expect(v6Acceptance.getByTestId("v6-save-draft")).toBeDisabled();
  await blockedImpact.screenshot({path: evidenceScreenshot("combat-designer-v6-dependency-block-panel.png")});
  await page.setViewportSize({width: 1280, height: 800});
  await page.screenshot({path: evidenceScreenshot("combat-designer-v6-dependency-block.png"), fullPage: true});
});

test("Tang Qi's first-creation brief reaches V6 and remains isolated from the saved draft", async ({page, request}) => {
  const characterId = "char_launch_001";
  const brief = [
    "CREATIVE_BRIEF_PROVIDER_ECHO：唐栖是刚取得正式资格的城市协理人，反应快、讲流程，习惯先确认责任边界，也害怕自己的疏忽让别人承担后果。",
    "设计为 A 级协击辅助，核心是她亲自走通并确认的短行动链；通过明确交接帮助主角队友接续行动，不要变成传送、导航或强迫队友行动。",
    "普通攻击、被动、E、Q 与 Support 的玩法应有清晰分工，支持不同队友配合；命名避免套用常见冰霜词根，语言自然、易识别，并体现她爱做记录、重视承诺的性格。",
  ].join("\n\n");
  const briefDigest = createHash("sha256").update(brief, "utf8").digest("hex");
  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  const sidebar = page.locator(".combat-designer-sidebar");
  const briefInput = sidebar.getByLabel("角色战斗设计要求");
  const initialGenerate = sidebar.getByRole("button", {name: "生成完整技能方案", exact: true});
  await expect(briefInput).toBeVisible();
  await expect(initialGenerate).toBeDisabled();
  await briefInput.fill(brief);
  await expect(initialGenerate).toBeEnabled();
  const beforeEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId},
  })).json();
  expect(beforeEvidence.drafts).toEqual([]);

  const firstRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"),
  );
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 6 次"));
  await initialGenerate.click();
  const firstRequest = await firstRequestPromise;
  expect(firstRequest.postDataJSON()).toMatchObject({
    character_id: characterId,
    brief,
    scope: ["all"],
    workflow_mode: "product_workbench_vnext",
    generation_contract: "combat_designer_v6_unified",
  });
  const firstResponse = await firstRequest.response();
  if (!firstResponse) throw new Error("Initial creative brief request received no response.");
  const firstRunId = (await firstResponse.json()).run_id as string;
  await expect.poll(async () => (await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${firstRunId}`))).json()).status, {timeout: 30000})
    .toBe("SUCCEEDED");
  await expect(page.getByTestId("v6-candidate-isolation")).toBeVisible({timeout: 30000});
  const generatedCandidate = page.getByTestId("ai-proposal-preview");
  await expect(generatedCandidate).toBeVisible();
  await expect(generatedCandidate).toContainText("完整技能组");
  await expect(generatedCandidate).toContainText("第 6 命座");
  await expect(generatedCandidate.getByRole("button", {name: "接受并保存完整提案"})).toHaveCount(0);

  const firstRun = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${firstRunId}`))).json();
  expect(firstRun.pipeline_version).toBe(6);
  expect(firstRun.generation_contract).toBe("combat_designer_v6_unified");
  expect(firstRun.brief).toBe(brief);
  expect(firstRun.core_proposal.team_synergy.effect).toBe(`FAKE_BRIEF_SHA256:${briefDigest}`);
  expect(firstRun.stage_status.initial_numeric_design).toBe("SUCCEEDED");
  expect(firstRun.stage_status.numeric_constellations).toBe("SUCCEEDED");
  expect(firstRun.integrated_numeric_design.status).toBe("CALIBRATED");
  expect(firstRun.integrated_numeric_design.initial.proposal.constellations).toHaveLength(6);
  expect(firstRun.audits.map((audit: {stage: string}) => audit.stage)).toEqual([
    "core_concept", "skill_mechanics", "initial_numeric_design", "numeric_constellations",
  ]);
  expect(firstRun.input_authoring_draft).toBeNull();
  const firstDraftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${firstRunId}/authoring-draft`);
  const firstDraft = await (await request.get(firstDraftUrl)).json();
  expect(firstDraft).toBeNull();
  const firstEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: firstRunId},
  })).json();
  expect(firstEvidence.integrity_check).toBe("ok");
  expect(firstEvidence.drafts).toEqual(beforeEvidence.drafts);

  const revisedBrief = `${brief}\n\n补充：Support 要突出协作中的知情与可撤回，避免所有技能都围绕同一个词反复命名。`;
  await briefInput.fill(revisedBrief);
  await briefInput.blur();
  const revisedGenerate = sidebar.getByRole("button", {name: "按新要求生成完整候选", exact: true});
  await expect(revisedGenerate).toBeEnabled();
  const revisedRequestPromise = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"),
  );
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 6 次"));
  await revisedGenerate.click();
  const revisedRequest = await revisedRequestPromise;
  expect(revisedRequest.postDataJSON().brief).toBe(revisedBrief);
  expect(revisedRequest.postDataJSON().generation_contract).toBe("combat_designer_v6_unified");
  const revisedResponse = await revisedRequest.response();
  if (!revisedResponse) throw new Error("Revised creative brief request received no response.");
  const revisedRunId = (await revisedResponse.json()).run_id as string;
  expect(revisedRunId).not.toBe(firstRunId);
  await expect.poll(async () => (await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${revisedRunId}`))).json()).status, {timeout: 30000})
    .toBe("SUCCEEDED");
  const revisedRun = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${revisedRunId}`))).json();
  expect(revisedRun.pipeline_version).toBe(6);
  expect(revisedRun.input_authoring_draft).toBeNull();
  expect(await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${revisedRunId}/authoring-draft`))).json()).toBeNull();
  const revisedEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: revisedRunId},
  })).json();
  expect(revisedEvidence.integrity_check).toBe("ok");
  expect(revisedEvidence.drafts).toEqual(beforeEvidence.drafts);

  await page.evaluate((id) => window.localStorage.removeItem(`combat-designer-creative-brief:${id}`), characterId);
  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  await expect(page.locator(".combat-designer-sidebar").getByLabel("角色战斗设计要求")).toHaveValue(revisedBrief, {timeout: 30000});
  await expect(page.getByTestId("v6-candidate-isolation")).toBeVisible();
  await expect(page.getByTestId("ai-proposal-preview")).toContainText("第 6 命座");
});

async function completeConstellationsIfNeeded(page: import("@playwright/test").Page) {
  if (await page.locator(".combat-current-task").getAttribute("data-next-action") !== "CONTINUE_AUTHORING_CONSTELLATIONS") return;
  acceptProviderConsent(page, (message) => {
    expect(message).toContain("C1–C6 命座");
    expect(message).toContain("最多调用模型 1 次");
  });
  await page.getByRole("button", {name: "生成六命座", exact: true}).click();
  const proposal = page.getByTestId("authoring-proposal-diff");
  await expect(proposal).toContainText("命座效果6", {timeout: 20000});
  await proposal.getByRole("button", {name: "接受并保存六命座"}).click();
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_NUMERIC");
}

test("accepting an E proposal replaces that slot, saves once, and validates automatically", async ({page, request}) => {
  const characterId = "char_office_006";
  await page.goto(`/skills?character_id=${characterId}`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  await expect(page.locator(".combat-context-readiness")).toContainText("AI 人物设定上下文");

  const initialCharacter = await (await request.get(fakeApi(`/api/combat-designer/characters/${characterId}`))).json();
  await expect(page.locator(".combat-context-readiness")).toContainText(`当前角色：${initialCharacter.display_name}`);
  await page.goto("/skills");
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  await expect(page.locator(".combat-context-readiness")).toContainText(`当前角色：${initialCharacter.display_name}`);
  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
  await expect(page.locator(".combat-context-readiness")).toContainText(`当前角色：${initialCharacter.display_name}`);
  const initialDrafts = await (await request.get(fakeApi("/api/combat-designer/drafts"))).json();
  let existingDraft = initialDrafts.drafts
    .filter((item: {character_id: string}) => item.character_id === characterId)
    .sort((left: {revision: number}, right: {revision: number}) => right.revision - left.revision)[0];
  if (!existingDraft) {
    const createdResponse = await request.post(fakeApi("/api/combat-designer/drafts"), {
      data: {kit: initialCharacter.kit, source_fingerprint: initialCharacter.source_fingerprint},
    });
    expect(createdResponse.status()).toBe(201);
    existingDraft = await createdResponse.json();
    await page.reload();
    await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId, {timeout: 20000});
    await expect(page.locator(".combat-context-readiness")).toContainText("AI 人物设定上下文");
  }
  let beforeKit = initialCharacter.kit;
  if (existingDraft) {
    await page.getByLabel("打开已保存的战斗设计草稿").selectOption(`skillkit:${existingDraft.draft_id}`);
    await expect(page.getByText(/已打开技能组草稿/)).toBeVisible();
    await expect(page.locator(".combat-context-readiness")).toContainText("AI 人物设定上下文");
    await expect(page.locator(".combat-context-readiness")).toContainText(`当前角色：${initialCharacter.display_name}`);
    beforeKit = existingDraft.kit;
  }

  await page.locator(".combat-ai-advanced > summary").click();
  await page.getByLabel("角色战斗设计要求").fill("只调整 E 的描述与机制表达；其他技能和数值保持不变。");
  await page.getByLabel("AI 修改范围").selectOption("skills.e");
  let aiRequests = 0;
  let draftWrites = 0;
  let acceptDialogs = 0;
  page.on("request", (browserRequest) => {
    const path = new URL(browserRequest.url()).pathname;
    if (browserRequest.method() === "POST" && path === "/api/combat-designer/ai/generate") aiRequests += 1;
    if (["POST", "PUT"].includes(browserRequest.method()) && path.startsWith("/api/combat-designer/drafts")) draftWrites += 1;
  });
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  await page.getByRole("button", {name: "修改E", exact: true}).click();
  const proposal = page.getByTestId("ai-proposal-preview");
  await expect(proposal).toBeVisible({timeout: 20000});
  await expect(proposal).toContainText("Fake Provider E replacement");
  expect(aiRequests).toBe(1);

  await proposal.getByRole("button", {name: "与当前技能组对比"}).click();
  const comparison = proposal.getByLabel("技能组对比");
  await expect(comparison).toBeVisible();
  await expect(comparison.locator("section.combat-kit-comparison-slot")).toHaveCount(6);
  await expect(comparison.getByText("当前设计").first()).toBeVisible();
  await expect(comparison.getByText("AI 方案").first()).toBeVisible();
  await expect(comparison.locator('section[data-change="changed"]').first()).toBeVisible();
  await expect(comparison).toContainText("变化字段：");
  await proposal.getByRole("button", {name: "返回提案概览"}).click();
  await expect(comparison).toHaveCount(0);
  await expect(proposal).toContainText("Fake Provider E replacement");

  page.on("dialog", async (dialog) => {
    acceptDialogs += 1;
    await dialog.dismiss();
  });
  const saveResponse = page.waitForResponse((response) =>
    ["POST", "PUT"].includes(response.request().method())
    && new URL(response.url()).pathname.startsWith("/api/combat-designer/drafts"),
  );
  const evaluationResponse = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/evaluate",
  );
  await page.getByRole("button", {name: "接受并保存E", exact: true}).click();
  const [savedResponse, checkedResponse] = await Promise.all([saveResponse, evaluationResponse]);
  expect(savedResponse.ok()).toBeTruthy();
  expect(checkedResponse.ok()).toBeTruthy();
  const checked = await checkedResponse.json();
  expect(checked.structure_status).toBe("INVALID");
  expect(checked.findings.some((finding: {field_path?: string}) => finding.field_path === "skills.basic_attack")).toBeTruthy();
  expect(acceptDialogs).toBe(0);
  expect(draftWrites).toBe(1);
  await expect(proposal).toHaveCount(0);
  const acceptanceStatus = page.getByRole("status").filter({hasText: "E已替换并自动保存"});
  await expect(acceptanceStatus).toContainText("仍有");
  await expect(acceptanceStatus).toContainText("必备技能尚未形成可审核的设计");

  const savedDrafts = await (await request.get(fakeApi("/api/combat-designer/drafts"))).json();
  const savedDraft = savedDrafts.drafts
    .filter((item: {character_id: string}) => item.character_id === characterId)
    .sort((left: {revision: number}, right: {revision: number}) => right.revision - left.revision)[0];
  expect(savedDraft).toBeTruthy();
  expect(savedDraft.kit.skills.e.description).toBe("Fake Provider E replacement");
  expect(savedDraft.kit.skills.q).toEqual(beforeKit.skills.q);
  expect(savedDraft.kit.skills.support).toEqual(beforeKit.skills.support);
  expect(savedDraft.review).toMatchObject({structure_status: "INVALID", status: "REVIEW_REQUIRED"});

  const characterAfter = await (await request.get(fakeApi(`/api/combat-designer/characters/${characterId}`))).json();
  expect(characterAfter.kit).toEqual(initialCharacter.kit);
});

test("saved full SkillKit Draft supports scoped E rewrite and survives reload", async ({page, request}) => {
  page.setDefaultTimeout(30_000);
  const characterId = "char_combat_review_e2e";
  const characterUrl = fakeApi(`/api/combat-designer/characters/${characterId}`);
  const initialCharacter = await (await request.get(characterUrl)).json();
  const createdResponse = await request.post(fakeApi("/api/combat-designer/drafts"), {
    data: {kit: initialCharacter.kit, source_fingerprint: initialCharacter.source_fingerprint},
  });
  expect(createdResponse.status()).toBe(201);
  const createdDraft = await createdResponse.json();
  const draftUrl = fakeApi(`/api/combat-designer/drafts/${createdDraft.draft_id}`);

  await page.goto(`/skills?character_id=${encodeURIComponent(characterId)}&draft_id=${encodeURIComponent(createdDraft.draft_id)}`);
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId);
  await expect(page.getByLabel("打开已保存的战斗设计草稿")).toHaveValue(`skillkit:${createdDraft.draft_id}`);
  await expect(page.getByLabel("打开已保存的战斗设计草稿")).toBeVisible();
  const advanced = page.locator(".combat-ai-advanced");
  if (!(await advanced.evaluate((element) => (element as HTMLDetailsElement).open))) {
    await advanced.locator(":scope > summary").click();
  }
  await page.getByLabel("角色战斗设计要求").fill("只重写 E；普攻、被动、Q、Support 和 R 保持原样。");
  await page.getByLabel("AI 修改范围").selectOption("skills.e");
  await expect(advanced.locator("button.combat-ai-submit")).toHaveAccessibleName("修改E");
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  const proposalResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/ai/generate",
  );
  await advanced.locator("button.combat-ai-submit").click();
  expect((await proposalResponsePromise).ok()).toBeTruthy();
  const proposal = page.getByTestId("ai-proposal-preview");
  await expect(proposal).toBeVisible();
  await expect(proposal.getByLabel("E修改前后对比")).toContainText("Fake Provider E replacement");

  const unchangedDraft = await (await request.get(draftUrl)).json();
  expect(unchangedDraft.revision).toBe(1);
  expect(unchangedDraft.kit).toEqual(createdDraft.kit);
  const saveResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "PUT"
    && new URL(response.url()).pathname === `/api/combat-designer/drafts/${createdDraft.draft_id}`,
  );
  const evaluationResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/evaluate",
  );
  await proposal.getByRole("button", {name: "接受并保存E", exact: true}).click();
  const [saveResponse, evaluationResponse] = await Promise.all([saveResponsePromise, evaluationResponsePromise]);
  expect(saveResponse.ok()).toBeTruthy();
  expect(evaluationResponse.ok()).toBeTruthy();
  const saved = await (await request.get(draftUrl)).json();
  expect(saved.revision).toBe(2);
  expect(saved.kit.skills.e.description).toBe("Fake Provider E replacement");
  for (const slot of ["basic_attack", "passive", "q", "support", "r"]) {
    expect(saved.kit.skills[slot]).toEqual(createdDraft.kit.skills[slot]);
  }
  const finalCharacter = await (await request.get(characterUrl)).json();
  expect(finalCharacter).toEqual(initialCharacter);

  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId);
  await expect(page.getByLabel("打开已保存的战斗设计草稿")).toHaveValue(`skillkit:${createdDraft.draft_id}`);
  await page.getByRole("tab", {name: "技能编辑"}).click();
  await page.getByRole("button", {name: /^E/}).click();
  await expect(page.getByLabel("技能描述")).toHaveValue("Fake Provider E replacement");
});

test("full SkillKit review persists through Next, FastAPI, SQLite, and browser reload", async ({page, request}, testInfo) => {
  // The UI must reach the isolated FastAPI through the configured Next rewrite,
  // rather than the shared page.route API forwarder used by older browser cases.
  // This scenario includes two full fake generation runs plus save, reload, and CAS review.
  test.setTimeout(60_000);
  await page.unroute("**/api/**");
  page.setDefaultTimeout(30_000);
  const characterId = "char_combat_full_review_e2e";
  const brief = "合成完整技能组验收：核对完整生成、逐槽审核、E 局部改写与并发保护。";
  const canonUrl = fakeApi(`/api/combat-designer/characters/${characterId}`);
  const initialCanonResponse = await request.get(canonUrl);
  expect(initialCanonResponse.ok()).toBeTruthy();
  const initialCanon = await initialCanonResponse.json();
  const canonContentDigest = sha256Json(initialCanon);
  const originalSkillKitDigest = sha256Json(initialCanon.kit);
  const initialEvidenceResponse = await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId},
  });
  expect(initialEvidenceResponse.ok()).toBeTruthy();
  const initialEvidence = await initialEvidenceResponse.json();
  expect(initialEvidence.storage).toBe("sqlite_file");
  expect(initialEvidence.integrity_check).toBe("ok");
  expect(initialEvidence.drafts).toEqual([]);

  await page.goto(`/skills?character_id=${encodeURIComponent(characterId)}`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId);
  const advanced = page.locator(".combat-ai-advanced");
  if (!(await advanced.evaluate((element) => (element as HTMLDetailsElement).open))) {
    await advanced.locator(":scope > summary").click();
  }
  await page.getByLabel("角色战斗设计要求").fill(brief);
  await page.getByLabel("AI 修改范围").selectOption("all");

  const createRunResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/ai/generation-runs",
  );
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 6 次"));
  const fullGenerationButton = advanced.locator("button.combat-ai-submit");
  await expect(fullGenerationButton).toHaveAccessibleName("生成完整技能组");
  await fullGenerationButton.click();
  const createRunResponse = await createRunResponsePromise;
  expect(createRunResponse.status()).toBe(202);
  const generationRequest = createRunResponse.request().postDataJSON() as {
    character_id: string;
    workflow_mode?: string;
  };
  expect(generationRequest.character_id).toBe(characterId);
  expect(generationRequest.workflow_mode).toBeUndefined();
  const acceptedRun = await createRunResponse.json();
  const runId = acceptedRun.run_id as string;
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  await expect.poll(async () => (await (await request.get(runUrl)).json()).status, {timeout: 60_000})
    .not.toMatch(/QUEUED|RUNNING/);
  const completedRun = await (await request.get(runUrl)).json();
  expect(completedRun.status, JSON.stringify(completedRun.error)).toBe("SUCCEEDED");
  expect(completedRun.workflow_mode).toBe("legacy_full");
  expect(completedRun.final_kit.character_id).toBe(characterId);
  expect(Object.keys(completedRun.final_kit.skills).sort()).toEqual([
    "basic_attack", "e", "passive", "q", "r", "support",
  ]);
  expect(completedRun.generation_base_kit).toEqual(initialCanon.kit);
  expect(completedRun.audits.length).toBeGreaterThanOrEqual(3);
  expect(completedRun.pipeline_version).toBe(5);
  expect(completedRun.integrated_numeric_design.status).toBe("CALIBRATED");
  expect(completedRun.integrated_numeric_design.initial.source_stage).toBe("stage_b");
  expect(completedRun.integrated_numeric_design.calibrated.source_stage).toBe("stage_c");
  expect(completedRun.integrated_numeric_design.initial.proposal.values.length).toBeGreaterThan(0);

  const runEvidenceResponse = await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: runId},
  });
  expect(runEvidenceResponse.ok()).toBeTruthy();
  const runEvidence = await runEvidenceResponse.json();
  expect(runEvidence.storage).toBe("sqlite_file");
  expect(runEvidence.integrity_check).toBe("ok");
  expect(runEvidence.run.status).toBe("SUCCEEDED");
  expect(runEvidence.run.final_kit).toEqual(completedRun.final_kit);
  expect(runEvidence.run.base_kit.skills).toEqual(initialCanon.kit.skills);
  expect(runEvidence.run.audit_count).toBeGreaterThanOrEqual(3);
  expect(runEvidence.drafts).toHaveLength(1);
  const authoringDraftBeforeAccept = runEvidence.drafts[0];
  expect(authoringDraftBeforeAccept.schema_version).toBe("combat_authoring_draft_v1");

  await expect(page.getByTestId("ai-proposal-preview")).toBeVisible({timeout: 30_000});
  const proposal = page.getByTestId("ai-proposal-preview");
  await expect(proposal).toContainText(completedRun.final_kit.skills.basic_attack.name);
  const integratedReview = proposal.getByTestId("integrated-numeric-design-review");
  await expect(integratedReview).toBeVisible();
  await expect(integratedReview.getByRole("columnheader", {name: "Stage B 初始值"})).toBeVisible();
  await expect(integratedReview.getByRole("columnheader", {name: "Stage C 校准值"})).toBeVisible();
  await expect(integratedReview.getByRole("heading", {name: "Stage B 命座设计"})).toBeVisible();
  await expect(integratedReview.getByText(/C1 ·/)).toBeVisible();
  await expect(integratedReview.getByText(/C6 ·/)).toBeVisible();
  expect(await integratedReview.locator("tbody tr").count()).toBe(completedRun.integrated_numeric_design.initial.proposal.values.length);
  const draftWritesDuringRestore: string[] = [];
  const recordDraftRestoreWrite = (browserRequest: import("@playwright/test").Request) => {
    const path = new URL(browserRequest.url()).pathname;
    if (browserRequest.method() !== "GET"
      && (path.startsWith("/api/combat-designer/drafts")
        || path.startsWith("/api/combat-designer/authoring-drafts"))) {
      draftWritesDuringRestore.push(`${browserRequest.method()} ${path}`);
    }
  };
  page.on("request", recordDraftRestoreWrite);
  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId);
  const restoredProposal = page.getByTestId("ai-proposal-preview");
  await expect(restoredProposal).toBeVisible({timeout: 30_000});
  expect(draftWritesDuringRestore).toEqual([]);
  page.off("request", recordDraftRestoreWrite);
  const restoredRunId = await page.evaluate((id) => sessionStorage.getItem(`combat-skillkit-generation:${id}`), characterId);
  expect(restoredRunId).toBe(runId);
  await restoredProposal.getByRole("button", {name: "与生成前方案对比", exact: true}).click();
  const comparison = restoredProposal.getByTestId("skillkit-comparison");
  await expect(comparison.locator(".combat-kit-comparison-slot")).toHaveCount(6);
  await expect(comparison.locator(".combat-ai-scope-diff article").first()).toContainText("生成前方案");
  await expect(comparison).toContainText(initialCanon.kit.skills.basic_attack.name as string);
  await restoredProposal.getByRole("button", {name: "返回提案概览", exact: true}).click();

  const savedDraftResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/drafts",
  );
  const saveEvaluationResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/evaluate",
  );
  await restoredProposal.getByRole("button", {name: "接受并保存完整提案", exact: true}).click();
  const [savedDraftResponse, saveEvaluationResponse] = await Promise.all([
    savedDraftResponsePromise,
    saveEvaluationResponsePromise,
  ]);
  expect(savedDraftResponse.status()).toBe(201);
  expect(saveEvaluationResponse.ok()).toBeTruthy();
  const savedDraft = await savedDraftResponse.json();
  const draftId = savedDraft.draft_id as string;
  expect(savedDraft.character_id).toBe(characterId);
  expect(savedDraft.revision).toBe(1);
  expect(savedDraft.review_state).toBe("REVIEW_REQUIRED");
  expect(savedDraft.kit.skills.basic_attack.level_scaling)
    .toEqual(completedRun.final_kit.skills.basic_attack.level_scaling);
  await expect(page.getByLabel("打开已保存的战斗设计草稿")).toHaveValue(`skillkit:${draftId}`);
  const savedDraftUrl = fakeApi(`/api/combat-designer/drafts/${draftId}`);
  const savedDraftRead = await (await request.get(savedDraftUrl)).json();
  expect(savedDraftRead.kit).toEqual(savedDraft.kit);
  const afterAcceptEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: runId},
  })).json();
  expect(afterAcceptEvidence.integrity_check).toBe("ok");
  expect(afterAcceptEvidence.drafts).toHaveLength(2);
  const savedSkillKitEvidence = afterAcceptEvidence.drafts.find(
    (item: {schema_version: string}) => item.schema_version === "combat-skillkit/2.0",
  );
  const preservedAuthoringEvidence = afterAcceptEvidence.drafts.find(
    (item: {schema_version: string}) => item.schema_version === "combat_authoring_draft_v1",
  );
  expect(savedSkillKitEvidence).toMatchObject({
    draft_id: draftId,
    schema_version: "combat-skillkit/2.0",
    revision: 1,
    review_state: "REVIEW_REQUIRED",
    payload: savedDraft.kit,
  });
  expect(preservedAuthoringEvidence).toMatchObject({
    draft_id: authoringDraftBeforeAccept.draft_id,
    revision: authoringDraftBeforeAccept.revision,
    payload: authoringDraftBeforeAccept.payload,
  });
  expect(afterAcceptEvidence.run.final_kit).toEqual(completedRun.final_kit);

  const openAdvanced = async () => {
    if (!(await advanced.evaluate((element) => (element as HTMLDetailsElement).open))) {
      await advanced.locator(":scope > summary").click();
    }
  };
  await openAdvanced();
  await page.getByLabel("AI 修改范围").selectOption("skills.e");
  await expect(advanced.locator("button.combat-ai-submit")).toHaveAccessibleName("修改E");
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  const localEProposalResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/ai/generate",
  );
  await advanced.locator("button.combat-ai-submit").click();
  const localEProposalResponse = await localEProposalResponsePromise;
  expect(localEProposalResponse.ok()).toBeTruthy();
  const eProposal = page.getByTestId("ai-proposal-preview");
  await expect(eProposal).toBeVisible();
  await expect(eProposal.getByLabel("E修改前后对比")).toContainText("Fake Provider E replacement");
  const unchangedBeforeEAccept = await (await request.get(savedDraftUrl)).json();
  expect(unchangedBeforeEAccept.revision).toBe(1);
  expect(unchangedBeforeEAccept.kit.skills.e.description).toBe(savedDraft.kit.skills.e.description);

  const eSaveResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "PUT"
    && new URL(response.url()).pathname === `/api/combat-designer/drafts/${draftId}`,
  );
  const eEvaluationResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/evaluate",
  );
  await eProposal.getByRole("button", {name: "接受并保存E", exact: true}).click();
  const [eSaveResponse, eEvaluationResponse] = await Promise.all([
    eSaveResponsePromise,
    eEvaluationResponsePromise,
  ]);
  expect(eSaveResponse.ok()).toBeTruthy();
  expect(eEvaluationResponse.ok()).toBeTruthy();
  const afterEEdit = await (await request.get(savedDraftUrl)).json();
  expect(afterEEdit.revision).toBe(2);
  expect(afterEEdit.kit.skills.e.description).toBe("Fake Provider E replacement");
  for (const slot of ["basic_attack", "passive", "q", "support", "r"]) {
    expect(afterEEdit.kit.skills[slot]).toEqual(savedDraft.kit.skills[slot]);
  }
  const afterEEditEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: runId},
  })).json();
  const savedERevision = afterEEditEvidence.drafts.find(
    (item: {schema_version: string}) => item.schema_version === "combat-skillkit/2.0",
  );
  expect(savedERevision.revision).toBe(2);
  expect(savedERevision.payload).toEqual(afterEEdit.kit);

  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId);
  await expect(page.getByLabel("打开已保存的战斗设计草稿")).toHaveValue(`skillkit:${draftId}`);
  await page.getByRole("tab", {name: "技能编辑"}).click();
  await page.getByRole("button", {name: /^E/}).click();
  await expect(page.getByLabel("技能描述")).toHaveValue("Fake Provider E replacement");

  await openAdvanced();
  await page.getByLabel("角色战斗设计要求").fill(brief);
  await page.getByLabel("AI 修改范围").selectOption("all");
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 6 次"));
  const secondRunResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/combat-designer/ai/generation-runs",
  );
  await expect(advanced.locator("button.combat-ai-submit")).toHaveAccessibleName("生成完整技能组");
  await advanced.locator("button.combat-ai-submit").click();
  const secondRunResponse = await secondRunResponsePromise;
  expect(secondRunResponse.status()).toBe(202);
  const secondRunId = ((await secondRunResponse.json()) as {run_id: string}).run_id;
  const secondRunUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${secondRunId}`);
  await expect.poll(async () => (await (await request.get(secondRunUrl)).json()).status, {timeout: 60_000})
    .not.toMatch(/QUEUED|RUNNING/);
  const secondRun = await (await request.get(secondRunUrl)).json();
  expect(secondRun.status, JSON.stringify(secondRun.error)).toBe("SUCCEEDED");
  // The backend reads Canon as its compile base for a formal character. The UI
  // must prefer its exact request-time saved-draft snapshot for comparison.
  expect(secondRun.generation_base_kit).toEqual(initialCanon.kit);
  const browserBaseline = await page.evaluate((id) => {
    const value = sessionStorage.getItem(`combat-skillkit-generation:${id}:review-baseline`);
    return value ? JSON.parse(value) as {run_id: string; kit: unknown} : null;
  }, secondRunId);
  expect(browserBaseline).toEqual({run_id: secondRunId, kit: afterEEdit.kit});
  const secondProposal = page.getByTestId("ai-proposal-preview");
  await expect(secondProposal).toBeVisible({timeout: 30_000});
  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId);
  await expect(page.getByLabel("打开已保存的战斗设计草稿")).toHaveValue(`skillkit:${draftId}`);
  await expect(secondProposal).toBeVisible({timeout: 30_000});
  await secondProposal.getByRole("button", {name: "与生成前方案对比", exact: true}).click();
  await expect(secondProposal.getByTestId("skillkit-comparison")).toContainText("Fake Provider E replacement");
  await secondProposal.getByRole("button", {name: "返回提案概览", exact: true}).click();

  const concurrentKit = JSON.parse(JSON.stringify(afterEEdit.kit)) as typeof afterEEdit.kit;
  concurrentKit.skills.passive.description = "并发修改：此版本必须保留。";
  const concurrentSave = await request.put(savedDraftUrl, {
    data: {expected_revision: afterEEdit.revision, kit: concurrentKit},
  });
  expect(concurrentSave.status()).toBe(200);
  const concurrentRecord = await concurrentSave.json();
  expect(concurrentRecord.revision).toBe(3);

  const conflictingAccept = page.waitForResponse((response) =>
    response.request().method() === "PUT"
    && new URL(response.url()).pathname === `/api/combat-designer/drafts/${draftId}`,
  );
  await secondProposal.getByRole("button", {name: "接受并保存完整提案", exact: true}).click();
  const conflictResponse = await conflictingAccept;
  expect(conflictResponse.status()).toBe(409);
  await expect(page.getByTestId("ai-proposal-preview")).toBeVisible();
  const conflictRead = await (await request.get(savedDraftUrl)).json();
  expect(conflictRead.revision).toBe(3);
  expect(conflictRead.kit.skills.passive.description).toBe("并发修改：此版本必须保留。");
  const beforeDiscardEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: secondRunId},
  })).json();
  const beforeDiscardDrafts = beforeDiscardEvidence.drafts;
  await page.getByRole("button", {name: "丢弃提案", exact: true}).click();
  await expect(page.getByTestId("ai-proposal-preview")).toHaveCount(0);
  const afterDiscardEvidence = await (await request.get(fakeApi("/__test__/combat-review/sqlite-evidence"), {
    params: {character_id: characterId, run_id: secondRunId},
  })).json();
  expect(afterDiscardEvidence.integrity_check).toBe("ok");
  expect(afterDiscardEvidence.drafts).toEqual(beforeDiscardDrafts);
  expect((await (await request.get(savedDraftUrl)).json()).kit).toEqual(concurrentRecord.kit);
  const finalCanon = await (await request.get(canonUrl)).json();
  expect(finalCanon).toEqual(initialCanon);

  const finalSkillKitEvidence = afterDiscardEvidence.drafts.find(
    (item: {schema_version: string}) => item.schema_version === "combat-skillkit/2.0",
  );
  const finalAuthoringEvidence = afterDiscardEvidence.drafts.find(
    (item: {draft_id: string}) => item.draft_id === authoringDraftBeforeAccept.draft_id,
  );
  expect(finalSkillKitEvidence).toBeTruthy();
  expect(finalAuthoringEvidence).toBeTruthy();
  await testInfo.attach("combat-review-persistence-evidence.json", {
    contentType: "application/json",
    body: JSON.stringify({
      character_id: characterId,
      original_skillkit_sha256: originalSkillKitDigest,
      canon_sha256_before: canonContentDigest,
      canon_sha256_after: sha256Json(finalCanon),
      run: {
        run_id: runId,
        status: completedRun.status,
        audit_count: runEvidence.run.audit_count,
        final_skillkit_sha256: sha256Json(runEvidence.run.final_kit),
      },
      preserved_authoring_draft: {
        draft_id: finalAuthoringEvidence.draft_id,
        revision: finalAuthoringEvidence.revision,
        unchanged_from_before_accept: finalAuthoringEvidence.draft_id === authoringDraftBeforeAccept.draft_id
          && finalAuthoringEvidence.revision === authoringDraftBeforeAccept.revision
          && sha256Json(finalAuthoringEvidence.payload) === sha256Json(authoringDraftBeforeAccept.payload),
      },
      skillkit_draft: {
        draft_id: finalSkillKitEvidence.draft_id,
        accepted_revision: savedDraft.revision,
        after_scoped_e_revision: afterEEdit.revision,
        after_concurrent_edit_revision: conflictRead.revision,
        accepted_skillkit_sha256: sha256Json(savedDraft.kit),
        after_scoped_e_skillkit_sha256: sha256Json(afterEEdit.kit),
        concurrent_revision_retained_after_discard: sha256Json(conflictRead.kit)
          === sha256Json(concurrentRecord.kit),
      },
      revision_conflict_status: conflictResponse.status(),
      final_sqlite_integrity_check: afterDiscardEvidence.integrity_check,
      canon_unchanged: sha256Json(finalCanon) === canonContentDigest,
    }, null, 2),
  });
});

test("name candidates stay readable with long explanations on desktop and mobile", async ({page}) => {
  await startProductFromWorkspace(page, "技能命名布局回归：名称与解释应分开呈现。");
  const panel = await openAuthoringDraft(page);
  await panel.locator('[data-product-step="skills"]').click();
  await panel.locator(".combat-authoring-skill-rail button").nth(2).click();

  const longRationale = `PERSONALITY_MECHANIC_${"unbrokenexplanation".repeat(9)}`;
  const longThemeAssociation = `ROLE_VOICE_${"unbrokenassociation".repeat(7)}`;
  await page.route("**/api/combat-designer/ai/generation-runs/**/authoring-draft/propose-name", async (route) => {
    const incoming = new URL(route.request().url());
    const response = await route.fetch({url: fakeApi(`${incoming.pathname}${incoming.search}`)});
    const proposal = await response.json();
    proposal.proposal.items[0].candidates[0].rationale = longRationale;
    proposal.proposal.items[0].candidates[0].theme_association = longThemeAssociation;
    await route.fulfill({response, body: JSON.stringify(proposal)});
  });

  acceptProviderConsent(page, (message) => {
    expect(message).toContain("E 技能名称");
    expect(message).toContain("最多调用模型 2 次");
  });
  await panel.getByRole("button", {name: "AI 重新命名"}).click();
  const proposal = panel.getByTestId("authoring-name-proposal-e");
  await expect(proposal).toBeVisible({timeout: 20000});
  await expect(proposal.locator(".combat-name-candidate")).toHaveCount(3);

  for (const viewport of [{width: 1440, height: 900}, {width: 390, height: 844}]) {
    await page.setViewportSize(viewport);
    const geometry = await proposal.locator(".combat-name-candidate").first().evaluate((label) => {
      const input = label.querySelector("input");
      const copy = label.querySelector(":scope > span");
      const row = label.closest(".combat-name-candidate-option") ?? label;
      const bounds = (element: Element | null) => {
        const rect = element?.getBoundingClientRect();
        return rect ? {width: rect.width, height: rect.height} : {width: 0, height: 0};
      };
      return {
        radio: bounds(input),
        copy: bounds(copy),
        row: bounds(row),
        rowClientWidth: row.clientWidth,
        rowScrollWidth: row.scrollWidth,
      };
    });
    expect(geometry.radio.width).toBeLessThanOrEqual(20);
    expect(geometry.copy.width).toBeGreaterThan(100);
    expect(geometry.row.height).toBeLessThan(180);
    expect(geometry.rowScrollWidth).toBeLessThanOrEqual(geometry.rowClientWidth + 1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
    await expect(proposal.getByRole("button", {name: "应用并保存此名称"})).toBeVisible();

    const explanationToggle = proposal.locator(".combat-name-candidate-explanation-toggle").first();
    const explanation = proposal.locator(".combat-name-candidate-explanation").first();
    await expect(explanationToggle).toHaveAttribute("aria-expanded", "false");
    await expect(explanation).toBeHidden();
    await explanationToggle.click();
    await expect(explanation).toContainText(longThemeAssociation);
    await expect(explanation).toContainText(longRationale);
    const expanded = await explanation.evaluate((element) => ({
      clientWidth: element.clientWidth,
      scrollWidth: element.scrollWidth,
      writingMode: getComputedStyle(element).writingMode,
    }));
    expect(expanded.scrollWidth).toBeLessThanOrEqual(expanded.clientWidth + 1);
    expect(expanded.writingMode).toBe("horizontal-tb");
    await explanationToggle.click();
    await expect(explanation).toBeHidden();
  }
});

test("group name suggestions can be accepted one slot at a time and recover after reload", async ({page, request}) => {
  const {runId} = await startProductFromWorkspace(page, "整组技能名称协调测试：音乐与晶裂主题");
  const panel = await openAuthoringDraft(page);
  await panel.locator('[data-product-step="skills"]').click();
  const before = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`))).json();
  let namingRequests = 0;
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-name")) namingRequests += 1;
  });
  acceptProviderConsent(page, (message) => {
    expect(message).toContain("整组技能名称");
    expect(message).toContain("最多调用模型 2 次");
  });
  await panel.getByRole("button", {name: "AI 优化整组名称"}).click();
  const group = panel.getByLabel("整组技能名称协调建议");
  await expect(group).toBeVisible({timeout: 20000});
  await expect(group.locator(".combat-authoring-name-group-item")).toHaveCount(5);

  const eItem = group.locator(".combat-authoring-name-group-item").filter({hasText: "E · 待选择"});
  await eItem.locator(":scope > summary").click();
  const eCandidates = eItem.getByTestId("authoring-name-proposal-e");
  await eCandidates.getByRole("radio").nth(2).check();
  const eApplied = page.waitForResponse((response) => response.request().method() === "POST" && new URL(response.url()).pathname.endsWith("/apply"));
  await eCandidates.getByRole("button", {name: "应用并保存此名称"}).click();
  expect((await eApplied).ok()).toBeTruthy();

  const supportItem = group.locator(".combat-authoring-name-group-item").filter({hasText: "Support · 待选择"});
  await supportItem.locator(":scope > summary").click();
  const supportCandidates = supportItem.getByTestId("authoring-name-proposal-support");
  await supportCandidates.getByRole("radio").nth(1).check();
  const supportApplied = page.waitForResponse((response) => response.request().method() === "POST" && new URL(response.url()).pathname.endsWith("/apply"));
  await supportCandidates.getByRole("button", {name: "应用并保存此名称"}).click();
  expect((await supportApplied).ok()).toBeTruthy();

  const partialDraft = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`))).json();
  expect(partialDraft.draft.skills.e.name).toBe("Encoree");
  expect(partialDraft.draft.skills.support.name).toBe("燕返support");
  for (const slot of Object.keys(before.draft.skills)) {
    if (slot !== "e" && slot !== "support") expect(partialDraft.draft.skills[slot]).toEqual(before.draft.skills[slot]);
  }
  expect(partialDraft.draft.numeric).toEqual(before.draft.numeric);
  const run = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  expect(run.authoring_name_proposals[0].applied_names).toEqual({e: "Encoree", support: "燕返support"});
  expect(namingRequests).toBe(1);

  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue("char_launch_001", {timeout: 30000});
  await expect.poll(async () => page.locator(".combat-authoring-container").count(), {timeout: 30000}).toBe(1);
  const restoredPanel = await openAuthoringDraft(page);
  await restoredPanel.locator('[data-product-step="skills"]').click();
  const restoredGroup = restoredPanel.getByLabel("整组技能名称协调建议");
  await expect(restoredGroup).toBeVisible({timeout: 20000});
  await expect(restoredGroup).toContainText("已保存：Encoree");
  await expect(restoredGroup).toContainText("已保存：燕返support");
  expect((await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json()).audits.filter((audit: {stage: string; attempt_kind?: string}) => audit.stage === "authoring_name" && audit.attempt_kind === "USER_NAME_PROPOSAL")).toHaveLength(1);
});

test("a returned name proposal stays visible when the follow-up run refresh fails", async ({page}) => {
  const {runId} = await startProductFromWorkspace(page, "命名交付断线回归：只修改 E 名称，不改变技能效果。");
  const panel = await openAuthoringDraft(page);
  await panel.locator('[data-product-step="skills"]').click();
  await panel.locator(".combat-authoring-skill-rail button").nth(2).click();

  let proposalReturned = false;
  let refreshFailed = false;
  let proposalCalls = 0;
  page.on("response", (response) => {
    const request = response.request();
    if (request.method() === "POST" && new URL(response.url()).pathname.endsWith("/authoring-draft/propose-name")) {
      proposalCalls += 1;
      proposalReturned = response.ok();
    }
  });
  await page.route("**/api/combat-designer/ai/generation-runs/**", async (route) => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (proposalReturned && !refreshFailed && request.method() === "GET"
      && pathname === `/api/combat-designer/ai/generation-runs/${runId}`) {
      refreshFailed = true;
      await route.fulfill({status: 503, contentType: "application/json", body: JSON.stringify({detail: "refresh interrupted"})});
      return;
    }
    await route.fallback();
  });

  acceptProviderConsent(page, (message) => {
    expect(message).toContain("E 技能名称");
    expect(message).toContain("最多调用模型 2 次");
  });
  const nameResponse = page.waitForResponse((response) => response.request().method() === "POST"
    && new URL(response.url()).pathname.endsWith("/authoring-draft/propose-name"));
  await panel.getByRole("button", {name: "AI 重新命名"}).click();
  expect((await nameResponse).ok()).toBeTruthy();
  await expect.poll(() => refreshFailed, {timeout: 3000}).toBeTruthy();

  const candidates = panel.getByTestId("authoring-name-proposal-e");
  await expect(candidates).toBeVisible({timeout: 3000});
  await expect(candidates.locator(".combat-name-candidate")).toHaveCount(3);
  expect(refreshFailed).toBeTruthy();
  expect(proposalCalls).toBe(1);
});

test("partial draft supports Support completion and numeric proposal", async ({page, request}) => {
  const {runId} = await startFromWorkspace(page, "PARTIAL_SCENARIO");
  const panel = await openAuthoringDraft(page);
  await expect(panel.getByTestId("current-authoring-validation")).toContainText("当前草稿有", {timeout: 20000});
  await expect(page.locator(".combat-workbench-history")).not.toHaveAttribute("open", "");
  await expect(page.getByTestId("combat-generation-run")).not.toBeVisible();
  await expect(page.locator(".combat-generation-stages")).not.toBeVisible();
  await expect(page.locator("#combat-ai-creation")).toHaveCount(0);
  await expect(page.locator(".combat-workbench-history > summary")).toContainText("高级信息");
  await panel.locator(".combat-authoring-skill-rail button").nth(2).click();
  await expect(panel.getByLabel("E创作描述")).not.toHaveValue("");
  const storedRun = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  expect(storedRun).toMatchObject({status: "FAILED", current_stage: "skill_mechanics", resume_available: false});
  expect(storedRun.audits.some((audit: {stage: string; attempt_kind?: string; outcome?: string}) =>
    audit.stage === "skill_mechanics" && audit.attempt_kind === "AI_REPAIR" && audit.outcome === "FAILED",
  )).toBeTruthy();
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_SKILLS");
  const skillRequest = page.waitForRequest((browserRequest) => browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-skill"));
  acceptProviderConsent(page, (message) => {
    expect(message).toContain("Support");
    expect(message).toContain("最多调用模型 2 次");
  });
  await page.getByRole("button", {name: "继续完成角色", exact: true}).click();
  const skillProposalRequest = await skillRequest;
  expect(skillProposalRequest.postDataJSON().slot).toBe("support");
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_CONSTELLATIONS", {timeout: 20000});
  await panel.locator('[data-product-step="skills"]').click();
  await expect(panel.getByLabel("Support创作描述")).toHaveValue("AI修改后的support技能设计", {timeout: 20000});
  const savedSkills = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`))).json();
  expect(savedSkills.draft.skills.support.description).toBe("AI修改后的support技能设计");

  acceptProviderConsent(page, (message) => {
    expect(message).toContain("C1–C6 命座");
    expect(message).toContain("最多调用模型 1 次");
  });
  await page.getByRole("button", {name: "生成六命座", exact: true}).click();
  const constellationProposal = page.getByTestId("authoring-proposal-diff");
  await expect(constellationProposal).toContainText("命座效果6", {timeout: 20000});
  await constellationProposal.getByRole("button", {name: "接受并保存六命座"}).click();

  acceptProviderConsent(page, (message) => {
    expect(message).toContain("技能与命座数值");
    expect(message).toContain("最多调用模型 1 次");
  });
  await page.getByRole("button", {name: "设计数值", exact: true}).click();
  await expect(page.getByTestId("authoring-proposal-diff")).toContainText("E伤害倍率", {timeout: 20000});
  const acceptedNumbers = page.waitForResponse((response) =>
    response.request().method() === "PUT"
    && new URL(response.url()).pathname.endsWith(`/generation-runs/${runId}/authoring-draft`),
  );
  await page.getByTestId("authoring-proposal-diff").getByRole("button", {name: "接受并保存数值"}).click();
  expect((await acceptedNumbers).ok()).toBeTruthy();
  await expect(panel.getByText(/已接受并自动保存/)).toBeVisible();

  await page.reload();
  const reopenedPanel = await openAuthoringDraft(page);
  await reopenedPanel.locator('[data-product-step="constellations"]').click();
  await reopenedPanel.locator(".combat-constellation-selector button").nth(5).click();
  await expect(reopenedPanel.getByLabel("C6命座效果")).toHaveValue("命座效果6");
  await panel.locator(".combat-constellation-selector button").first().click();
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 1 次"));
  await panel.getByRole("button", {name: "AI 修改 C1", exact: true}).click();
  await expect(panel.getByLabel("数值与命座提案")).toContainText("Scoped local constellation proposal");
  const acceptConstellationEdit = panel.getByTestId("authoring-proposal-diff").getByRole("button", {name: "接受并保存修改"});
  await expect(acceptConstellationEdit).toBeEnabled();
  const constellationSave = page.waitForResponse((response) => response.url().endsWith("/authoring-draft") && response.request().method() === "PUT");
  await acceptConstellationEdit.click();
  await constellationSave;
  await panel.locator('[data-product-step="constellations"]').click();
  await panel.locator(".combat-constellation-selector button").first().click();
  await expect(panel.getByLabel("C1命座效果")).toHaveValue("Scoped local constellation proposal");
  await panel.locator(".combat-constellation-selector button").nth(5).click();
  await expect(panel.getByLabel("C6命座效果")).toHaveValue("命座效果6");
  await panel.locator('[data-product-step="numbers"]').click();
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 1 次"));
  await panel.getByRole("button", {name: "AI 修改此参数", exact: true}).click();
  await expect(panel.getByLabel("数值与命座提案")).toContainText("Scoped revised value");
  const acceptNumericEdit = panel.getByTestId("authoring-proposal-diff").getByRole("button", {name: "接受并保存修改"});
  await expect(acceptNumericEdit).toBeEnabled();
  const numericSaveResponse = page.waitForResponse((response) => response.url().endsWith("/authoring-draft") && response.request().method() === "PUT");
  await acceptNumericEdit.click();
  const acceptedNumericDraft = await numericSaveResponse.then((response) => response.json());
  expect(acceptedNumericDraft.draft.numeric.values.some((item: {label: string; value: string}) => item.label === "Scoped revised value" && item.value === "125")).toBeTruthy();
  await panel.locator('[data-product-step="numbers"]').click();
  await expect(panel.getByLabel("数值 Scoped revised value")).toHaveValue("125");
  await expect(panel.getByTestId("recent-applied-change")).toContainText("125 %");
  await panel.locator('[data-product-step="constellations"]').click();
  await panel.locator(".combat-constellation-selector button").first().click();
  await expect(panel.getByLabel("C1命座效果")).toHaveValue("Scoped local constellation proposal");
  await panel.locator(".combat-constellation-selector button").nth(5).click();
  await expect(panel.getByLabel("C6命座效果")).toHaveValue("命座效果6");
  await expect(panel.getByRole("button", {name: "保存创作草稿"})).toBeDisabled();
  await expect(panel.getByText(/提案已接受并自动保存/)).toBeVisible();
  const saved = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`))).json();
  expect(saved.draft.numeric.constellations).toHaveLength(6);
  expect(saved.draft.skills.e.description).toBeTruthy();
  expect(saved.draft.numeric.values[0].level_values).toHaveLength(15);
});

test("VNext normal workbench keeps the legacy generation task panel out of view", async ({page, request}) => {
  const {runId} = await startProductFromWorkspace(page, "LEGACY_PANEL_REMOVAL_SCENARIO");
  const response = await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`));
  expect((await response.json()).workflow_mode).toBe("product_workbench_vnext");
  await expect(page.getByLabel("可编辑创作草稿")).toBeVisible();
  await expect(page.getByTestId("combat-generation-run")).not.toBeVisible();
  for (const step of ["role", "skills", "constellations", "numbers", "review"]) {
    await expect(page.locator(`[data-product-step="${step}"]`)).toBeVisible();
  }
  await expect(page.getByText("技能设计任务记录", {exact: true})).not.toBeVisible();
  await expect(page.locator(".combat-generation-stages")).not.toBeVisible();
});

test("field completeness is distinct from semantic approval and does not block saving", async ({page}) => {
  await startProductFromWorkspace(page, "语义审阅提示回归：效果字段与机制理由分开，质量提示不丢弃提案。");
  const editor = await openAuthoringDraft(page);
  await expect(editor.getByTestId("current-authoring-validation")).toHaveAttribute("data-validation", "INCOMPLETE");
  await expect(editor.getByTestId("combat-authoring-semantic-review-note")).toContainText(
    "不代表机制语义与数值合理性已验证",
  );
  await expect(editor.getByTestId("combat-authoring-semantic-review-note")).toContainText("不阻断保存");
  await editor.locator('[data-product-step="skills"]').click();
  const description = editor.getByLabel("普通攻击创作描述");
  await description.fill(`${await description.inputValue()} 局部语义审阅仍可编辑。`);
  await expect(editor.getByRole("button", {name: "保存创作草稿"})).toBeEnabled();
});

test("VNext redesigns a complete C1-C6 set, shows its diff, and preserves linked numeric values", async ({page, request}) => {
  test.setTimeout(60000);
  const {runId} = await startProductFromWorkspace(page, "CONSTELLATION_REDESIGN_SCENARIO");
  await completeConstellationsIfNeeded(page);
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  const draftBeforeInjection = await (await request.get(draftUrl)).json();
  expect(draftBeforeInjection.completion_plan.needs_constellations).toBeFalsy();
  const draftWithLinkedNumber = JSON.parse(JSON.stringify(draftBeforeInjection.draft));
  draftWithLinkedNumber.numeric.values = [{
    authoring_id: "c1_guard_window",
    label: "C1 防护窗口",
    value: "2",
    unit: "秒",
    level_12: null,
    level_15: null,
  }];
  const injected = await request.put(draftUrl, {data: {
    expected_revision: draftBeforeInjection.revision,
    base_draft: draftBeforeInjection.draft,
    draft: draftWithLinkedNumber,
  }});
  expect(injected.ok()).toBeTruthy();
  const beforeRedesign = await injected.json();
  const skillsBefore = JSON.parse(JSON.stringify(beforeRedesign.draft.skills));
  const valuesBefore = JSON.parse(JSON.stringify(beforeRedesign.draft.numeric.values));
  await page.reload();
  const editor = await openAuthoringDraft(page);
  await editor.locator('[data-product-step="constellations"]').click();
  await editor.locator(".combat-constellation-selector button").filter({hasText: "C3"}).click();
  const fixedC3Effect = editor.getByLabel("C3命座效果");
  await expect(fixedC3Effect).toHaveAttribute("readonly", "");
  await expect(fixedC3Effect).toHaveValue(
    "普通攻击、E 技能和 Q 技能的等级分别提高 3 级；技能等级最高不超过 15 级。被动与 Support 不受影响。",
  );
  await editor.getByRole("button", {name: "AI 重新设计六命座"}).waitFor();
  await expect(editor.getByRole("button", {name: "AI 重新设计六命座"})).toBeEnabled();

  const redesignRequest = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-numeric"),
  );
  acceptProviderConsent(page, (message) => {
    expect(message).toContain("整组六命座重设计");
    expect(message).toContain("最多调用模型 1 次");
  });
  await editor.getByRole("button", {name: "AI 重新设计六命座"}).click();
  const requestPayload = (await redesignRequest).postDataJSON();
  expect(requestPayload).toMatchObject({proposal_scope: "constellations", redesign_existing: true});
  const proposal = editor.getByTestId("authoring-proposal-diff");
  await expect(proposal).toContainText("重设计命座1", {timeout: 20000});
  await expect(editor.getByLabel("命座重设计关联数值检查")).toContainText("C1 防护窗口（c1_guard_window）");
  const runBeforeAcceptance = await (await request.get(runUrl)).json();
  const pending = runBeforeAcceptance.authoring_numeric_proposal;
  expect(pending.redesign_existing).toBe(true);
  expect(pending.numeric.constellations).toHaveLength(6);
  await page.reload();
  const restoredEditor = await openAuthoringDraft(page);
  const restoredProposal = restoredEditor.getByTestId("authoring-proposal-diff");
  await expect(restoredProposal).toHaveAttribute("data-redesign-existing", "true");
  await expect(restoredProposal).toContainText("重设计命座1");
  const acceptResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname.endsWith(`/proposals/${pending.attempt_id}/constellations/resolve`),
  );
  await restoredProposal.getByRole("button", {name: "接受并保存六命座"}).click();
  const acceptResponse = await acceptResponsePromise;
  expect(acceptResponse.ok()).toBeTruthy();
  expect(acceptResponse.request().postDataJSON().resolutions).toEqual({
    C1: "apply_ai", C2: "apply_ai", C3: "apply_ai", C4: "apply_ai", C5: "apply_ai", C6: "apply_ai",
  });
  const acceptedRecord = await acceptResponse.json();
  expect(acceptedRecord.draft.numeric.constellations.map((item: {name: string}) => item.name)).toEqual(
    Array.from({length: 6}, (_, index) => `重设计命座${index + 1}`),
  );
  expect(acceptedRecord.draft.numeric.constellations[2].effect).toBe(
    "普通攻击、E 技能和 Q 技能的等级分别提高 3 级；技能等级最高不超过 15 级。被动与 Support 不受影响。",
  );
  expect(acceptedRecord.draft.numeric.constellations[2].progression_modifiers).toEqual({
    skill_level_bonus: 3,
    skill_slots: ["basic_attack", "e", "q"],
  });
  const saved = await (await request.get(draftUrl)).json();
  expect(saved.draft.numeric.constellations.map((item: {name: string}) => item.name)).toEqual(
    Array.from({length: 6}, (_, index) => `重设计命座${index + 1}`),
  );
  expect(saved.draft.skills).toEqual(skillsBefore);
  expect(saved.draft.numeric.values).toEqual(valuesBefore);
  const appliedRun = await (await request.get(runUrl)).json();
  expect(appliedRun.audits.find((audit: {attempt_id?: string}) => audit.attempt_id === pending.attempt_id).proposal_applied).toBe(true);

  await page.reload();
  const reopened = await openAuthoringDraft(page);
  await reopened.locator('[data-product-step="constellations"]').click();
  await expect(reopened.getByLabel("C1命座名称")).toHaveValue("重设计命座1");
  await reopened.locator('[data-product-step="review"]').click();
  await expect(reopened.getByLabel("完整角色设计审核")).toContainText("重设计命座1");
});

test("a draft missing C1-C6 completes constellations before numeric design", async ({page, request}) => {
  const {runId} = await startFromWorkspace(page, "NUMERIC_PARTIAL_SCENARIO");
  const run = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  expect(run).toMatchObject({status: "FAILED", current_stage: "numeric_constellations", resume_available: false});
  const panel = await openAuthoringDraft(page);
  await panel.locator('[data-product-step="skills"]').click();
  await panel.locator(".combat-authoring-skill-rail button").nth(2).click();
  await expect(panel.getByLabel("E创作描述")).not.toHaveValue("");
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_CONSTELLATIONS");

  let numericRequests = 0;
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-numeric")) numericRequests += 1;
  });
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  const beforeDecline = await (await request.get(draftUrl)).json();
  page.once("dialog", async (dialog) => {
    expect(dialog.message()).toContain("最多调用模型 1 次");
    await dialog.dismiss();
  });
  await page.getByRole("button", {name: "生成六命座", exact: true}).click();
  expect(numericRequests).toBe(0);
  const afterDecline = await (await request.get(draftUrl)).json();
  expect(afterDecline.draft).toEqual(beforeDecline.draft);

  const constellationRequest = page.waitForRequest((browserRequest) => browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-numeric"));
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 1 次"));
  await page.getByRole("button", {name: "生成六命座", exact: true}).click();
  const constellationPost = await constellationRequest;
  expect(constellationPost.postDataJSON().proposal_scope).toBe("constellations");
  const constellationProposal = panel.getByTestId("authoring-proposal-diff");
  await expect(constellationProposal).toContainText("命座效果6", {timeout: 20000});
  await constellationProposal.getByRole("button", {name: "接受并保存六命座"}).click();
  await expect(panel.getByText(/已自动保存/)).toBeVisible();
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_NUMERIC");

  const beforeNumeric = await (await request.get(draftUrl)).json();
  const previouslyCompleteValues = beforeNumeric.draft.numeric?.values.filter((value: {level_values: string[]}) => value.level_values.length === 15) ?? [];
  const numericRequest = page.waitForRequest((browserRequest) => browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-numeric"));
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 1 次"));
  await page.getByRole("button", {name: "设计数值", exact: true}).click();
  const numericPost = await numericRequest;
  expect(numericPost.postDataJSON().proposal_scope).toBe("numbers");
  const numericProposal = page.getByTestId("authoring-proposal-diff");
  await expect(numericProposal).toContainText("E伤害倍率", {timeout: 20000});
  const proposedNumbers = (await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json()).authoring_numeric_proposal.numeric.values;
  expect(proposedNumbers).toContainEqual(expect.objectContaining({authoring_id: "e_damage"}));
  expect((await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json()).authoring_numeric_proposal.numeric.constellations).toEqual([]);
  const numericDraftWrite = page.waitForResponse((response) =>
    response.request().method() === "PUT"
    && new URL(response.url()).pathname.endsWith(`/generation-runs/${runId}/authoring-draft`),
  );
  await numericProposal.getByRole("button", {name: "接受并保存数值"}).click();
  const numericWriteResponse = await numericDraftWrite;
  expect(numericWriteResponse.status()).toBe(200);
  const numericWriteRequest = numericWriteResponse.request();
  expect(numericWriteRequest.postDataJSON().draft.numeric.values).toContainEqual(expect.objectContaining({authoring_id: "e_damage"}));
  await expect(panel.getByText(/提案已接受并自动保存/)).toBeVisible();

  const saved = await (await request.get(draftUrl)).json();
  expect(saved.validation.status, JSON.stringify({issues: saved.validation.issues, completion_plan: saved.completion_plan})).toBe("PASSED");
  expect(saved.completion_plan.needs_constellations).toBeFalsy();
  expect(saved.completion_plan.needs_numeric).toBeFalsy();
  expect(saved.draft.numeric.values.length).toBeGreaterThanOrEqual(beforeNumeric.draft.numeric?.values.length ?? 0);
  for (const item of previouslyCompleteValues) {
    expect(saved.draft.numeric.values.find((value: {authoring_id: string}) => value.authoring_id === item.authoring_id)).toEqual(item);
  }
  const latestRun = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  expect(latestRun.authoring_numeric_proposal.status).toBe("APPLIED");
  expect(latestRun.authoring_numeric_proposal.constellation_resolutions).toEqual({
    C1: "APPLIED", C2: "APPLIED", C3: "APPLIED", C4: "APPLIED", C5: "APPLIED", C6: "APPLIED",
  });
  expect(saved.draft.numeric.constellations).toHaveLength(6);
  expect(saved.draft.numeric.values[0].level_values).toHaveLength(15);
  await page.reload();
  await openAuthoringDraft(page);
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "REVIEW_DESIGN", {timeout: 20000});
  expect(numericRequests).toBe(2);
  expect(saved.draft.skills.e.description).toBeTruthy();
});

test("numeric proposals survive reload without inflating the failed stage budget", async ({page, request}) => {
  const {runId, characterId} = await startFromWorkspace(page, "NUMERIC_PARTIAL_SCENARIO");
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  let run = await (await request.get(runUrl)).json();
  const draft = await (await request.get(draftUrl)).json();
  expect(run.status).toBe("FAILED");

  const attemptCount = (audits: Array<{attempt_id?: string}>) => audits.filter((audit) => Boolean(audit.attempt_id)).length;
  let attempts = attemptCount(run.audits);
  while (attempts < 13) {
    const response = await request.post(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft/propose-numeric`), {
      data: {expected_revision: draft.revision, instruction: "恢复已保存草稿缺失的数值成长。", allow_unapplied_retry: true},
    });
    expect(response.ok()).toBeTruthy();
    run = await (await request.get(runUrl)).json();
    attempts = attemptCount(run.audits);
  }

  const stageCalls = run.audits.filter((audit: {attempt_id?: string; stage?: string}) =>
    Boolean(audit.attempt_id) && ["core_concept", "skill_mechanics", "numeric_constellations"].includes(audit.stage ?? ""),
  ).length;
  expect(attempts).toBe(13);
  expect(stageCalls).toBeLessThanOrEqual(run.max_provider_calls);
  expect(run.authoring_numeric_proposal.numeric.schema_version).toBe("combat_authoring_numeric_ir_v1");
  expect(run.authoring_numeric_proposal.attempt_id).toBeTruthy();

  let pageNumericRequests = 0;
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-numeric")) pageNumericRequests += 1;
  });
  await page.evaluate((id) => sessionStorage.setItem(`combat-skillkit-generation:${id}`, "stale-task-id"), characterId);
  await page.reload();

  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "REVIEW_PROPOSAL", {timeout: 20000});
  const progress = page.locator(".combat-current-task-progress");
  await expect(progress).toContainText("提案已保存待审核 · 不会自动发起新调用");
  await expect(progress).not.toContainText("13/6");
  expect(stageCalls).toBeLessThanOrEqual(run.max_provider_calls);
  const panel = await openAuthoringDraft(page);
  const proposalPanel = panel.getByLabel("数值与命座提案");
  await expect(proposalPanel).toBeVisible();
  expect(pageNumericRequests).toBe(0);

  await panel.locator('[data-product-step="skills"]').click();
  await panel.locator(".combat-authoring-skill-rail button").nth(4).click();
  await panel.getByLabel("Support创作描述").fill("用户修改后的 Support 描述");
  await panel.getByRole("button", {name: "保存创作草稿"}).click();
  await panel.locator('[data-product-step="numbers"]').click();
  const staleProposal = panel.getByLabel("数值与命座提案");
  await expect(staleProposal.getByRole("alert")).toContainText(/提案绑定修订 .*当前草稿为修订/);
  await expect(staleProposal.getByRole("button", {name: "接受并保存修改"})).toBeDisabled();
  expect(pageNumericRequests).toBe(0);
});

test("stale full constellation proposals remain available for unchanged items", async ({page, request}) => {
  test.setTimeout(90000);
  const {runId} = await startProductForCanonRole(
    page,
    request,
    "char_launch_001",
    "保留角色短行动链定位，完成普攻、被动、E、Q 与 Support。",
  );
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  const draftAtRevisionOne = await (await request.get(draftUrl)).json();
  expect(draftAtRevisionOne.revision).toBe(1);

  const proposalResponse = await request.post(`${draftUrl}/propose-numeric`, {
    data: {expected_revision: 1, proposal_scope: "constellations"},
  });
  expect(proposalResponse.status()).toBe(200);
  const savedProposal = await proposalResponse.json();
  const proposalAttemptId = savedProposal.attempt_id as string;
  expect(savedProposal.expected_revision).toBe(1);
  expect(savedProposal.numeric.constellations.map((item: {id: string}) => item.id)).toEqual([
    "C1", "C2", "C3", "C4", "C5", "C6",
  ]);

  const c1Current = {
    id: "C1",
    name: "用户保留的 C1",
    effect: "保留唐栖原有的责任交接机制。",
  };
  const numeric = draftAtRevisionOne.draft.numeric ?? {
    schema_version: "combat_authoring_numeric_ir_v1",
    values: [],
    constellations: [],
    rotations: [],
  };
  const c1Saved = await request.put(draftUrl, {
    data: {
      expected_revision: draftAtRevisionOne.revision,
      base_draft: draftAtRevisionOne.draft,
      draft: {...draftAtRevisionOne.draft, numeric: {...numeric, constellations: [c1Current]}},
    },
  });
  expect(c1Saved.status()).toBe(200);
  const revisionTwo = await c1Saved.json();
  const revisionThree = await request.put(draftUrl, {
    data: {
      expected_revision: revisionTwo.revision,
      base_draft: revisionTwo.draft,
      draft: {...revisionTwo.draft, character_name: "唐栖·测试修订"},
    },
  });
  expect(revisionThree.status()).toBe(200);
  const savedRevisionThree = await revisionThree.json();
  expect(savedRevisionThree.revision).toBe(3);
  const skillsBeforeRecovery = JSON.parse(JSON.stringify(savedRevisionThree.draft.skills));
  const valuesBeforeRecovery = JSON.parse(JSON.stringify(savedRevisionThree.draft.numeric.values));

  await page.reload();
  const panel = await openAuthoringDraft(page);
  await panel.locator('[data-product-step="constellations"]').click();
  const proposalPanel = panel.getByLabel("数值与命座提案");
  await expect(proposalPanel).toBeVisible();
  await expect(proposalPanel).toContainText("用户保留的 C1");
  await expect(proposalPanel.getByRole("button", {name: "保留当前内容 C1", exact: true})).toBeVisible();
  await expect(proposalPanel.getByRole("button", {name: "使用 C2 建议", exact: true})).toBeEnabled();

  const concurrentDraft = await (await request.get(draftUrl)).json();
  const concurrentSave = await request.put(draftUrl, {
    data: {
      expected_revision: concurrentDraft.revision,
      base_draft: concurrentDraft.draft,
      draft: {...concurrentDraft.draft, character_name: "唐栖·并发版本"},
    },
  });
  expect(concurrentSave.ok()).toBeTruthy();
  const c2Request = page.waitForRequest((browserRequest) =>
    browserRequest.method() === "POST"
    && browserRequest.url().endsWith(`/proposals/${proposalAttemptId}/constellations/resolve`),
  );
  await proposalPanel.getByRole("button", {name: "使用 C2 建议", exact: true}).click();
  expect((await c2Request).postDataJSON()).toMatchObject({expected_revision: 3, resolutions: {C2: "apply_ai"}});
  await expect(panel.getByText(/草稿刚刚发生并发更新/)).toBeVisible();
  const afterConcurrentSave = await (await request.get(draftUrl)).json();
  expect(afterConcurrentSave.revision).toBe(4);
  expect(afterConcurrentSave.draft.character_name).toBe("唐栖·并发版本");
  expect(afterConcurrentSave.draft.numeric.constellations).toEqual([c1Current]);
  await expect(proposalPanel.getByRole("button", {name: "使用 C2 建议", exact: true})).toBeEnabled();

  let expectedRevision = 4;
  for (const id of ["C2", "C3", "C4", "C5", "C6"]) {
    const resolveResponse = page.waitForResponse((response) =>
      response.request().method() === "POST"
      && response.url().endsWith(`/proposals/${proposalAttemptId}/constellations/resolve`),
    );
    await proposalPanel.getByRole("button", {name: `使用 ${id} 建议`, exact: true}).click();
    const resolved = await resolveResponse;
    const requestBody = resolved.request().postDataJSON();
    expect(resolved.status(), `${id} should apply against current revision ${expectedRevision}; sent ${JSON.stringify(requestBody)}; got ${await resolved.text()}`).toBe(200);
    expect(requestBody.expected_revision).toBe(expectedRevision);
    expect(requestBody.resolutions).toEqual({[id]: "apply_ai"});
    expectedRevision += 1;
    await expect(proposalPanel.locator(`[data-constellation-id="${id}"]`)).toHaveAttribute("data-constellation-status", "APPLIED");
  }
  await proposalPanel.getByRole("button", {name: "保留当前内容 C1", exact: true}).click();
  const completedDraft = await (await request.get(draftUrl)).json();
  expect(completedDraft.draft.numeric.constellations).toHaveLength(6);
  expect(completedDraft.draft.numeric.constellations.find((item: {id: string}) => item.id === "C1")).toEqual(c1Current);
  expect(completedDraft.draft.numeric.constellations.find((item: {id: string}) => item.id === "C2")).toEqual(savedProposal.numeric.constellations.find((item: {id: string}) => item.id === "C2"));
  expect(completedDraft.draft.skills).toEqual(skillsBeforeRecovery);
  expect(completedDraft.draft.numeric.values).toEqual(valuesBeforeRecovery);
  expect(completedDraft.completion_plan.needs_constellations).toBe(false);

  const completedRun = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  expect(completedRun.authoring_numeric_proposal.status).toBe("APPLIED");
  expect(completedRun.authoring_numeric_proposal.constellation_resolutions).toEqual({
    C1: "KEPT_CURRENT", C2: "APPLIED", C3: "APPLIED", C4: "APPLIED", C5: "APPLIED", C6: "APPLIED",
  });
  expect(completedRun.audits.filter((audit: {stage: string}) => audit.stage === "authoring_numeric")).toHaveLength(1);

  await page.reload();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue("char_launch_001", {timeout: 30000});
  const restoredPanel = await openAuthoringDraft(page);
  await restoredPanel.locator('[data-product-step="constellations"]').click();
  const restoredProposal = restoredPanel.getByLabel("数值与命座提案");
  await expect(restoredProposal.locator('[data-constellation-id="C1"]')).toHaveAttribute("data-constellation-status", "KEPT_CURRENT");
  for (const id of ["C2", "C3", "C4", "C5", "C6"]) {
    await expect(restoredProposal.locator(`[data-constellation-id="${id}"]`)).toHaveAttribute("data-constellation-status", "APPLIED");
    await expect(restoredProposal.getByRole("button", {name: `使用 ${id} 建议`, exact: true})).toHaveCount(0);
  }
});

test("numeric HTTP errors stop progress and preserve the current draft", async ({page, request}) => {
  const {runId} = await startFromWorkspace(page, "NUMERIC_PARTIAL_SCENARIO");
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  await openAuthoringDraft(page);
  await completeConstellationsIfNeeded(page);
  const beforeRun = await (await request.get(runUrl)).json();
  const beforeDraft = await (await request.get(draftUrl)).json();

  let numericRequests = 0;
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-numeric")) numericRequests += 1;
  });
  await page.route("**/authoring-draft/propose-numeric", async (route) => {
    await route.fulfill({status: 503, contentType: "application/json", body: JSON.stringify({error: {message: "测试后端拒绝请求"}})});
  });
  const postPromise = page.waitForRequest((browserRequest) => browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-numeric"));
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 1 次"));
  await page.getByRole("button", {name: "设计数值", exact: true}).click();
  const post = await postPromise;
  expect((await post.response())?.status()).toBe(503);
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-status", "partial");
  await expect(page.locator(".combat-current-task")).toContainText("测试后端拒绝请求");
  await expect(page.locator(".combat-current-task-progress")).toContainText("调用 0/1 次");
  expect(numericRequests).toBe(1);

  const afterRun = await (await request.get(runUrl)).json();
  const afterDraft = await (await request.get(draftUrl)).json();
  expect(afterRun.audits).toHaveLength(beforeRun.audits.length);
  expect(afterDraft.draft).toEqual(beforeDraft.draft);
});

test("provider timeout is reported without an automatic second call", async ({page, request}) => {
  const {runId} = await startFromWorkspace(page, "NUMERIC_PARTIAL_SCENARIO PROVIDER_TIMEOUT_SCENARIO");
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  await openAuthoringDraft(page);
  await completeConstellationsIfNeeded(page);
  const beforeDraft = await (await request.get(draftUrl)).json();

  let numericRequests = 0;
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-numeric")) numericRequests += 1;
  });
  const responsePromise = page.waitForResponse((response) => response.request().method() === "POST" && response.url().endsWith("/authoring-draft/propose-numeric"));
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 1 次"));
  await page.getByRole("button", {name: "设计数值", exact: true}).click();
  const response = await responsePromise;
  expect(response.status()).toBe(422);
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-status", "partial");
  await expect(page.locator(".combat-current-task")).toContainText("Provider 请求超时");
  expect(numericRequests).toBe(1);

  const run = await (await request.get(runUrl)).json();
  const afterDraft = await (await request.get(draftUrl)).json();
  const failedNumericAttempt = run.audits.filter((audit: {stage?: string; outcome?: string}) => audit.stage === "authoring_numeric" && audit.outcome === "FAILED");
  expect(failedNumericAttempt).toHaveLength(1);
  expect(failedNumericAttempt[0].reason_code).toBe("PROVIDER_TIMEOUT");
  expect(run.authoring_numeric_proposal).toBeNull();
  expect(afterDraft.draft).toEqual(beforeDraft.draft);
});

test("cancelled work resumes from the saved step without calling the completed step again", async ({page, request}) => {
  await page.goto("/skills?character_id=char_launch_001");
  await expect(page.getByLabel("选择世界观角色")).toHaveValue("char_launch_001", {timeout: 20000});
  await page.getByRole("button", {name: "新建角色草稿"}).click();
  await expect(page.getByText("空白角色草稿已保存；可填写角色需求并启动 AI 创作。不会写入正式 Canon。")).toBeVisible({timeout: 20000});
  await page.getByLabel("角色战斗设计要求").fill("CANCEL_SCENARIO：为新角色完成完整技能、数值与命座。");

  const startRequest = page.waitForRequest((browserRequest) => browserRequest.method() === "POST" && browserRequest.url().endsWith("/api/combat-designer/ai/generation-runs"));
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 6 次"));
  await page.getByRole("button", {name: "生成完整技能方案", exact: true}).click();
  const accepted = await (await startRequest).response();
  expect(accepted?.status()).toBe(202);
  const runId = (await accepted!.json()).run_id as string;

  const currentTask = page.locator(".combat-current-task");
  const currentProgress = page.locator(".combat-current-task-progress");
  await expect(currentTask).toHaveAttribute("data-status", "running");
  await expect(currentTask).toContainText("调用");
  await expect(currentTask).toContainText("下一步：完整技能机制");
  await expect(currentProgress).not.toContainText("修订");
  await expect(page.getByRole("button", {name: "停止后续生成", exact: true})).toBeVisible();
  await page.getByRole("button", {name: "停止后续生成", exact: true}).click();
  await expect.poll(async () => {
    const response = await page.request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`));
    return (await response.json()).status;
  }, {timeout: 15000}).toBe("CANCELLED");
  const cancelled = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  expect(cancelled.core_proposal).not.toBeNull();
  expect(cancelled.skill_proposal).toBeNull();
  expect(cancelled.resume_available).toBeTruthy();
  await expect(currentTask).toHaveAttribute("data-next-action", "RESUME_RUN");

  const resumeRequest = page.waitForRequest((browserRequest) => browserRequest.method() === "POST" && browserRequest.url().endsWith(`/api/combat-designer/ai/generation-runs/${runId}/resume`));
  acceptProviderConsent(page, (message) => expect(message).toContain("最多再调用模型 5 次"));
  await page.getByRole("button", {name: "继续完成角色", exact: true}).click();
  await resumeRequest;
  await expect.poll(async () => {
    const response = await page.request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`));
    return (await response.json()).status;
  }, {timeout: 30000}).toBe("SUCCEEDED");
  const completed = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  expect(completed.resume_count).toBe(1);
  expect(completed.core_proposal).toEqual(cancelled.core_proposal);
  expect(completed.audits.filter((audit: {stage: string}) => audit.stage === "core_concept")).toHaveLength(1);
  expect(completed.stage_status.skill_mechanics).toBe("SUCCEEDED");
  expect(completed.audits.filter((audit: {attempt_id?: string}) => Boolean(audit.attempt_id)).length).toBeLessThanOrEqual(completed.max_provider_calls);
});

test("current authoring issues use a scoped repair proposal and preserve the draft on reject", async ({page, request}) => {
  const {runId} = await startFromWorkspace(page, "PARTIAL_SCENARIO");
  const editor = await openAuthoringDraft(page);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  const beforeReject = await (await request.get(draftUrl)).json();
  const supportIssue = beforeReject.validation.issues.find((issue: {field_path: string}) => issue.field_path === "skills.support");
  expect(supportIssue).toBeTruthy();
  let proposalRequests = 0;
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-skill")) proposalRequests += 1;
  });
  const issueRow = editor.getByLabel("当前草稿问题").getByRole("listitem").filter({hasText: supportIssue.message});
  const repairButton = issueRow.getByRole("button", {name: "AI 修复此问题"});
  await expect(repairButton).toBeVisible();
  expect(proposalRequests).toBe(0);
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  await repairButton.click();
  await expect(page.getByLabel("AI 修复差异预览")).toContainText("AI修改后的support技能设计", {timeout: 20000});
  expect(proposalRequests).toBe(1);
  expect((await (await request.get(draftUrl)).json()).draft.skills.support).toBeUndefined();
  await page.getByRole("button", {name: "拒绝修复建议"}).click();
  const afterReject = await (await request.get(draftUrl)).json();
  expect(afterReject.draft).toEqual(beforeReject.draft);

  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  await repairButton.click();
  await expect(page.getByLabel("AI 修复差异预览")).toContainText("AI修改后的support技能设计", {timeout: 20000});
  expect(proposalRequests).toBe(2);
  const acceptResponse = page.waitForResponse((response) =>
    response.request().method() === "PUT" && new URL(response.url()).pathname.endsWith("/authoring-draft"),
  );
  await page.getByRole("button", {name: "接受并保存修复建议"}).click();
  expect((await acceptResponse).ok()).toBeTruthy();
  const afterAccept = await (await request.get(draftUrl)).json();
  expect(afterAccept.draft.skills.support.description).toBe("AI修改后的support技能设计");
  expect(afterAccept.draft.skills.e).toEqual(beforeReject.draft.skills.e);
  expect(afterAccept.draft.skills.basic_attack).toEqual(beforeReject.draft.skills.basic_attack);
  expect(afterAccept.validation.issues.map((issue: {field_path: string}) => issue.field_path)).not.toContain("skills.support");
  await expect(editor.getByLabel("当前草稿问题").getByRole("listitem").filter({hasText: supportIssue.message})).toHaveCount(0);
  const savedRun = await (await request.get(fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`))).json();
  expect(savedRun.audits.some((audit: {request_id?: string}) => Boolean(audit.request_id))).toBeTruthy();
});

test("a second explicit AI repair replaces the visible proposal with its new persisted result", async ({page, request}) => {
  test.setTimeout(60000);
  const {runId} = await startFromWorkspace(page, "PARTIAL_SCENARIO REPAIR_SEQUENCE_SCENARIO");
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  const editor = await openAuthoringDraft(page);
  const before = await (await request.get(draftUrl)).json();
  const targetIssue = before.validation.issues.find((issue: {field_path: string}) => /^skills\.[a-z_]+/.test(issue.field_path));
  expect(targetIssue).toBeTruthy();
  const slot = targetIssue.field_path.split(".")[1] as string;
  const descriptionLabel: Record<string, string> = {
    basic_attack: "普通攻击创作描述",
    passive: "被动创作描述",
    e: "E创作描述",
    q: "Q创作描述",
    support: "Support创作描述",
    r: "R创作描述",
  };
  const targetDescription = descriptionLabel[slot];
  expect(targetDescription).toBeTruthy();
  const requests: string[] = [];
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-skill")) {
      requests.push(browserRequest.postDataJSON().request_id ?? "missing-request-id");
    }
  });
  const issueRow = page.getByLabel("当前草稿问题").getByRole("listitem").filter({hasText: targetIssue.message});
  const aiRepairButton = issueRow.getByRole("button", {name: "AI 修复此问题"});
  await expect(aiRepairButton).toBeVisible();
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  await aiRepairButton.click();
  const proposal = page.getByLabel("AI 修复差异预览");
  const proposalA = `隔离修复方案 A · ${slot} 技能`;
  const proposalB = `隔离修复方案 B · ${slot} 技能`;
  await expect(proposal).toContainText(proposalA, {timeout: 20000});
  expect((await (await request.get(draftUrl)).json()).draft.skills[slot]?.description ?? "").toBe(before.draft.skills[slot]?.description ?? "");
  await page.getByRole("button", {name: "拒绝修复建议"}).click();
  await expect(proposal).toHaveCount(0);

  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  await aiRepairButton.click();
  await expect(proposal).toContainText(proposalB, {timeout: 20000});
  await expect(proposal).not.toContainText(proposalA);
  expect(requests).toHaveLength(2);
  expect(requests[0]).not.toBe("missing-request-id");
  expect(requests[1]).not.toBe("missing-request-id");
  expect(requests[0]).not.toBe(requests[1]);

  const run = await (await request.get(runUrl)).json();
  const skillAttempts = run.audits.filter((audit: {stage: string; target_slot?: string; attempt_id?: string; request_id?: string}) =>
    audit.stage === "authoring_skill" && audit.target_slot === slot && Boolean(audit.attempt_id),
  );
  expect(new Set(skillAttempts.map((audit: {request_id?: string}) => audit.request_id)).size).toBe(2);
  expect(new Set(skillAttempts.map((audit: {attempt_id?: string}) => audit.attempt_id)).size).toBe(skillAttempts.length);
  expect(run.authoring_skill_proposals.find((item: {slot: string}) => item.slot === slot).skill.description).toBe(proposalB);

  await page.getByRole("button", {name: "接受并保存修复建议"}).click();
  await expect(editor.getByLabel(targetDescription)).toHaveValue(proposalB);
  await page.reload();
  const reopened = await openAuthoringDraft(page);
  await expect(reopened.getByLabel(targetDescription)).toHaveValue(proposalB);
  const saved = await (await request.get(draftUrl)).json();
  expect(saved.draft.skills[slot].description).toBe(proposalB);
});

test("accepted repair validates the current draft and keeps the failed run as history", async ({page, request}) => {
  test.setTimeout(60000);
  const {runId} = await startFromWorkspace(page, "REPAIR_ACCEPTANCE_SCENARIO");
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  const failedRunBefore = await (await request.get(runUrl)).json();
  const panel = await openAuthoringDraft(page);
  await panel.locator('[data-product-step="skills"]').click();
  await panel.locator(".combat-authoring-skill-rail button").nth(2).click();
  await expect(page.locator(".combat-skill-overview")).toHaveCount(0);
  const draftBefore = await (await request.get(draftUrl)).json();
  expect(failedRunBefore).toMatchObject({status: "FAILED", current_stage: "skill_mechanics"});
  expect(failedRunBefore.stage_status.skill_mechanics).toBe("FAILED");
  expect(failedRunBefore.error.details.field_errors.some((item: {field_path?: string}) => item.field_path === "skills.e")).toBeTruthy();
  expect(draftBefore.missing_slots).toContain("e");
  await expect(panel.getByLabel("E创作描述")).toHaveValue("");
  const currentDraftIssue = draftBefore.validation.issues.find((issue: {field_path: string}) => issue.field_path.startsWith("skills.e"));
  expect(currentDraftIssue).toBeTruthy();

  let repairRequests = 0;
  page.on("request", (browserRequest) => {
    if (browserRequest.method() === "POST" && browserRequest.url().endsWith("/authoring-draft/propose-skill")) repairRequests += 1;
  });
  const eIssue = panel.getByLabel("当前草稿问题").getByRole("listitem").filter({hasText: currentDraftIssue.message});
  const repairButton = eIssue.getByRole("button", {name: "AI 修复此问题"});
  await expect(repairButton).toBeVisible();
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-error-location.png"), fullPage: true});
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  await repairButton.click();
  await expect(page.getByLabel("AI 修复差异预览")).toContainText("AI修改后的e技能设计", {timeout: 20000});
  await expect(page.getByLabel("AI 修复差异预览").locator('[data-changed="true"]')).not.toHaveCount(0);
  expect(repairRequests).toBe(1);
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-ai-repair-before.png"), fullPage: true});

  await page.getByRole("button", {name: "接受并保存修复建议"}).click();
  await expect(page.getByLabel("AI 修复差异预览")).toHaveCount(0);
  const currentTask = page.locator(".combat-current-task");
  await expect(currentTask).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_CONSTELLATIONS");
  await expect(currentTask).toContainText("技能机制已保存；下一步设计 C1–C6 命座");
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-ai-repair-after.png"), fullPage: true});
  const historicalStageB = page.locator(".combat-generation-stages li").filter({hasText: "技能机制展开"});
  await expect(historicalStageB).toContainText("历史失败");

  const repairedDraft = await (await request.get(draftUrl)).json();
  expect(repairedDraft.draft_status).toBe("COMPLETE_DRAFT");
  expect(repairedDraft.validation).toMatchObject({contract: "combat_authoring_draft_v1", status: "INCOMPLETE", revision: repairedDraft.revision});
  expect(repairedDraft.validation.issues.some((issue: {field_path: string}) => issue.field_path === "skills.e.description")).toBe(false);
  expect(repairedDraft.completion_plan.missing_skill_slots).toHaveLength(0);
  expect(repairedDraft.completion_plan.needs_constellations).toBe(true);
  expect(repairedDraft.draft.skills.e.description).toBe("AI修改后的e技能设计");
  expect(repairedDraft.draft.skills.support).toEqual(draftBefore.draft.skills.support);
  expect(repairedDraft.draft.skills.basic_attack).toEqual(draftBefore.draft.skills.basic_attack);

  const historicalRun = await (await request.get(runUrl)).json();
  expect(historicalRun.status).toBe("FAILED");
  expect(historicalRun.stage_status.skill_mechanics).toBe("FAILED");
  expect(historicalRun.audits.filter((audit: {attempt_id?: string}) => Boolean(audit.attempt_id))).toHaveLength(
    failedRunBefore.audits.filter((audit: {attempt_id?: string}) => Boolean(audit.attempt_id)).length + 1,
  );
  await expect(panel.getByLabel("当前草稿问题")).toContainText("当前草稿校验");
  await openRunHistory(page);
  await expect(page.locator(".combat-run-history")).toContainText("历史任务仍记录为失败");

  await page.reload();
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_CONSTELLATIONS", {timeout: 20000});
  const reopenedHistory = page.locator(".combat-run-history");
  await expect(page.locator(".combat-workbench-history")).not.toHaveAttribute("open", "");
  await openRunHistory(page);
  await expect(reopenedHistory).toContainText("历史任务仍记录为失败");
  await expect(reopenedHistory.locator(".combat-generation-stages")).toBeVisible();
  const reopenedRun = await (await request.get(runUrl)).json();
  const reopenedDraft = await (await request.get(draftUrl)).json();
  expect(reopenedRun.status).toBe("FAILED");
  expect(reopenedDraft.validation.status).toBe("INCOMPLETE");
  expect(repairRequests).toBe(1);
});

test("accepted repair reports a different skill that still fails current-draft validation", async ({page, request}) => {
  const {runId} = await startFromWorkspace(page, "REPAIR_ACCEPTANCE_REMAINDER");
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  const runBefore = await (await request.get(runUrl)).json();
  const panel = await openAuthoringDraft(page);
  const draftBefore = await (await request.get(draftUrl)).json();
  expect(runBefore.status).toBe("FAILED");
  expect(draftBefore.validation.status).toBe("INCOMPLETE");
  expect(draftBefore.validation.issues.map((issue: {field_path: string}) => issue.field_path)).toEqual(
    expect.arrayContaining(["skills.e.description", "skills.support"]),
  );

  const eIssue = draftBefore.validation.issues.find((issue: {field_path: string}) => issue.field_path === "skills.e.description");
  const eIssueRow = panel.getByLabel("当前草稿问题").getByRole("listitem").filter({hasText: eIssue.message});
  acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 2 次"));
  await eIssueRow.getByRole("button", {name: "AI 修复此问题"}).click();
  await expect(page.getByLabel("AI 修复差异预览")).toContainText("AI修改后的e技能设计", {timeout: 20000});
  await page.getByRole("button", {name: "接受并保存修复建议"}).click();

  await expect(panel.getByRole("status")).toContainText("E已通过当前 Authoring Draft 校验");
  await expect(panel.getByRole("status")).toContainText("support 技能尚未生成");
  const currentDraft = await (await request.get(draftUrl)).json();
  expect(currentDraft.validation.status).toBe("INCOMPLETE");
  const currentIssuePaths = currentDraft.validation.issues.map((issue: {field_path: string}) => issue.field_path);
  expect(currentIssuePaths).toContain("skills.support");
  expect(currentIssuePaths).not.toContain("skills.e");
  expect(currentDraft.draft.skills.e.description).toBe("AI修改后的e技能设计");
  expect(currentDraft.draft.skills.support).toBeUndefined();
  const supportIssue = currentDraft.validation.issues.find((issue: {field_path: string}) => issue.field_path === "skills.support");
  const supportIssueRow = panel.getByLabel("当前草稿问题").getByRole("listitem").filter({hasText: supportIssue.message});
  await expect(supportIssueRow.getByRole("button", {name: "AI 修复此问题"})).toBeVisible();

  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_SKILLS");
  await expect(page.locator(".combat-current-task")).toContainText("当前草稿仍缺 1 项必需技能");
  const runAfter = await (await request.get(runUrl)).json();
  expect(runAfter.status).toBe("FAILED");

  await openRunHistory(page);
  await expect(page.locator(".combat-run-history")).toContainText("历史任务仍记录为失败");
});

test("main workbench completes skills, C1-C6, numeric design, and persisted sign-off in order", async ({page, request}) => {
  test.setTimeout(120_000);
  const characterId = "char_combat_finalization_fixture";
  const initialFormalCharacter = await (await request.get(fakeApi(`/api/combat-designer/characters/${characterId}`))).json();
  const initialFormalKit = initialFormalCharacter.kit;
  const {runId} = await startProductForCanonRole(
    page,
    request,
    characterId,
    "VNext完整数值覆盖测试：完整设计一个带有独立资源循环的强袭角色。",
  );
  const runUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}`);
  const draftUrl = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft`);
  const skillRun = await (await request.get(runUrl)).json();
  const skillDraft = await (await request.get(draftUrl)).json();

  expect(skillRun.workflow_mode).toBe("product_workbench_vnext");
  expect(skillRun.max_provider_calls).toBe(4);
  expect(skillRun.stage_status.skill_mechanics).toBe("SUCCEEDED");
  expect(skillRun.stage_status.numeric_constellations).toBe("NOT_STARTED");
  expect(skillRun.core_proposal.resources).toEqual(expect.arrayContaining([
    expect.objectContaining({
      resource_id: "frost_momentum",
      gained_by_slots: expect.arrayContaining(["basic_attack", "e"]),
      spent_by_slots: ["q"],
    }),
  ]));
  expect(skillRun.skill_proposal.skills.basic_attack.actions.map((item: {kind: string}) => item.kind))
    .toEqual(expect.arrayContaining(["resource_gain", "state_apply"]));
  expect(skillRun.skill_proposal.skills.e.actions.map((item: {kind: string}) => item.kind))
    .toEqual(expect.arrayContaining(["resource_gain", "state_apply"]));
  expect(skillRun.skill_proposal.skills.q.actions.map((item: {kind: string}) => item.kind))
    .toEqual(expect.arrayContaining(["resource_spend", "state_consume"]));
  expect(skillRun.skill_proposal.skills.support.actions[0]).toMatchObject({
    kind: "team_followup",
    machine_event: null,
  });
  expect(skillDraft.draft.skills.support.actions.join(" ")).toContain("当前 Runtime 尚不能表达跨行动延迟结算。");
  expect(skillDraft.draft.numeric).toBeNull();
  expect(skillDraft.mechanic_recovery_sources.map((item: {source_id: string}) => item.source_id)).toEqual([
    "skills.basic_attack", "skills.e", "skills.passive", "skills.q", "skills.r", "skills.support", "states.0",
  ]);
  expect(skillDraft.completion_plan.needs_constellations).toBe(true);
  expect(skillDraft.completion_plan.needs_numeric_values).toBe(true);
  const initialWorkbench = page.getByLabel("可编辑创作草稿");
  const nextAction = page.locator(".combat-current-task");
  if (await nextAction.getAttribute("data-next-action") === "REVIEW_AUTHORING_MECHANICS") {
    await nextAction.getByRole("button", {name: "审核 Stage B 结构化候选"}).click();
    await initialWorkbench.locator('[data-product-step="skills"]').click();
    await initialWorkbench.getByLabel("确认全部 AI 预填技能机制").check();
    const confirmStates = initialWorkbench.getByLabel("确认 AI 预填的全部状态来源");
    if (await confirmStates.count()) await confirmStates.check();
    const mechanicSave = page.waitForResponse((response) =>
      response.request().method() === "PUT" && response.url().endsWith(`/generation-runs/${runId}/authoring-draft`),
    );
    await initialWorkbench.getByRole("button", {name: "保存创作草稿", exact: true}).click();
    expect((await mechanicSave).ok()).toBeTruthy();
    await expect(nextAction).toHaveAttribute("data-next-action", "COMPLETE_AUTHORING_MECHANICS", {timeout: 20000});
  }
  if (await nextAction.getAttribute("data-next-action") === "COMPLETE_AUTHORING_MECHANICS") {
    const stageBSavedDraft = await (await request.get(draftUrl)).json();
    expect(stageBSavedDraft.revision).toBe(skillDraft.revision + 1);
    expect(stageBSavedDraft.mechanic_recovery_sources.map((item: {source_id: string}) => item.source_id))
      .toEqual(["skills.support"]);
    expect(stageBSavedDraft.typed_mechanic_sync.skills.support).not.toBe("CURRENT");
    expect(stageBSavedDraft.typed_mechanic_sync.skills.basic_attack).toBe("CURRENT");
    expect(stageBSavedDraft.typed_mechanic_sync.skills.e).toBe("CURRENT");
    expect(stageBSavedDraft.typed_mechanic_sync.skills.q).toBe("CURRENT");
    expect(stageBSavedDraft.typed_mechanic_sync.states).toBe("CURRENT");
    const stageBMechanics = stageBSavedDraft.draft.skills;
    expect(stageBMechanics.basic_attack.typed_mechanic.actions.find((item: {kind: string}) => item.kind === "resource_gain"))
      .toMatchObject({reference_id: "frost_momentum", machine_event: "direct_hit"});
    expect(stageBMechanics.e.typed_mechanic.actions.find((item: {kind: string}) => item.kind === "resource_gain"))
      .toMatchObject({reference_id: "frost_momentum", machine_event: "direct_hit"});
    expect(stageBMechanics.q.typed_mechanic.actions.find((item: {kind: string}) => item.kind === "resource_spend"))
      .toMatchObject({reference_id: "frost_momentum", machine_event: "direct_hit"});
    expect(stageBMechanics.q.typed_mechanic.actions.find((item: {kind: string}) => item.kind === "state_consume"))
      .toMatchObject({reference_id: "fake_frost_window", machine_event: "direct_hit"});
    await expect(nextAction).toHaveAttribute("data-next-action", "COMPLETE_AUTHORING_MECHANICS");

    const numericProposalPath = fakeApi(`/api/combat-designer/ai/generation-runs/${runId}/authoring-draft/propose-numeric`);
    const authoringNumericAuditCount = skillRun.audits.filter((audit: {stage: string}) => audit.stage === "authoring_numeric").length;
    for (const blockedRequest of [
      {proposal_scope: "constellations"},
      {proposal_scope: "all"},
      {proposal_scope: "all", target_constellation_id: "C4"},
    ]) {
      const blockedResponse = await request.post(numericProposalPath, {
        data: {
          ...blockedRequest,
          expected_revision: stageBSavedDraft.revision,
          allow_unapplied_retry: true,
        },
      });
      expect(blockedResponse.status()).toBe(409);
      const blockedBody = await blockedResponse.json();
      expect(blockedBody.error.code).toBe("COMBAT_AUTHORING_MECHANICS_REQUIRED");
      expect(blockedBody.error.details.unresolved_source_ids).toEqual(["skills.support"]);
      expect(blockedBody.error.details.provider_call_count).toBe(0);
    }
    const runAfterBlockedRequests = await (await request.get(runUrl)).json();
    expect(runAfterBlockedRequests.audits.filter((audit: {stage: string}) => audit.stage === "authoring_numeric"))
      .toHaveLength(authoringNumericAuditCount);
    expect((await (await request.get(draftUrl)).json()).revision).toBe(stageBSavedDraft.revision);

    const recoveryResponse = page.waitForResponse((response) =>
      response.request().method() === "POST" && response.url().endsWith("/propose-mechanic-recovery"),
    );
    acceptProviderConsent(page, (message) => expect(message).toContain("最多调用模型 1 次"));
    await nextAction.getByRole("button", {name: "AI 批量补全结构化机制"}).click();
    const recoveryHttpResponse = await recoveryResponse;
    expect(recoveryHttpResponse.ok()).toBeTruthy();
    const mechanicRecoveryCandidate = await recoveryHttpResponse.json();
    expect(mechanicRecoveryCandidate.expected_revision).toBe(stageBSavedDraft.revision);
    expect(mechanicRecoveryCandidate.skill_suggestions.map((item: {source_id: string}) => item.source_id))
      .toEqual(["skills.support"]);
    expect(mechanicRecoveryCandidate.skill_suggestions[0].runtime_check.status).toBe("RUNTIME_GAP");
    expect(mechanicRecoveryCandidate.skill_suggestions[0].runtime_gap_reasons).toHaveLength(1);
    const recoveryReview = page.getByTestId("mechanic-recovery-review");
    await expect(recoveryReview).toBeVisible();
    await expect(recoveryReview).toContainText("Runtime 能力缺口");
    const pendingSuggestions = recoveryReview.getByRole("button", {name: "接受此建议", exact: true});
    const suggestionCount = await pendingSuggestions.count();
    expect(suggestionCount).toBeGreaterThan(0);
    for (let index = 0; index < suggestionCount; index += 1) {
      await recoveryReview.getByRole("button", {name: "接受此建议", exact: true}).first().click();
    }
    const recoverySave = page.waitForResponse((response) =>
      response.request().method() === "PUT" && response.url().endsWith(`/generation-runs/${runId}/authoring-draft`),
    );
    await recoveryReview.getByRole("button", {name: "保存已确认项并重新检查"}).click();
    expect((await recoverySave).ok()).toBeTruthy();
    const mechanicsAfterBatchSave = await (await request.get(draftUrl)).json();
    expect(mechanicsAfterBatchSave.revision).toBe(stageBSavedDraft.revision + 1);
    expect(mechanicsAfterBatchSave.mechanic_recovery_sources).toEqual([]);
    expect(Object.values(mechanicsAfterBatchSave.typed_mechanic_sync.skills)).toEqual([
      "CURRENT", "CURRENT", "CURRENT", "CURRENT", "CURRENT", "CURRENT",
    ]);
    expect(mechanicsAfterBatchSave.typed_mechanic_sync.states).toBe("CURRENT");
    expect(mechanicsAfterBatchSave.draft.skills.support.typed_mechanic.actions[0].machine_event).toBeNull();
    expect(mechanicsAfterBatchSave.runtime_gaps.length).toBeGreaterThan(0);
    await expect(nextAction).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_CONSTELLATIONS", {timeout: 20000});
  }
  await expect(nextAction).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_CONSTELLATIONS");
  await expect(initialWorkbench.locator("[data-product-step]")).toHaveCount(5);
  await initialWorkbench.locator('[data-product-step="role"]').click();
  await expect(initialWorkbench.locator('[data-product-step="role"]')).toHaveAttribute("aria-current", "step");
  await expect(initialWorkbench.locator(".combat-authoring-brief")).toContainText("独立资源循环");
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-role.png"), fullPage: true});
  await initialWorkbench.locator('[data-product-step="skills"]').click();
  await expect(initialWorkbench).toContainText("普通攻击");
  const readableMechanics = await initialWorkbench.evaluate((element) => element instanceof HTMLElement ? element.innerText : element.textContent ?? "");
  expect(readableMechanics).not.toMatch(/damage\s*·\s*skill_hit\s*·\s*enemy\s*·\s*percent_atk/);
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-skills.png"), fullPage: true});

  acceptProviderConsent(page, (message) => {
    expect(message).toContain("C1–C6 命座");
    expect(message).toContain("最多调用模型 1 次");
  });
  await page.getByRole("button", {name: "生成六命座", exact: true}).click();
  const constellationProposal = page.getByTestId("authoring-proposal-diff");
  await expect(constellationProposal).toBeVisible({timeout: 20000});
  await expect(constellationProposal).toContainText("命座效果6");
  const pendingConstellationRun = await (await request.get(runUrl)).json();
  expect(pendingConstellationRun.authoring_numeric_proposal.proposal_scope).toBe("constellations");
  expect(pendingConstellationRun.authoring_numeric_proposal.numeric.values).toEqual([]);
  const constellationAttemptCount = pendingConstellationRun.audits.filter((audit: {attempt_id?: string}) => audit.attempt_id).length;
  await page.reload();
  await expect(page.getByTestId("authoring-proposal-diff")).toContainText("命座效果6", {timeout: 20000});
  expect((await (await request.get(runUrl)).json()).audits.filter((audit: {attempt_id?: string}) => audit.attempt_id)).toHaveLength(constellationAttemptCount);

  await page.getByTestId("authoring-proposal-diff").getByRole("button", {name: "接受并保存六命座"}).click();
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "CONTINUE_AUTHORING_NUMERIC");
  const savedConstellations = await (await request.get(draftUrl)).json();
  expect(savedConstellations.draft.numeric.values).toEqual([]);
  expect(savedConstellations.draft.numeric.constellations).toHaveLength(6);
  expect(savedConstellations.completion_plan.needs_constellations).toBe(false);
  expect(savedConstellations.completion_plan.needs_numeric_values).toBe(true);
  const authoringEditor = page.getByLabel("可编辑创作草稿");
  await authoringEditor.locator('[data-product-step="constellations"]').click();
  await authoringEditor.locator(".combat-constellation-selector button").nth(3).click();
  await expect(authoringEditor.getByLabel("C4命座效果")).toBeVisible();
  await expect(authoringEditor.locator('[data-diagnostic-constellation="C4"]')).toBeVisible();
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-constellations.png"), fullPage: true});

  acceptProviderConsent(page, (message) => {
    expect(message).toContain("技能与命座数值");
    expect(message).toContain("最多调用模型 1 次");
  });
  await page.getByRole("button", {name: "设计数值", exact: true}).click();
  const numericProposal = page.getByTestId("authoring-proposal-diff");
  await expect(numericProposal).toBeVisible({timeout: 20000});
  await expect(numericProposal).toContainText("E伤害倍率");
  const pendingNumericRun = await (await request.get(runUrl)).json();
  expect(pendingNumericRun.authoring_numeric_proposal.proposal_scope).toBe("numbers");
  expect(pendingNumericRun.authoring_numeric_proposal.numeric.constellations).toEqual([]);
  const requiredNumericTargetIds = savedConstellations.numeric_target_catalog.targets
    .filter((target: {eligible?: boolean; required: boolean; fixed_value?: string | null}) =>
      target.eligible !== false && target.required && target.fixed_value == null,
    )
    .map((target: {key: string}) => target.key)
    .sort();
  const proposedNumericTargetIds = pendingNumericRun.authoring_numeric_proposal.numeric.values
    .map((value: {target_id: string}) => value.target_id)
    .sort();
  expect(proposedNumericTargetIds).toEqual(requiredNumericTargetIds);
  expect(pendingNumericRun.authoring_numeric_proposal.validation_issues).toEqual([]);
  expect(pendingNumericRun.authoring_numeric_proposal.mapping_status).toBe("MAPPED");
  expect(pendingNumericRun.authoring_numeric_proposal.overall_assessment.uncovered_numeric_targets).toEqual([]);
  const numericAttemptCount = pendingNumericRun.audits.filter((audit: {attempt_id?: string}) => audit.attempt_id).length;
  await page.reload();
  await expect(page.getByTestId("authoring-proposal-diff")).toContainText("E伤害倍率", {timeout: 20000});
  expect((await (await request.get(runUrl)).json()).audits.filter((audit: {attempt_id?: string}) => audit.attempt_id)).toHaveLength(numericAttemptCount);

  await page.getByTestId("authoring-proposal-diff").getByRole("button", {name: "接受并保存数值"}).click();
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "REVIEW_DESIGN");
  const completeDraft = await (await request.get(draftUrl)).json();
  expect(completeDraft.validation.status).toBe("PASSED");
  expect(completeDraft.draft.numeric.constellations).toHaveLength(6);
  expect(completeDraft.draft.numeric.values[0].level_values).toHaveLength(15);
  await expect(page.locator(".combat-workbench-history")).not.toHaveAttribute("open", "");
  await expect(page.getByTestId("combat-generation-run")).not.toBeVisible();
  await expect(page.locator(".combat-generation-stages")).not.toBeVisible();
  await expect(page.getByTestId("current-authoring-validation")).toContainText("当前草稿字段完整");
  await expect(page.getByTestId("combat-authoring-semantic-review-note")).toContainText("不代表机制语义与数值合理性已验证");
  await authoringEditor.locator('[data-product-step="numbers"]').click();
  await authoringEditor.getByRole("navigation", {name: "按技能和命座筛选数值"})
    .getByRole("button", {name: /^E\b/}).click();
  const eDamageValue = page.getByLabel("数值 E伤害倍率");
  await expect(eDamageValue).toHaveValue("120");
  await expect(authoringEditor.getByLabel("E伤害倍率成长等级")).toHaveValue("1");
  await expect(authoringEditor.getByTestId("selected-numeric-value")).toContainText("等级 1：");
  await eDamageValue.fill("125");
  const numericSaveResponse = page.waitForResponse((response) =>
    new URL(response.url()).pathname.endsWith(`/generation-runs/${runId}/authoring-draft`)
    && response.request().method() === "PUT",
  );
  await page.getByRole("button", {name: "保存创作草稿"}).click();
  expect((await numericSaveResponse).ok()).toBeTruthy();
  const manuallyEditedDraft = await (await request.get(draftUrl)).json();
  expect(manuallyEditedDraft.draft.numeric.values[0].value).toBe("125");

  await authoringEditor.locator('[data-product-step="constellations"]').click();
  await authoringEditor.locator(".combat-constellation-selector button").nth(3).click();
  const c4BeforeManualRename = await (await request.get(draftUrl)).json();
  const c4NameField = authoringEditor.getByLabel("C4命座名称");
  await c4NameField.fill("手动校准的 C4 名称");
  const manualNameSave = page.waitForResponse((response) =>
    response.request().method() === "PUT" && new URL(response.url()).pathname.endsWith(`/generation-runs/${runId}/authoring-draft`),
  );
  await c4NameField.press("Tab");
  expect((await manualNameSave).ok()).toBeTruthy();
  const manuallyRenamedC4 = await (await request.get(draftUrl)).json();
  expect(manuallyRenamedC4.draft.numeric.constellations.find((item: {id: string}) => item.id === "C4").name).toBe("手动校准的 C4 名称");
  expect(manuallyRenamedC4.draft.numeric.constellations.find((item: {id: string}) => item.id === "C4").effect)
    .toBe(c4BeforeManualRename.draft.numeric.constellations.find((item: {id: string}) => item.id === "C4").effect);

  await authoringEditor.locator('[data-product-step="skills"]').click();
  await authoringEditor.locator(".combat-authoring-skill-rail button").nth(2).click();
  const beforeSkillRename = await (await request.get(draftUrl)).json();
  acceptProviderConsent(page, (message) => {
    expect(message).toContain("E 技能名称");
    expect(message).toContain("最多调用模型 2 次");
  });
  await authoringEditor.getByRole("button", {name: "AI 重新命名"}).click();
  const eNameProposal = authoringEditor.getByTestId("authoring-name-proposal-e");
  await expect(eNameProposal).toBeVisible({timeout: 20000});
  await expect(eNameProposal.locator(".combat-name-candidate")).toHaveCount(3);
  await eNameProposal.getByRole("radio").nth(1).check();
  const applyEName = page.waitForResponse((response) => response.request().method() === "POST" && new URL(response.url()).pathname.includes("/name-proposals/") && new URL(response.url()).pathname.endsWith("/apply"));
  await eNameProposal.getByRole("button", {name: "应用并保存此名称"}).click();
  expect((await applyEName).ok()).toBeTruthy();
  await expect(authoringEditor.getByText(/已应用并保存/)).toBeVisible();
  await expect(authoringEditor.getByTestId("recent-applied-name-change")).toContainText("燕返");
  const renamedSkill = await (await request.get(draftUrl)).json();
  expect(renamedSkill.draft.skills.e.name).toBe("燕返");
  expect(renamedSkill.draft.skills.e.description).toBe(beforeSkillRename.draft.skills.e.description);
  expect(renamedSkill.draft.skills.e.trigger).toBe(beforeSkillRename.draft.skills.e.trigger);
  expect(renamedSkill.draft.skills.e.actions).toEqual(beforeSkillRename.draft.skills.e.actions);
  expect(renamedSkill.draft.numeric).toEqual(manuallyRenamedC4.draft.numeric);

  await authoringEditor.locator('[data-product-step="constellations"]').click();
  await authoringEditor.locator(".combat-constellation-selector button").nth(3).click();
  const beforeC4AiRename = await (await request.get(draftUrl)).json();
  acceptProviderConsent(page, (message) => {
    expect(message).toContain("C4 命座名称");
    expect(message).toContain("最多调用模型 1 次");
  });
  await authoringEditor.getByRole("button", {name: "AI 重新命名"}).click();
  const c4NameProposal = authoringEditor.getByTestId("authoring-name-proposal-C4");
  await expect(c4NameProposal).toBeVisible({timeout: 20000});
  await c4NameProposal.getByRole("radio").first().check();
  const applyC4Name = page.waitForResponse((response) => response.request().method() === "POST" && new URL(response.url()).pathname.includes("/name-proposals/") && new URL(response.url()).pathname.endsWith("/apply"));
  await c4NameProposal.getByRole("button", {name: "接受修改"}).click();
  expect((await applyC4Name).ok()).toBeTruthy();
  await expect(authoringEditor.getByTestId("recent-applied-name-change")).toContainText("霜律第一拍");
  const renamedC4 = await (await request.get(draftUrl)).json();
  expect(renamedC4.draft.numeric.constellations.find((item: {id: string}) => item.id === "C4").name).toBe("霜律第一拍");
  expect(renamedC4.draft.numeric.constellations.find((item: {id: string}) => item.id === "C4").effect)
    .toBe(beforeC4AiRename.draft.numeric.constellations.find((item: {id: string}) => item.id === "C4").effect);
  for (const item of beforeC4AiRename.draft.numeric.constellations) {
    if (item.id !== "C4") {
      expect(renamedC4.draft.numeric.constellations.find((saved: {id: string}) => saved.id === item.id)).toEqual(item);
    }
  }
  expect(renamedC4.draft.numeric.values).toEqual(beforeC4AiRename.draft.numeric.values);

  const groupC4Before = await (await request.get(draftUrl)).json();
  acceptProviderConsent(page, (message) => {
    expect(message).toContain("整组六命座名称");
    expect(message).toContain("最多调用模型 1 次");
  });
  await authoringEditor.getByRole("button", {name: "AI 优化整组六命座名称"}).click();
  const constellationGroup = authoringEditor.getByLabel("整组六命座名称协调建议");
  const constellationNameTable = constellationGroup.getByRole("table", {name: "六命座名称新旧对比"});
  await expect(constellationNameTable).toBeVisible({timeout: 20000});
  await constellationNameTable.getByLabel("C1批量名称候选").selectOption("2");
  await constellationNameTable.getByLabel("C6批量名称候选").selectOption("1");
  for (const id of ["C2", "C3", "C4", "C5"]) {
    await constellationNameTable.getByLabel(`选择接受${id}新名称`).uncheck();
  }
  const applyC1GroupName = page.waitForResponse((response) =>
    response.request().method() === "POST"
    && new URL(response.url()).pathname.includes("/name-proposals/")
    && new URL(response.url()).pathname.endsWith("/apply"),
  );
  await constellationGroup.getByRole("button", {name: "只接受选中的新名称"}).click();
  expect((await applyC1GroupName).ok()).toBeTruthy();
  const partialGroupSaved = await (await request.get(draftUrl)).json();
  expect(partialGroupSaved.draft.numeric.constellations.find((item: {id: string}) => item.id === "C1").name).toBe("白昼协奏");
  expect(partialGroupSaved.draft.numeric.constellations.find((item: {id: string}) => item.id === "C6").name).toBe("银弦折光");
  for (const item of groupC4Before.draft.numeric.constellations) {
    if (item.id !== "C1" && item.id !== "C6") {
      expect(partialGroupSaved.draft.numeric.constellations.find((saved: {id: string}) => saved.id === item.id).name).toBe(item.name);
    }
    expect(partialGroupSaved.draft.numeric.constellations.find((saved: {id: string}) => saved.id === item.id).effect).toBe(item.effect);
  }
  expect(partialGroupSaved.draft.numeric.values).toEqual(groupC4Before.draft.numeric.values);
  await page.reload();
  const restoredEditor = await openAuthoringDraft(page);
  await restoredEditor.locator('[data-product-step="skills"]').click();
  await restoredEditor.locator(".combat-authoring-skill-rail button").nth(2).click();
  await expect(restoredEditor.getByLabel("E创作名称")).toHaveValue("燕返");
  await restoredEditor.locator('[data-product-step="constellations"]').click();
  await restoredEditor.locator(".combat-constellation-selector button").nth(3).click();
  await expect(restoredEditor.getByLabel("C4命座名称")).toHaveValue("霜律第一拍");
  await restoredEditor.locator(".combat-authoring-name-group-proposal").getByRole("button", {name: "拒绝整组命名建议"}).click();
  expect((await (await request.get(runUrl)).json()).authoring_name_proposals).toEqual([]);

  await page.getByRole("button", {name: "审核角色设计", exact: true}).click();
  const namingReview = page.getByLabel("完整角色设计审核");
  await expect(namingReview).toContainText("燕返");
  await expect(namingReview).toContainText("霜律第一拍");
  await expect(namingReview).toContainText("白昼协奏");
  await expect(namingReview).toContainText("银弦折光");

  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-numbers.png"), fullPage: true});
  await page.setViewportSize({width: 390, height: 844});
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-mobile.png"), fullPage: true});
  const mobileOverflow = await page.evaluate(() => {
    const viewportWidth = document.documentElement.clientWidth;
    const elements = Array.from(document.querySelectorAll<HTMLElement>("body *"));
    const parentChain = [];
    for (let element = document.querySelector<HTMLElement>(".combat-authoring-draft"); element; element = element.parentElement) {
      const bounds = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      parentChain.push({
        tag: element.tagName.toLowerCase(),
        className: typeof element.className === "string" ? element.className : "",
        width: Math.round(bounds.width),
        left: Math.round(bounds.left),
        right: Math.round(bounds.right),
        minWidth: style.minWidth,
        maxWidth: style.maxWidth,
        gridTemplateColumns: style.gridTemplateColumns,
      });
    }
    return {
      viewportWidth,
      documentWidth: document.documentElement.scrollWidth,
      parentChain,
      offenders: elements
        .map((element) => {
          const bounds = element.getBoundingClientRect();
          return {
            tag: element.tagName.toLowerCase(),
            className: typeof element.className === "string" ? element.className : "",
            label: element.getAttribute("aria-label"),
            width: Math.round(bounds.width),
            right: Math.round(bounds.right),
            scrollWidth: element.scrollWidth,
          };
        })
        .filter((item) => item.right > viewportWidth + 1 || item.scrollWidth > item.width + 1)
        .sort((left, right) => right.right - left.right)
        .slice(0, 16),
    };
  });
  expect(mobileOverflow.documentWidth <= mobileOverflow.viewportWidth, JSON.stringify(mobileOverflow)).toBeTruthy();
  await page.setViewportSize({width: 1440, height: 900});

  await page.getByRole("button", {name: "审核角色设计", exact: true}).click();
  const review = page.getByLabel("完整角色设计审核");
  await expect(review).toBeVisible();
  await expect(review).toContainText("技能设计");
  await expect(review).toContainText("六命座");
  await expect(review).toContainText("E伤害倍率");
  await expect(review).toContainText("机制与验证边界");
  await expect(review).toContainText("创作定稿只确认人类审核的设计内容");
  const runtimeGapAck = review.getByRole("checkbox", {name: /我接受以上 Runtime 缺口/});
  if (await runtimeGapAck.count()) await runtimeGapAck.check();
  await expect(review.getByRole("button", {name: "确认创作定稿"})).toBeEnabled();
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-review.png"), fullPage: true});
  await expect(review.getByRole("link", {name: "返回角色工作区"})).toBeVisible();
  await review.getByRole("button", {name: "确认创作定稿"}).click();

  await expect(review).toContainText("创作设计已在 Studio 内定稿并保存在 Authoring Draft");
  await expect(review).toContainText("尚未编译或验证");
  await page.screenshot({path: evidenceScreenshot("combat-designer-vnext-finalized.png"), fullPage: true});
  const finalized = await (await request.get(draftUrl)).json();
  expect(finalized.draft.finalization.status).toBe("FINALIZED");
  expect(finalized.draft.finalization.finalized_revision).toBe(finalized.revision);
  expect(finalized.mechanism_status).toMatch(/NOT_RUN|WITH_GAPS/);
  expect(finalized.creative_finalized).toBe(true);
  expect(finalized.canon_finalized).toBe(false);
  expect(finalized.current_formal_combat_design).toEqual(initialFormalKit);

  const formalCharacter = await (await request.get(fakeApi(`/api/combat-designer/characters/${characterId}`))).json();
  expect(formalCharacter.kit).toEqual(initialFormalKit);

  await page.reload();
  await expect(page.getByLabel("完整角色设计审核")).toContainText("已定稿", {timeout: 20000});
  await expect(page.locator(".combat-current-task")).toHaveAttribute("data-next-action", "VIEW_FINAL_DESIGN");
  const reopenedView = page.getByLabel("完整角色设计审核");
  await expect(reopenedView).toContainText("创作设计已在 Studio 内定稿并保存在 Authoring Draft");
  await expect(reopenedView).toContainText("尚未发布到正式 Canon");
  await reopenedView.getByRole("button", {name: "继续修改设计"}).click();
  await expect(page.getByRole("button", {name: "保存创作草稿"})).toBeVisible();
  const reopenedDraft = await (await request.get(draftUrl)).json();
  expect(reopenedDraft.draft.finalization.status).toBe("IN_PROGRESS");
  expect(reopenedDraft.draft.numeric.constellations).toHaveLength(6);
  expect(reopenedDraft.draft.numeric.values[0].value).toBe("125");
  const reopenedWorkbench = page.getByLabel("可编辑创作草稿");
  await reopenedWorkbench.locator('[data-product-step="review"]').click();
  const gapAckAfterReopen = reopenedWorkbench.getByRole("checkbox", {name: /我接受以上 Runtime 缺口/});
  if (await gapAckAfterReopen.count()) await gapAckAfterReopen.check();
  await reopenedWorkbench.getByLabel("完整角色设计审核").getByRole("button", {name: "确认创作定稿"}).click();
  const refinalized = await (await request.get(draftUrl)).json();
  expect(refinalized.creative_finalized).toBe(true);
  const compileRequest = page.waitForRequest((req) => req.method() === "POST" && req.url().endsWith(`/api/combat-designer/authoring-drafts/${refinalized.draft_id}/compile`));
  await reopenedWorkbench.getByLabel("完整角色设计审核").getByRole("button", {name: "编译为 Runtime 候选"}).click();
  const compileHttpRequest = await compileRequest;
  const compileResponse = await compileHttpRequest.response();
  expect(compileResponse?.status()).toBe(200);
  const runtimeCandidate = await compileResponse!.json();
  expect(runtimeCandidate.runtime_draft.kit.authoring_source.authoring_draft_id).toBe(refinalized.draft_id);
  expect(runtimeCandidate.runtime_draft.review_state).toBe("REVIEW_REQUIRED");
  await expect(reopenedWorkbench.getByLabel("完整角色设计审核")).toContainText("候选已编译，尚未验证");
  await reopenedWorkbench.getByLabel("完整角色设计审核").getByRole("button", {name: /打开 Runtime 验证/}).click();
  expect(new URL(page.url()).searchParams.get("draft_id")).toBe(runtimeCandidate.runtime_draft.draft_id);
  const reopenedRuntime = await (await request.get(fakeApi(`/api/combat-designer/drafts/${runtimeCandidate.runtime_draft.draft_id}`))).json();
  expect(reopenedRuntime.kit.authoring_source.content_digest).toBe(refinalized.draft.finalization.content_digest);
  expect(reopenedRuntime.review_state).toBe("REVIEW_REQUIRED");
  expect(characterId).toBe("char_combat_finalization_fixture");
  const untouchedSourceCharacter = await (await request.get(fakeApi("/api/combat-designer/characters/char_launch_001"))).json();
  expect(untouchedSourceCharacter.kit.authoring_design).toBeNull();
});
