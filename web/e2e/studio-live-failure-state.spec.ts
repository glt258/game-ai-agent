import {expect, test} from "@playwright/test";

test("failed Live run clears the previous offline draft and its check results", async ({page}) => {
  // Every API request is intercepted: this regression cannot reach a paid provider.
  const draft = {
    draft_id: "synthetic_previous_draft", status: "draft", name: "旧离线草案",
    canonical_character_id: null, legal_age_status: "unknown", gender: "female",
    faction_id: null, occupation: "记录员", social_role: "公开活动参与者",
    combat_role_profile: {primary_role: "support", secondary_roles: []},
    design_pitch: "合成测试方案", personality: ["谨慎"], background: "合成背景",
    story_hook: "合成钩子", relationships: [], ability_concept: "合成能力",
    knowledge_scope: "公开信息", canon_basis: [], new_design_elements: [],
    open_questions: [], constraint_notes: [], story_link: null, proposed_new_content: [],
  };
  const previous = {
    schema_version: "web-character-generation/0.1", status: "completed",
    request: {brief: "合成测试需求", hard_constraints: [], soft_preferences: [], forbidden_elements: [], desired_connections: [], request_id: null},
    draft, plan: null, canon_basis: [], validators: [], model_invocations: [],
    combat: {combat_role_profile: draft.combat_role_profile, skill_shadow_available: false, skill_shadow_status: "not_available", skill_summary: "合成描述", skill_evaluation: null},
    repair: {repair_performed: false, repair_attempts: 0, status: "NO_REPAIR_NEEDED", repair_succeeded: true, changed_fields: [], initial_status: "passed", final_status: "passed", failure_code: null},
    pipeline: [
      {id: "evaluation", label: "Evaluation", status: "failed", detail: null},
      {id: "canon", label: "Canon", status: "passed", detail: null},
    ],
    audit: {request_id: "synthetic", tool_rounds: 0, tool_calls: [], source_ids: [], reference_ids: [], normalized_fields: [], contract_recovery: {status: "ok", attempted: false, missing_required: [], unknown_fields: [], invalid_fields: [], recovered_fields: [], discarded_unknown_fields: []}},
    raw_data: {draft: {}, plan: null, generation_audit: {}, authoring_audit: {}},
  };
  let submissions = 0;
  let polls = 0;
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: object;
    let status = 200;
    if (path === "/api/characters/generate") {
      body = previous;
    } else if (path === "/api/characters/generate/jobs") {
      submissions += 1;
      status = 202;
      body = {schema_version: "web-live-job/0.2", job_id: "synthetic-naming-failure", kind: "character_generation", status: "PENDING", provider: "deepseek", model: "deepseek-flash", poll_after_ms: 1};
    } else if (path.endsWith("/jobs/synthetic-naming-failure")) {
      polls += 1;
      body = {schema_version: "web-live-job/0.2", job_id: "synthetic-naming-failure", kind: "character_generation", status: "FAILED", provider: "deepseek", model: "deepseek-flash", elapsed_ms: 10, result: null, error: {
        code: "MODEL_RESPONSE_INVALID", status_code: 502, stage: "planner.naming", retryable: false,
        message: "Planner naming proposal did not pass validation.",
        details: {failure_phase: "planner.naming", reason_code: "naming_object_fields_invalid", field_path: "character_naming", missing_fields: ["selected_candidate_id"], extra_fields: ["notes", "selected_name"], validation_rule_id: "NAMING.OBJECT_FIELDS", exception_type: "character_intelligence.naming_design.NamingDesignError", response_contract: "character_planner_proposal"}, audit: null,
      }};
    } else if (path === "/api/system/readiness") {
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
      body = {status: "ok", service: "synthetic", api_version: "v0.1", character_generation_available: true};
    } else {
      body = {};
    }
    await route.fulfill({status, contentType: "application/json", body: JSON.stringify(body)});
  });

  await page.goto("/studio");
  await page.locator("#character-brief").fill("合成测试需求");
  await page.getByRole("button", {name: "生成角色", exact: true}).click();
  await expect(page.locator("#workspace-title")).toHaveText("旧离线草案");
  await expect(page.locator(".column-right")).toContainText("草案已生成");
  await expect(page.locator(".column-right .planner-check-card").filter({hasText: "设计检查"})).toContainText("未通过");
  await expect(page.locator(".column-right .planner-check-card").filter({hasText: "世界观检查"})).toContainText("通过");
  await page.getByLabel("生成方式").selectOption("live");
  await page.getByRole("button", {name: "生成角色", exact: true}).click();
  await expect(page.locator(".column-right .notice[role=alert]")).toContainText("MODEL_RESPONSE_INVALID");
  await expect(page.locator("#workspace-title")).toHaveCount(0);
  await expect(page.locator(".column-right")).not.toContainText("已完成");
  await expect(page.locator(".column-right")).not.toContainText("无需修正");
  await expect(page.locator(".planner-check-card")).toHaveCount(0);
  const diagnostics = page.getByTestId("character-failure-diagnostics");
  await diagnostics.locator("summary").click();
  await expect(diagnostics).toContainText("naming_object_fields_invalid");
  await expect(diagnostics).toContainText("NAMING.OBJECT_FIELDS");
  await expect(diagnostics).toContainText("character_intelligence.naming_design.NamingDesignError");
  await expect(diagnostics).toContainText("character_naming");
  await expect(diagnostics).toContainText("缺失字段");
  await expect(diagnostics).toContainText("selected_candidate_id");
  await expect(diagnostics).toContainText("额外字段");
  await expect(diagnostics).toContainText("notes, selected_name");
  expect(submissions).toBe(1);
  expect(polls).toBe(1);
});

test("Studio explains a database readiness gap and refreshes status after a real retry click", async ({page}) => {
  let readinessChecks = 0;
  let allowReady = false;
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/system/readiness") {
      readinessChecks += 1;
      const ready = allowReady;
      const body = {
        status: ready ? "ready" : "not_ready",
        ready,
        service_instance_id: "synthetic-instance",
        project_fingerprint: "a".repeat(64),
        database_fingerprint: "b".repeat(64),
        database_configured_path: "C:\\studio\\studio.db",
        database_opened_path: ready ? "C:\\studio\\studio.db" : null,
        database_file_identity: ready ? "f4589764:00300000001c7853" : null,
        database_schema_version: ready ? 11 : null,
        database_readable: ready,
        database_source_mode: "explicit",
        diagnostic_id: ready ? null : "readiness-diagnostic-1",
      };
      return route.fulfill({status: ready ? 200 : 503, json: body});
    }
    if (path === "/api/system/health") {
      return route.fulfill({json: {
        status: "ok", service: "synthetic", api_version: "v0.1",
        character_generation_available: true,
      }});
    }
    return route.fulfill({json: {}});
  });

  await page.goto("/studio");
  const connectionStatus = page.locator(".workbench-topbar .health");
  await expect(connectionStatus).toContainText("数据库不可读");
  await expect(page.locator(".workbench-topbar")).toContainText("readiness-diagnostic-1");
  await expect(page.getByRole("button", {name: "重试服务"})).toBeVisible();
  await expect(page.locator(".workbench-topbar")).not.toContainText("Provider");

  const checksBeforeRetry = readinessChecks;
  allowReady = true;
  await page.getByRole("button", {name: "重试服务"}).click();
  await expect(connectionStatus).toContainText("后端与数据库已就绪");
  expect(readinessChecks).toBeGreaterThan(checksBeforeRetry);
});
