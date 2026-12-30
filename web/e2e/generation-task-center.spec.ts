import {expect, test, type Page} from "@playwright/test";

const STORAGE_KEY = "game-ai-agent:generation-tasks:v1";

function makeProposalGeneration(request: Record<string, unknown>) {
  const proposal = {
    draft_id: `draft_${String(request.request_id ?? "task")}`,
    proposal_version: "character_draft_proposal_v1",
    mode: "NEW_CHARACTER",
    generation_status: "GENERATED_DRAFT",
    review_status: "REVIEW_REQUIRED",
    canon_status: "NOT_RUN",
    frozen_name: "栖灯",
    name: "栖灯",
    legal_age_status: "unknown",
    gender: "female",
    faction_id: null,
    combat_role_profile: {primary_role: "support", secondary_roles: []},
    occupation: "路线记录员",
    social_role: null,
    design_pitch: "在队伍行动前标记安全的交接窗口。",
    personality: ["谨慎"],
    background: "只描述合成测试需要。",
    story_hook: "遇到一条记录缺页的路线。",
    ability_concept: null,
    knowledge_scope: null,
    relationship_ideas: [],
    visual_direction: null,
    missing_fields: ["social_role", "ability_concept", "knowledge_scope"],
    optional_missing_fields: ["relationship_ideas", "visual_direction"],
    field_issues: [],
    unmapped_fields: {},
    normalized_fields: [],
    new_design_fields: [
      "occupation", "social_role", "design_pitch", "background", "story_hook",
      "ability_concept", "knowledge_scope",
    ],
  };
  return {
    schema_version: "web-character-generation-proposal/0.1",
    status: "review_required",
    request,
    proposal,
    plan: null,
    validators: [{
      name: "proposal_review", status: "warning", code: "HUMAN_REVIEW_REQUIRED",
      severity: "warning", blocking: false, field_path: null,
      message: "提案待人工补充和审核；Canon 与设计评估尚未运行。", evidence_ids: [],
    }],
    model_invocations: [],
    usage_summary: {
      invocation_count: 0, reported_usage_count: 0, known_input_tokens: 0,
      known_output_tokens: 0, known_total_tokens: 0, complete: true,
    },
    pipeline: [
      {id: "generation", label: "V2 Proposal Generator", status: "passed", detail: "提案已生成。"},
      {id: "canon", label: "Canon Check", status: "skipped", detail: "提案阶段未运行 CanonChecker。"},
      {id: "evaluation", label: "Evaluation", status: "skipped", detail: "正式草案尚未提交审核。"},
    ],
    audit: {canon_checker_run: false, evaluation_run: false},
  };
}

function makeSkillRun(runId: string, status: "RUNNING" | "SUCCEEDED" | "CANCELLED" | "INTERRUPTED_UNKNOWN", cancelRequested = false) {
  return {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 4,
    run_id: runId,
    character_id: "char_seed_skill",
    brief: "合成技能任务。",
    source_fingerprint: "a".repeat(64),
    provider: "deepseek",
    model: "deepseek-flash",
    status,
    current_stage: status === "SUCCEEDED" ? "human_review" : "skill_mechanics",
    stage_status: {
      core_concept: "SUCCEEDED",
      skill_mechanics: status === "RUNNING" ? "RUNNING" : "SUCCEEDED",
      numeric_constellations: status === "SUCCEEDED" ? "SUCCEEDED" : "NOT_STARTED",
      compile: status === "SUCCEEDED" ? "SUCCEEDED" : "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: status === "SUCCEEDED" ? "REVIEW_REQUIRED" : "NOT_STARTED",
    },
    core_proposal: {schema_version: "combat_skillkit_concept_ir_v2"},
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: status === "INTERRUPTED_UNKNOWN" ? {
      code: "COMBAT_SKILLKIT_RUN_INTERRUPTED",
      stage: "skill_mechanics",
      reason_code: "PROCESS_RESTARTED_DURING_GENERATION",
      message: "服务在生成阶段退出；系统没有自动重试。",
      details: {provider_call_status: "UNKNOWN"},
    } : null,
    audits: [],
    cancel_requested: cancelRequested,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 6,
    manual_resume_call_limit: 1,
    created_at: new Date(Date.now() - 3000).toISOString(),
    updated_at: new Date().toISOString(),
  };
}

