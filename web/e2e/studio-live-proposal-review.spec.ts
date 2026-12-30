import {expect, test} from "@playwright/test";

test("Live Generator proposal stays editable until explicit formal validation", async ({page}) => {
  const request = {
    brief: "设计一名合成测试角色。",
    hard_constraints: [],
    soft_preferences: [],
    forbidden_elements: [],
    desired_connections: [],
    request_id: "synthetic-proposal-review",
    combat_role_profile: {primary_role: "support", secondary_roles: []},
  };
  const proposal = {
    draft_id: "draft_synthetic_proposal",
    proposal_version: "character_draft_proposal_v1",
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
    new_design_fields: ["occupation", "social_role", "design_pitch", "background", "story_hook", "ability_concept", "knowledge_scope"],
  };
  const generation = {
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
    model_invocations: [{
      provider: "deepseek", model: "deepseek-flash", turn_number: 1, outcome: "success",
      latency_ms: 10, retry_count: 0, finish_reason: "stop", tool_call_count: 0,
      usage: {input_tokens: 100, output_tokens: 40, total_tokens: 140},
      purpose: "generation", response_contract: "character_draft_proposal_v1",
      provider_status_code: 200, provider_retryable: false, provider_request_id: "synthetic",
      upstream_status: null, upstream_error_type: null, upstream_error_code: null,
      upstream_error_param: null, logical_invocation_index: 1, started_offset_ms: 0,
      completed_offset_ms: 10, remaining_budget_at_start_ms: 1000,
      attempts_started: 1, attempts_completed: 1, attempts: [],
    }],
    usage_summary: {
      invocation_count: 1, reported_usage_count: 1, known_input_tokens: 100,
      known_output_tokens: 40, known_total_tokens: 140, complete: true,
    },
    pipeline: [
      {id: "generation", label: "V2 Proposal Generator", status: "passed", detail: "提案已生成。"},
      {id: "canon", label: "Canon Check", status: "skipped", detail: "提案阶段未运行 CanonChecker。"},
      {id: "evaluation", label: "Evaluation", status: "skipped", detail: "正式草案尚未提交审核。"},
    ],
    audit: {canon_checker_run: false, evaluation_run: false},
  };
  const draft = {
    draft_id: "draft_synthetic_proposal", status: "draft", name: "栖灯",
    canonical_character_id: null, legal_age_status: "unknown", gender: "female", faction_id: null,
    occupation: "路线记录员", social_role: "协助居民核对通行路线",
    combat_role_profile: {primary_role: "support", secondary_roles: []},
    design_pitch: "在队伍行动前标记安全的交接窗口。", personality: ["谨慎"],
    background: "只描述合成测试需要。", story_hook: "遇到一条记录缺页的路线。",
    relationships: [], ability_concept: "以信号提示队友短暂交接。", knowledge_scope: "只掌握亲自核对过的路线。",
    canon_basis: [], new_design_elements: ["new_design:occupation:", "new_design:social_role:"],
    open_questions: [], constraint_notes: [], story_link: null, proposed_new_content: [],
  };
  let submittedGenerationJobs = 0;
  let submittedProposalSaves = 0;
  let submittedReviews = 0;
  const proposalSavePayloads: Record<string, unknown>[] = [];
  let savedProposalRecord: Record<string, unknown> | null = null;

  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    let status = 200;
    let body: object = {};
    if (path === "/api/system/readiness") {
      body = {
        status: "ready", ready: true, service_instance_id: "synthetic-instance",
        project_fingerprint: "a".repeat(64), database_fingerprint: "b".repeat(64),
        database_configured_path: "C:\\studio\\studio.db",
        database_opened_path: "C:\\studio\\studio.db",
        database_file_identity: "f4589764:00300000001c7853",
        database_schema_version: 11, database_readable: true,
        database_source_mode: "explicit", diagnostic_id: null,
      };
    } else if (path === "/api/system/health") {
      body = {status: "ok", service: "synthetic", api_version: "test", character_generation_available: true};
    } else if (path === "/api/settings/llm") {
      body = {
        schema_version: "web-llm-provider-settings/0.1", configuration_source: "environment",
        configuration_status: "ready", provider: "deepseek", model: "deepseek-flash",
        base_url: "https://api.deepseek.com", api_key_configured: true, api_key_masked: "••••••••",
        credential_source: "environment", error_code: null,
        providers: [{
          id: "deepseek", label: "DeepSeek", requires_base_url: false,
          known_transport_models: [], supports_chat_completions: true,
        }],
      };
    } else if (path === "/api/characters/generate/jobs" && route.request().method() === "POST") {
      submittedGenerationJobs += 1;
      status = 202;
      body = {
        schema_version: "web-live-job/0.2", job_id: "synthetic-proposal-job",
        kind: "character_generation", status: "PENDING", provider: "deepseek",
        model: "deepseek-flash", poll_after_ms: 1,
      };
    } else if (path.endsWith("/api/characters/generate/jobs/synthetic-proposal-job")) {
      body = {
        schema_version: "web-live-job/0.2", job_id: "synthetic-proposal-job",
        kind: "character_generation", status: "SUCCEEDED", provider: "deepseek",
        model: "deepseek-flash", elapsed_ms: 10, result: generation, error: null,
      };
    } else if (path === "/api/characters/proposals" && route.request().method() === "GET") {
      const record = savedProposalRecord;
      body = {
        schema_version: "web-character-draft-proposal-list/0.1",
        total: record ? 1 : 0,
        proposals: record ? [{
          proposal_id: record.proposal_id,
          name: "栖灯",
          review_state: record.review_state,
          canon_status: record.canon_status,
          revision: record.revision,
          created_at: record.created_at,
          updated_at: record.updated_at,
        }] : [],
      };
    } else if (path === "/api/characters/proposals" && route.request().method() === "POST") {
      submittedProposalSaves += 1;
      const payload = route.request().postDataJSON() as Record<string, unknown>;
      proposalSavePayloads.push(payload);
      savedProposalRecord = {
        schema_version: "web-character-draft-proposal-record/0.1",
        proposal_id: "saved-synthetic-proposal",
        review_state: "REVIEW_REQUIRED",
        canon_status: "NOT_RUN",
        revision: 1,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        generation: payload.generation,
        proposal: payload.proposal,
        validation: null,
      };
      body = savedProposalRecord;
    } else if (path === "/api/characters/proposals/saved-synthetic-proposal/validate" && route.request().method() === "POST") {
      submittedReviews += 1;
      expect(savedProposalRecord).not.toBeNull();
      const record = savedProposalRecord!;
      const savedGeneration = record.generation as typeof generation;
      const savedProposal = record.proposal as Record<string, unknown>;
      savedProposalRecord = {
        ...record,
        review_state: "VALIDATED",
        canon_status: "PASSED",
        revision: 2,
        proposal: {...savedProposal, review_status: "VALIDATED", canon_status: "PASSED"},
        validation: {
          schema_version: "web-character-draft-proposal-validation/0.1",
          status: "VALIDATED",
          missing_fields: [],
          draft,
          validation: {
            schema_version: "web-character-validation/0.1", status: "passed",
            request_id: request.request_id, draft_id: draft.draft_id, validators: [],
            canon: {status: "passed", checked_source_ids: [], summary: {errors: 0, warnings: 0, infos: 0}, findings: []},
            combat: {primary_role: "support", secondary_roles: []}, pipeline: [],
            summary: {status: "passed", blocking: false, validator_count: 0, failed_count: 0, warning_count: 0},
          },
        },
        generation: savedGeneration,
      };
      body = savedProposalRecord;
    }
    await route.fulfill({status, contentType: "application/json", body: JSON.stringify(body)});
  });

  await page.goto("/studio");
  await page.getByLabel("生成方式").selectOption("live");
  await page.locator("#character-brief").fill("设计一名合成测试角色。");
  await page.getByRole("button", {name: "生成角色", exact: true}).click();

  const workspace = page.locator("section[aria-labelledby='proposal-title']");
  await expect(workspace.getByRole("heading", {name: "栖灯"})).toBeVisible();
  await expect(workspace).toContainText("世界观检查：尚未运行");
  await expect(workspace).toContainText("待人工审核");
  await expect(page.locator("[data-testid=character-planner-view]")).toHaveCount(0);
  await expect(page.locator(".column-right")).toContainText("世界观检查");
  const inspectorChecks = page.locator(".column-right .planner-check-grid .planner-check-card");
  await expect(inspectorChecks.filter({hasText: "设计检查"})).toContainText("未运行");
  await expect(inspectorChecks.filter({hasText: "世界观检查"})).toContainText("未运行");

  await page.getByLabel("社会身份").fill("协助居民核对通行路线");
  await page.getByLabel("能力构想").fill("以信号提示队友短暂交接。");
  await page.getByLabel("知识范围").fill("只掌握亲自核对过的路线。");
  await expect(workspace).not.toContainText("待补充字段");
  await workspace.getByRole("button", {name: "提交正式校验"}).click();

  await expect(workspace).toContainText("正式验证通过");
  await expect(workspace.locator("[data-testid=character-planner-view]")).toBeVisible();
  await expect(workspace).toContainText("CanonChecker：passed");
  await expect(workspace).toContainText("Evaluation：passed");
  await expect(page.locator(".column-right")).toContainText("正式校验通过");
  await expect(inspectorChecks.filter({hasText: "设计检查"})).toContainText("通过");
  await expect(inspectorChecks.filter({hasText: "世界观检查"})).toContainText("通过");
  await expect(inspectorChecks.filter({hasText: "自动修正"})).toContainText("未运行");
  expect(submittedGenerationJobs).toBe(1);
  expect(submittedProposalSaves).toBe(1);
  expect(submittedReviews).toBe(1);
  const sentProposal = proposalSavePayloads[0]?.proposal as Record<string, unknown> | undefined;
  expect(sentProposal?.social_role).toBe("协助居民核对通行路线");
  expect(sentProposal?.ability_concept).toBe("以信号提示队友短暂交接。");
  expect(sentProposal?.knowledge_scope).toBe("只掌握亲自核对过的路线。");
});