async function installStudioApi(
  page: Page,
  options: {
    allowComplete?: boolean;
    postDelayMs?: number;
    saveFailures?: number;
    proposalLabel?: string;
  } = {},
) {
  const state = {
    allowComplete: options.allowComplete ?? false,
    phase: "planner",
    postDelayMs: options.postDelayMs ?? 0,
    saveFailures: options.saveFailures ?? 0,
    jobPosts: 0,
    jobGets: 0,
    jobCancels: 0,
    savePosts: 0,
    savedCharacterWrites: 0,
    formalCanonWrites: 0,
    lastJobRequest: null as Record<string, unknown> | null,
    savedRecords: new Map<string, Record<string, unknown>>(),
    recordsByRequestId: new Map<string, Record<string, unknown>>(),
    skillRunGets: new Map<string, number>(),
    skillRunPosts: 0,
    skillCancels: 0,
    skillInterrupt: false,
    skillTransientFailures: 0,
    proposalLabel: options.proposalLabel ?? "栖灯",
  };
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    const fulfill = (status: number, body: unknown) => route.fulfill({
      status,
      contentType: "application/json",
      body: JSON.stringify(body),
    });

    if (path === "/api/system/readiness") {
      await fulfill(200, {
        status: "ready", ready: true, service_instance_id: "synthetic-instance",
        project_fingerprint: "a".repeat(64), database_fingerprint: "b".repeat(64),
        database_configured_path: "C:\\studio\\studio.db",
        database_opened_path: "C:\\studio\\studio.db",
        database_file_identity: "f4589764:00300000001c7853",
        database_schema_version: 11, database_readable: true,
        database_source_mode: "explicit", diagnostic_id: null,
      });
      return;
    }
    if (path === "/api/system/health") {
      await fulfill(200, {
        status: "ok", service: "synthetic", api_version: "test",
        character_generation_available: true,
      });
      return;
    }
    if (path === "/api/settings/llm") {
      await fulfill(200, {
        schema_version: "web-llm-provider-settings/0.1",
        configuration_source: "environment", configuration_status: "ready",
        provider: "deepseek", model: "deepseek-flash",
        base_url: "https://api.deepseek.com", api_key_configured: true,
        api_key_masked: "••••••••", credential_source: "environment",
        error_code: null,
        providers: [{
          id: "deepseek", label: "DeepSeek", requires_base_url: false,
          known_transport_models: [], supports_chat_completions: true,
        }],
      });
      return;
    }
    if (path === "/api/canon/entities") {
      await fulfill(200, {
        schema_version: "web-canon-entity-list/0.1",
        entities: [], entity_types: ["character"], total: 0,
      });
      return;
    }
    if (path === "/api/saved-characters" && method === "GET") {
      await fulfill(200, {schema_version: "web-saved-character-list/0.1", total: 0, characters: []});
      return;
    }
    if (path === "/api/saved-characters" && method === "POST") {
      state.savedCharacterWrites += 1;
      await fulfill(500, {error: {code: "UNEXPECTED_FORMAL_WRITE", message: "不得自动保存正式角色。", stage: "test", retryable: false, details: {}, audit: null}});
      return;
    }
    if (path === "/api/combat-designer/drafts" && method === "GET") {
      await fulfill(200, {schema_version: "combat-skillkit-drafts/2.0", drafts: [], authoring_drafts: []});
      return;
    }
    if (path === "/api/characters/proposals" && method === "GET") {
      const proposals = [...state.savedRecords.values()].map((record) => ({
        proposal_id: record.proposal_id,
        name: state.proposalLabel,
        review_state: "REVIEW_REQUIRED",
        canon_status: "NOT_RUN",
        revision: record.revision,
        created_at: record.created_at,
        updated_at: record.updated_at,
        mode: "NEW_CHARACTER",
        target_character_id: null,
      }));
      await fulfill(200, {
        schema_version: "web-character-draft-proposal-list/0.1",
        proposals, total: proposals.length,
      });
      return;
    }
    if (path === "/api/characters/proposals" && method === "POST") {
      state.savePosts += 1;
      const payload = request.postDataJSON() as {
        generation: { request: Record<string, unknown> };
        proposal: Record<string, unknown>;
      };
      if (state.saveFailures > 0) {
        state.saveFailures -= 1;
        await fulfill(503, {error: {
          code: "TEMP_PROPOSAL_SAVE_FAILED",
          message: "临时保存失败，请重试保存。",
          stage: "proposal_save",
          retryable: true,
          details: {},
          audit: null,
        }});
        return;
      }
      const requestId = String(payload.generation.request.request_id ?? "");
      const existing = state.recordsByRequestId.get(requestId);
      const record = existing ?? {
        schema_version: "web-character-draft-proposal-record/0.1",
        proposal_id: `saved_proposal_${state.recordsByRequestId.size + 1}`,
        review_state: "REVIEW_REQUIRED",
        canon_status: "NOT_RUN",
        revision: 1,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        generation: {
          ...makeProposalGeneration(payload.generation.request),
          proposal: payload.proposal,
        },
        proposal: payload.proposal,
        validation: null,
        sibling_proposals_by_concept_id: {},
      };
      if (!existing) {
        state.recordsByRequestId.set(requestId, record);
        state.savedRecords.set(String(record.proposal_id), record);
      }
      await fulfill(200, record);
      return;
    }
    const proposalRecordMatch = path.match(/^\/api\/characters\/proposals\/([^/]+)$/);
    if (proposalRecordMatch && method === "GET") {
      const record = state.savedRecords.get(decodeURIComponent(proposalRecordMatch[1]));
      if (!record) {
        await fulfill(404, {error: {code: "CHARACTER_PROPOSAL_NOT_FOUND", message: "提案不存在。", stage: "proposal_save", retryable: false, details: {}, audit: null}});
        return;
      }
      await fulfill(200, record);
      return;
    }
    if (proposalRecordMatch && method === "PUT") {
      const record = state.savedRecords.get(decodeURIComponent(proposalRecordMatch[1]));
      if (!record) {
        await fulfill(404, {error: {code: "CHARACTER_PROPOSAL_NOT_FOUND", message: "提案不存在。", stage: "proposal_save", retryable: false, details: {}, audit: null}});
        return;
      }
      const payload = request.postDataJSON() as {proposal: Record<string, unknown>};
      const updated = {...record, revision: Number(record.revision) + 1, proposal: payload.proposal, updated_at: new Date().toISOString()};
      state.savedRecords.set(String(record.proposal_id), updated);
      await fulfill(200, updated);
      return;
    }
    if (path === "/api/characters/generate/jobs" && method === "POST") {
      state.jobPosts += 1;
      const payload = request.postDataJSON() as Record<string, unknown>;
      state.lastJobRequest = payload;
      if (state.postDelayMs > 0) {
        await new Promise((resolve) => setTimeout(resolve, state.postDelayMs));
      }
      const jobId = String(payload.request_id ?? `job_${state.jobPosts}`);
      await fulfill(202, {
        schema_version: "web-live-job/0.2",
        job_id: jobId,
        kind: "character_generation",
        status: "PENDING",
        provider: "deepseek",
        model: "deepseek-flash",
        poll_after_ms: 250,
      });
      return;
    }
    const jobMatch = path.match(/^\/api\/characters\/generate\/jobs\/([^/]+)(?:\/(cancel))?$/);
    if (jobMatch) {
      const jobId = decodeURIComponent(jobMatch[1]);
      if (jobMatch[2] === "cancel" && method === "POST") {
        state.jobCancels += 1;
        await fulfill(200, {
          schema_version: "web-live-job/0.2",
          job_id: jobId,
          kind: "character_generation",
          status: "CANCELLED",
          provider: "deepseek",
          model: "deepseek-flash",
          elapsed_ms: 10,
          current_phase: null,
          result: null,
          error: null,
        });
        return;
      }
      if (method === "GET") {
        state.jobGets += 1;
        const registeredJobId = String(state.lastJobRequest?.request_id ?? "");
        if (!registeredJobId || registeredJobId !== jobId) {
          await fulfill(404, {error: {
            code: "LIVE_JOB_NOT_FOUND",
            message: "The live execution job was not found or has expired.",
            stage: "live_execution",
            retryable: false,
            details: {},
            audit: null,
          }});
          return;
        }
        if (!state.allowComplete) {
          await fulfill(200, {
            schema_version: "web-live-job/0.2",
            job_id: jobId,
            kind: "character_generation",
            status: "RUNNING",
            provider: "deepseek",
            model: "deepseek-flash",
            elapsed_ms: 12,
            current_phase: state.phase,
            result: null,
            error: null,
          });
          return;
        }
        const requestPayload = state.lastJobRequest ?? {
          brief: "设计一名合成角色。",
          hard_constraints: [],
          soft_preferences: [],
          forbidden_elements: [],
          desired_connections: [],
          request_id: jobId,
        };
        state.phase = "response_mapping";
        await fulfill(200, {
          schema_version: "web-live-job/0.2",
          job_id: jobId,
          kind: "character_generation",
          status: "SUCCEEDED",
          provider: "deepseek",
          model: "deepseek-flash",
          elapsed_ms: 30,
          current_phase: null,
          result: {
            ...makeProposalGeneration(requestPayload),
            proposal: {
              ...makeProposalGeneration(requestPayload).proposal,
              name: state.proposalLabel,
              frozen_name: state.proposalLabel,
            },
          },
          error: null,
        });
        return;
      }
    }
    if (path === "/api/combat-designer/ai/generation-runs" && method === "POST") {
      state.skillRunPosts += 1;
      await fulfill(500, {error: {code: "UNEXPECTED_SKILL_START", message: "测试不应重新提交生成任务。", stage: "test", retryable: false, details: {}, audit: null}});
      return;
    }
    const skillRunMatch = path.match(/^\/api\/combat-designer\/ai\/generation-runs\/([^/]+)(?:\/(cancel|resume))?$/);
    if (skillRunMatch) {
      const runId = decodeURIComponent(skillRunMatch[1]);
      if (skillRunMatch[2] === "cancel" && method === "POST") {
        state.skillCancels += 1;
        await fulfill(200, makeSkillRun(runId, "CANCELLED", true));
        return;
      }
      if (skillRunMatch[2] === "resume" && method === "POST") {
        await fulfill(500, {error: {code: "UNEXPECTED_SKILL_RESUME", message: "测试不应自动续跑。", stage: "test", retryable: false, details: {}, audit: null}});
        return;
      }
      if (method === "GET") {
        const count = (state.skillRunGets.get(runId) ?? 0) + 1;
        state.skillRunGets.set(runId, count);
        if (state.skillTransientFailures > 0) {
          state.skillTransientFailures -= 1;
          await fulfill(503, {error: {
            code: "TEMPORARY_BACKEND_FAILURE",
            message: "临时网络错误。",
            stage: "network",
            retryable: true,
            details: {},
            audit: null,
          }});
          return;
        }
        if (state.skillInterrupt) {
          await fulfill(404, {error: {
            code: "COMBAT_SKILLKIT_RUN_NOT_FOUND",
            message: "任务不存在。",
            stage: "generation_run",
            retryable: false,
            details: {},
            audit: null,
          }});
          return;
        }
        if (!state.allowComplete) {
          await fulfill(200, makeSkillRun(runId, "RUNNING"));
          return;
        }
        await fulfill(200, makeSkillRun(runId, "SUCCEEDED"));
        return;
      }
    }
    await fulfill(404, {error: {code: "TEST_API_NOT_STUBBED", message: `Unstubbed ${method} ${path}`, stage: "test", retryable: false, details: {}, audit: null}});
  });
  return state;
}

async function startLiveCharacterGeneration(page: Page, brief = "设计一名合成测试角色。") {
  await page.locator("#character-ai-brief").fill(brief);
  await page.locator("#character-execution-mode").selectOption("live");
  await page.getByRole("button", {name: "生成角色提案"}).click();
}

async function seedSkillTask(page: Page, status: "PENDING" | "RUNNING", runId = "run_seed_skill") {
  await page.evaluate(({key, runId, status}) => {
    localStorage.setItem(key, JSON.stringify({
      schema_version: 1,
      tasks: [{
        taskId: `skill:${runId}`,
        kind: "skill_generation",
        runId,
        clientRequestId: null,
        characterId: "char_seed_skill",
        characterLabel: "合成技能角色",
        status,
        currentStage: "skill_mechanics",
        generationContract: null,
        generationMode: "runtime",
        createdAt: Date.now() - 4000,
        updatedAt: Date.now() - 2000,
        startedAt: Date.now() - 4000,
        finishedAt: null,
        cancelRequested: false,
        resumeAvailable: false,
        pollError: null,
        errorMessage: null,
        source: "submitted",
        notified: false,
      }],
    }));
  }, {key: STORAGE_KEY, runId, status});
}

test("character generation continues across routes, auto-saves once, and opens the persisted proposal", async ({page}) => {
  const state = await installStudioApi(page);
  await page.goto("/studio");
  await page.locator("#character-ai-brief").waitFor();
  await startLiveCharacterGeneration(page);
  await expect(page.getByRole("button", {name: "生成任务", exact: true})).toHaveText("[生成任务 1]");
  await expect(page.getByRole("button", {name: "生成任务", exact: true})).toHaveText(/\[生成任务 1\]/, {timeout: 10_000});

  // Client-side navigation must not cancel or lose the accepted job.
  await page.getByRole("link", {name: "我的作品"}).click();
  await expect(page.getByTestId("my-works-page")).toBeVisible();
  expect(state.jobPosts).toBe(1);
  const getsBefore = state.jobGets;
  await expect.poll(() => state.jobGets).toBeGreaterThan(getsBefore);

  state.allowComplete = true;
  await expect(page.getByTestId("generation-task-toast")).toContainText("角色生成完成，提案已自动保存", {timeout: 15_000});
  await expect.poll(() => state.savePosts).toBe(1);
  // Completion does not force navigation away from the current page.
  await expect(page).toHaveURL(/\/saved-characters$/);
  await expect(page.getByRole("button", {name: "生成任务", exact: true})).toHaveText("[生成任务 1]");

  await page.getByRole("button", {name: "生成任务", exact: true}).click();
  const center = page.getByTestId("generation-task-center");
  const item = center.getByTestId("generation-task-item");
  await expect(item).toContainText("角色生成 · 栖灯");
  await expect(item).toContainText("已完成，提案已保存");
  await expect(center).not.toContainText("%");
  await item.getByRole("link", {name: "查看提案"}).click();
  await expect(page).toHaveURL(/\/studio\?proposal=/);
  await expect(page.getByRole("main", {name: "人物档案工作区"}).getByRole("heading", {name: "栖灯"})).toBeVisible({timeout: 15_000});
  expect(state.savedCharacterWrites).toBe(0);
  expect(state.formalCanonWrites).toBe(0);
});

test("returning to /studio while character generation is running restores the live progress bar and displays the finished proposal", async ({page}) => {
  const state = await installStudioApi(page);
  await page.goto("/studio");
  await page.locator("#character-ai-brief").waitFor();
  await startLiveCharacterGeneration(page, "切页后返回工作台应恢复动态进度条。");
  await expect(page.getByRole("progressbar")).toBeVisible({timeout: 10_000});

  await page.getByRole("link", {name: "我的作品"}).click();
  await expect(page.getByTestId("my-works-page")).toBeVisible();
  expect(state.jobPosts).toBe(1);

  await page.getByRole("link", {name: "角色设计", exact: true}).click();
  await expect(page.getByRole("progressbar")).toBeVisible({timeout: 10_000});
  await expect(page.locator(".concept-activity")).toContainText("规划设定与命名");
  await expect(page.getByText("开始设计新角色")).toHaveCount(0);

  state.allowComplete = true;
  await expect(page.getByRole("main", {name: "人物档案工作区"}).getByRole("heading", {name: "栖灯"})).toBeVisible({timeout: 15_000});
  expect(state.jobPosts).toBe(1);
  expect(state.savePosts).toBe(1);
  expect(state.savedCharacterWrites).toBe(0);
  expect(state.formalCanonWrites).toBe(0);
});

test("character auto-save failure keeps the result and supports explicit retry save only", async ({page}) => {
  const state = await installStudioApi(page, {allowComplete: true, saveFailures: 1});
  await page.goto("/studio");
  await page.locator("#character-ai-brief").waitFor();
  await startLiveCharacterGeneration(page, "合成自动保存失败重试。");
  await expect(page.getByTestId("generation-task-toast")).toContainText("自动保存失败", {timeout: 15_000});
  await expect.poll(() => state.savePosts).toBe(1);
  await page.getByRole("button", {name: "生成任务", exact: true}).click();
  const item = page.getByTestId("generation-task-item");
  await expect(item).toContainText("已完成，自动保存失败");
  await expect(item).toContainText("临时保存失败");
  await item.getByRole("button", {name: "重试保存"}).click();
  await expect.poll(() => state.savePosts).toBe(2);
  await expect(item).toContainText("已完成，提案已保存", {timeout: 10_000});
  expect(state.recordsByRequestId.size).toBe(1);
  expect(state.savedCharacterWrites).toBe(0);
});

test("reload recovers by status query only, never re-submits, and keeps localStorage compact", async ({page}) => {
  const state = await installStudioApi(page);
  await page.goto("/studio");
  await page.locator("#character-ai-brief").waitFor();
  await startLiveCharacterGeneration(page, "合成刷新恢复任务，包含不应持久化的私有需求正文。");
  await expect.poll(() => state.jobPosts).toBe(1);
  await expect.poll(() => state.jobGets).toBeGreaterThanOrEqual(1);
  const storedBefore = await page.evaluate((key) => localStorage.getItem(key), STORAGE_KEY);
  expect(storedBefore).toContain("character_generation");
  expect(storedBefore).not.toContain("私有需求正文");
  expect(storedBefore).not.toContain("design_pitch");

  await page.reload();
  await page.locator("#character-ai-brief").waitFor();
  await expect(page.getByRole("button", {name: "生成任务", exact: true})).toHaveText("[生成任务 1]");
  await expect.poll(() => state.jobGets).toBeGreaterThanOrEqual(2);
  expect(state.jobPosts).toBe(1);

  state.allowComplete = true;
  await expect(page.getByTestId("generation-task-toast")).toContainText("角色生成完成，提案已自动保存", {timeout: 15_000});
  await expect.poll(() => state.savePosts).toBe(1);
  expect(state.jobPosts).toBe(1);
  const storedAfter = await page.evaluate((key) => localStorage.getItem(key), STORAGE_KEY);
  expect(storedAfter).not.toContain("design_pitch");
  expect(storedAfter).not.toContain("background");
});

test("navigating before job acceptance response is lost still records job_id and tracks in background", async ({page}) => {
  const state = await installStudioApi(page, {postDelayMs: 700, allowComplete: true});
  await page.goto("/studio");
  await page.locator("#character-ai-brief").waitFor();
  await page.locator("#character-ai-brief").fill("提交与切页竞态合成测试。");
  await page.locator("#character-execution-mode").selectOption("live");
  await page.getByRole("button", {name: "生成角色提案"}).click();
  await page.getByRole("link", {name: "我的作品"}).click();
  await expect(page.getByTestId("my-works-page")).toBeVisible();
  await expect(page.getByTestId("generation-task-toast")).toContainText("角色生成完成，提案已自动保存", {timeout: 15_000});
  expect(state.jobPosts).toBe(1);
  expect(state.savePosts).toBe(1);
  const firstRequest = state.lastJobRequest;
  expect(typeof firstRequest?.request_id).toBe("string");
  // The stable client request id was sent before navigation and persisted.
  const stored = await page.evaluate((key) => localStorage.getItem(key), STORAGE_KEY);
  expect(stored).toContain(String(firstRequest?.request_id));
});

test("unknown character submission acceptance marks interrupted honestly and never retries POST", async ({page}) => {
  const state = await installStudioApi(page);
  let postCount = 0;
  await page.route("**/api/characters/generate/jobs", async (route) => {
    if (route.request().method() === "POST") {
      postCount += 1;
      await route.abort("failed");
      return;
    }
    await route.fallback();
  });
  await page.goto("/studio");
  await page.locator("#character-ai-brief").waitFor();
  await page.locator("#character-ai-brief").fill("提交受理状态未知测试。");
  await page.locator("#character-execution-mode").selectOption("live");
  await page.getByRole("button", {name: "生成角色提案"}).click();
  await expect(page.locator(".assistant-error")).toContainText("backend could not be reached", {timeout: 10_000});
  await page.getByRole("button", {name: "生成任务", exact: true}).click();
  const item = page.getByTestId("generation-task-item");
  await expect(item).toContainText("已中断，状态未知", {timeout: 10_000});
  await expect(item).toContainText("提交受理状态未知");
  await page.waitForTimeout(1200);
  expect(postCount).toBe(1);
  expect(state.jobPosts).toBe(0);
});

test("seeded skill run keeps polling across routes, survives transient errors, and never auto-accepts or auto-resumes", async ({page}) => {
  const state = await installStudioApi(page);
  await page.goto("/saved-characters");
  await expect(page.getByTestId("my-works-page")).toBeVisible();
  await seedSkillTask(page, "RUNNING");
  await page.reload();
  await expect(page.getByTestId("my-works-page")).toBeVisible();
  const trigger = page.getByRole("button", {name: "生成任务", exact: true});
  await expect(trigger).toHaveText("[生成任务 1]");
  await trigger.click();
  const center = page.getByTestId("generation-task-center");
  const item = center.getByTestId("generation-task-item");
  await expect(item).toContainText("技能生成 · 合成技能角色");
  await expect(item).toContainText("当前阶段：技能机制展开");
  await expect(item).toContainText("耗时");
  await expect.poll(() => state.skillRunGets.get("run_seed_skill") ?? 0).toBeGreaterThanOrEqual(1);

  state.skillTransientFailures = 1;
  await expect.poll(() => state.skillRunGets.get("run_seed_skill") ?? 0).toBeGreaterThanOrEqual(2);
  const storedDuringError = await page.evaluate((key) => localStorage.getItem(key), STORAGE_KEY);
  expect(storedDuringError).toContain("run_seed_skill");
  expect(state.skillRunPosts).toBe(0);

  state.allowComplete = true;
  await expect(page.getByTestId("generation-task-toast")).toContainText("技能生成任务已完成", {timeout: 15_000});
  await expect(item).toContainText("已完成，待人工审核");
  expect(state.skillRunPosts).toBe(0);
  expect(state.skillCancels).toBe(0);
  expect(state.savedCharacterWrites).toBe(0);
  await expect(center).not.toContainText("%");
});

test("skill generation started on /skills keeps running across routes by run_id without auto-accepting or overwriting drafts", async ({page}) => {
  const characterId = "char_office_006";
  page.setDefaultTimeout(30_000);
  const makeDesignFirstRun = (
    runId: string,
    status: "RUNNING" | "SUCCEEDED" | "CANCELLED",
    payload: {brief: string},
    character: {character_id: string; source_fingerprint: string},
    cancelRequested = false,
  ) => ({
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 6,
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "design_first",
    workflow_mode: "product_workbench_vnext",
    run_id: runId,
    character_id: character.character_id,
    brief: payload.brief,
    source_fingerprint: character.source_fingerprint,
    provider: "deepseek",
    model: "deepseek-flash",
    status,
    current_stage: status === "SUCCEEDED" ? "human_review" : "skill_mechanics",
    stage_status: {
      core_concept: status === "RUNNING" ? "RUNNING" : "SUCCEEDED",
      skill_mechanics: status === "SUCCEEDED" ? "SUCCEEDED" : "NOT_STARTED",
      numeric_constellations: "NOT_STARTED",
      compile: "NOT_STARTED",
      mechanism_validation: "NOT_STARTED",
      human_review: status === "SUCCEEDED" ? "REVIEW_REQUIRED" : "NOT_STARTED",
    },
    core_proposal: null,
    skill_proposal: status === "SUCCEEDED" ? {
      format: "text/markdown",
      body: "# 合成策划方案\n\n合成内容待人工审核。",
      design_status: "PENDING_REVIEW",
      engineering_status: "NOT_ENGINEERED",
      runtime_validation: "NOT_RUN",
      source_stage_a_run_id: runId,
    } : null,
    numeric_proposal: null,
    final_kit: null,
    error: null,
    audits: [],
    cancel_requested: cancelRequested,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 2,
    manual_resume_call_limit: 0,
    created_at: new Date(Date.now() - 3000).toISOString(),
    updated_at: new Date().toISOString(),
  });
  await page.route("**/api/settings/llm", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      schema_version: "web-llm-provider-settings/0.1",
      configuration_source: "environment", configuration_status: "ready",
      provider: "deepseek", model: "deepseek-flash",
      base_url: "https://api.deepseek.com", api_key_configured: true,
      api_key_masked: "••••••••", credential_source: "environment",
      error_code: null, providers: [],
    }),
  }));
  const characterResponse = await page.request.get(`/api/combat-designer/characters/${characterId}`);
  expect(characterResponse.ok()).toBeTruthy();
  const character = await characterResponse.json() as {
    character_id: string;
    source_fingerprint: string;
  };
  let allowComplete = false;
  let postCount = 0;
  let cancelCount = 0;
  let resumeCount = 0;
  let draftWrites = 0;
  let submittedRunId = "";
  page.on("request", (request) => {
    if (request.method() === "GET") return;
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/combat-designer/ai/generation-runs/") && request.method() === "POST"
      && !path.endsWith("/cancel") && !path.endsWith("/resume")) {
      draftWrites += 1;
    }
    if (path.startsWith("/api/combat-designer/drafts") || path.startsWith("/api/combat-designer/authoring-drafts")) {
      draftWrites += 1;
    }
  });
  await page.route(/\/api\/combat-designer\/ai\/generation-runs(?:\/[^/?]+)?(?:\/(?:cancel|resume))?(?:\?.*)?$/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/combat-designer/ai/generation-runs" && request.method() === "POST") {
      postCount += 1;
      const payload = request.postDataJSON() as {client_request_id?: string; brief: string; generation_mode?: string};
      submittedRunId = payload.client_request_id ?? "run_missing_client_id";
      const run = makeDesignFirstRun(submittedRunId, "RUNNING", payload, character);
      return route.fulfill({status: 202, contentType: "application/json", body: JSON.stringify(run)});
    }
    if (path.endsWith("/latest")) {
      return route.fulfill({status: 200, contentType: "application/json", body: "null"});
    }
    if (path.endsWith("/cancel") && request.method() === "POST") {
      cancelCount += 1;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(makeDesignFirstRun(
          submittedRunId,
          "CANCELLED",
          {brief: "完整策划设计"},
          character,
          true,
        )),
      });
    }
    if (path.endsWith("/resume") && request.method() === "POST") {
      resumeCount += 1;
      return route.fulfill({status: 500, contentType: "application/json", body: JSON.stringify({error: {code: "UNEXPECTED_RESUME", message: "不得自动续跑", stage: "test", retryable: false, details: {}, audit: null}})});
    }
    const runId = decodeURIComponent(path.split("/").at(-1) ?? "");
    if (path.endsWith("/authoring-draft")) {
      return route.fulfill({status: 404, contentType: "application/json", body: JSON.stringify({error: {code: "COMBAT_SKILLKIT_DRAFT_NOT_FOUND", message: "合成任务无编辑草稿", retryable: false, details: {}}})});
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(makeDesignFirstRun(
        runId || submittedRunId,
        !allowComplete ? "RUNNING" : "SUCCEEDED",
        {brief: "完整策划设计"},
        character,
      )),
    });
  });

  await page.goto(`/skills?character_id=${characterId}&view=generation`);
  await expect(page.getByRole("heading", {name: "战斗技能设计台"})).toBeVisible();
  await expect(page.getByLabel("选择世界观角色")).toHaveValue(characterId);
  await expect(page.getByTestId("design-first-start")).toBeVisible({timeout: 30_000});
  await page.getByLabel("Design-first 创作要求").fill("完整策划设计");
  await page.getByTestId("plan-only-options").locator("summary").click();
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByTestId("design-first-generate").click();
  await expect.poll(() => postCount).toBe(1);
  await expect(page.getByRole("button", {name: "生成任务", exact: true})).toHaveText("[生成任务 1]");
  await expect.poll(() => submittedRunId).not.toBe("");

  await page.getByRole("link", {name: "我的作品"}).click();
  await expect(page.getByTestId("my-works-page")).toBeVisible();
  await page.getByRole("button", {name: "生成任务", exact: true}).click();
  const item = page.getByTestId("generation-task-item");
  await expect(item).toContainText("技能生成");
  await expect(item).toContainText("当前阶段：技能机制展开");
  allowComplete = true;
  await expect(page.getByTestId("generation-task-toast")).toContainText("技能生成任务已完成", {timeout: 15_000});
  await expect(item).toContainText("已完成，待人工审核");
  expect(postCount).toBe(1);
  expect(cancelCount).toBe(0);
  expect(resumeCount).toBe(0);
  expect(draftWrites).toBe(0);

  await item.getByRole("link", {name: "返回工作区"}).click();
  await expect(page).toHaveURL(new RegExp(`/skills\\?.*run_id=${submittedRunId}`));
  await expect(page.getByTestId("design-first-review")).toContainText("合成策划方案", {timeout: 15_000});
  await page.waitForTimeout(600);
  expect(postCount).toBe(1);
  expect(resumeCount).toBe(0);
});

test("skill task cancellation is explicit, interrupted tasks stay honest, and completed records can be cleaned", async ({page}) => {
  const state = await installStudioApi(page);
  await page.goto("/saved-characters");
  await expect(page.getByTestId("my-works-page")).toBeVisible();
  await seedSkillTask(page, "PENDING", "run_cancel_skill");
  await page.reload();
  await page.getByRole("button", {name: "生成任务", exact: true}).click();
  let item = page.getByTestId("generation-task-item");
  await expect(item).toContainText("技能生成 · 合成技能角色");
  await item.getByRole("button", {name: "取消"}).click();
  await expect.poll(() => state.skillCancels).toBe(1);
  await expect(item).toContainText("已取消，已完成阶段保留", {timeout: 10_000});
  expect(state.skillRunPosts).toBe(0);

  await page.getByRole("button", {name: "清理已完成"}).click();
  await expect(page.getByTestId("generation-task-item")).toHaveCount(0);
  const stored = await page.evaluate((key) => localStorage.getItem(key), STORAGE_KEY);
  expect(stored).not.toContain("run_cancel_skill");

  state.skillInterrupt = true;
  await page.evaluate(({key}) => {
    localStorage.setItem(key, JSON.stringify({
      schema_version: 1,
      tasks: [{
        taskId: "skill:run_interrupted_skill",
        kind: "skill_generation",
        runId: "run_interrupted_skill",
        clientRequestId: null,
        characterId: "char_seed_skill",
        characterLabel: "合成技能角色",
        status: "RUNNING",
        currentStage: "skill_mechanics",
        generationContract: null,
        generationMode: "runtime",
        createdAt: Date.now() - 4000,
        updatedAt: Date.now() - 2000,
        startedAt: Date.now() - 4000,
        finishedAt: null,
        cancelRequested: false,
        resumeAvailable: false,
        pollError: null,
        errorMessage: null,
        source: "submitted",
        notified: false,
      }],
    }));
  }, {key: STORAGE_KEY});
  await page.reload();
  await page.getByRole("button", {name: "生成任务", exact: true}).click();
  item = page.getByTestId("generation-task-item");
  await expect(item).toContainText("已中断，调用状态待核实", {timeout: 10_000});
  expect(state.skillRunPosts).toBe(0);
  const storedInterrupted = await page.evaluate((key) => localStorage.getItem(key), STORAGE_KEY);
  expect(storedInterrupted).toContain("run_interrupted_skill");
  expect(state.skillCancels).toBe(1);
});
