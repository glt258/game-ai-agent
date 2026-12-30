import {expect, test} from "@playwright/test";

const runId = "23a31aabf872471cb4a88ba63433f3dc";
const sourceIdentity = {
  source_run_id: runId,
  source_stage_a_run_id: "5ae0631ffc464872b234e7c48da03d2c",
  stage_a_sha256: "a".repeat(64),
  response_sha256: "b".repeat(64),
  raw_response_sha256: "c".repeat(64),
  artifact_sha256: "d".repeat(64),
};

function diagnosis() {
  return {
    schema_version: "combat_skillkit_mechanism_intent_revision_workspace_v1",
    source_run: {
      run_id: runId,
      status: "FAILED",
      revision: 11,
      provider: "deepseek_official",
      model: "deepseek-flash",
      created_at: "2026-11-23T00:00:00Z",
      updated_at: "2026-11-23T00:00:00Z",
    },
    source_identity: sourceIdentity,
    artifact: {
      artifact_id: "a".repeat(32),
      status: "AVAILABLE",
      artifact_sha256: sourceIdentity.artifact_sha256,
      response_contract: "combat_skillkit_mechanism_intent_v2",
      usage: null,
      finish_reason: "stop",
    },
    formal_validation: "SCHEMA_INVALID",
    mapping_status: "NOT_RUN_SCHEMA_INVALID",
    validation_status: "SCHEMA_INVALID",
    provider_requests: 0,
    diagnostic_only: true,
    issues: [{
      field_path: "effects[3]",
      code: "EFFECT_REFERENCE_NAMESPACE_CONFLICT",
      category: "SCHEMA_ERROR",
      status: "CONFIRMED",
      detail: "Resource and State references cannot share one consume effect.",
      root_cause_id: "effect_namespace:effects[3]",
    }],
    root_cause_groups: [{
      root_cause_id: "effect_namespace:effects[3]",
      issue_codes: ["EFFECT_REFERENCE_NAMESPACE_CONFLICT", "RESOURCE_SPEND_SEMANTICS_UNVERIFIED"],
      field_paths: ["effects[3]"],
      statuses: ["CONFIRMED", "UNVERIFIED"],
    }],
    revision_items: [{
      root_cause_id: "effect_namespace:effects[3]",
      issue_codes: ["EFFECT_REFERENCE_NAMESPACE_CONFLICT", "RESOURCE_SPEND_SEMANTICS_UNVERIFIED"],
      source_paths: ["effects[3]"],
      original_values: {
        "effects[3]": {
          effect_ref: "e_wait_split",
          slot: "e",
          effect: "consume",
          text: "后续纸牌穿过回响，E 消费储备触发分裂",
          recipient: "self",
          when: "crosses_echo",
          state_ref: "echo_window",
          resource_ref: "resource_1",
          feature_refs: ["feature_3", "feature_4"],
          gap_ref: "gap_2",
        },
      },
      cause: "State consume and Resource spend need distinct effects.",
      required_design_information: "Decide whether both counters are consumed.",
      suggested_change_scope: ["/effects/3/resource_ref", "/effects/-"],
      dependency_impact: "Affects both resource and State paths.",
      resolution: "HUMAN_DECISION_REQUIRED",
    }],
    intent: {
      roles: {e: {cost: "CHARGES"}, q: {modes: [{name: "定点结算", condition: "回响存在"}]}},
      effects: [
        {effect_ref: "e_place_echo", slot: "e", effect: "open", text: "折返落点建立回响", state_ref: "echo_window"},
        {effect_ref: "e_gain_echo", slot: "e", effect: "gain", text: "记录回响", resource_ref: "resource_1"},
        {effect_ref: "e_split_hit", slot: "e", effect: "strike", text: "独立弹道命中", gap_ref: "gap_2"},
        {effect_ref: "e_wait_split", slot: "e", effect: "consume", text: "后续纸牌穿过回响，E 消费储备触发分裂", state_ref: "echo_window", resource_ref: "resource_1", feature_refs: ["feature_3", "feature_4"], gap_ref: "gap_2"},
      ],
      states: [{state_ref: "echo_window", name: "回响窗口", lifetime: "timed"}],
      choices: [
        {choice_ref: "choice_1", opportunity_cost_ref: "opportunity_cost_1", window_state_ref: "echo_window", steps: [{effect_ref: "e_gain_echo"}, {effect_ref: "e_wait_split"}]},
        {choice_ref: "choice_2", opportunity_cost_ref: "opportunity_cost_2", window_state_ref: "echo_window", steps: [{effect_ref: "e_gain_echo"}, {effect_ref: "e_wait_split"}]},
      ],
      feature_bindings: [{feature_ref: "feature_1", slots: ["e", "q"], promise: "保留回响时机"}],
    },
    frozen_bindings: {
      resources: [{resource_ref: "resource_1", resource_id: "echo_count", name: "回响储备", spent_by_slots: ["e"], gained_by_slots: ["e"]}],
      features: [{feature_ref: "feature_1", feature_id: "delayed_settlement"}],
      choices: [
        {choice_ref: "choice_1", opportunity_cost_ref: "opportunity_cost_1"},
        {choice_ref: "choice_2", opportunity_cost_ref: "opportunity_cost_2"},
      ],
      team_synergies: [{team_synergy_ref: "team_synergy_1", trigger: "协击", effect: "追踪聚敌", limitation: "受冷却约束"}],
      runtime_gaps: [
        {gap_ref: "gap_1", gap_id: "delayed_foldback"},
        {gap_ref: "gap_2", gap_id: "independent_split_projectile"},
      ],
    },
    q_modes: [{name: "定点结算", condition: "回响存在"}],
    allowed_moments: ["own_impact", "crosses_echo", "projectile_turn", "first_beat", "second_beat"],
    revisions: [],
    handoffs: [],
  };
}

function revision(validationStatus: string, eligible: boolean) {
  return {
    schema_version: "combat_skillkit_mechanism_intent_revision_v1",
    revision_id: "revision-1",
    source_run_id: runId,
    version: 1,
    parent_revision_id: null,
    candidate_sha256: "e".repeat(64),
    validation_status: validationStatus,
    created_at: "2026-11-23T00:01:00Z",
    source_identity: sourceIdentity,
    operations: [{
      op: "replace",
      path: "/effects/3/resource_ref",
      expected: "resource_1",
      value: null,
    }],
    changed_paths: ["/effects/3/resource_ref"],
    intent: diagnosis().intent,
    validation: {
      status: validationStatus,
      formal_validation: "SCHEMA_VALID",
      json_schema_valid: true,
      pydantic_valid: true,
      mapping_status: validationStatus,
      issues: validationStatus === "NEEDS_DECISION" ? diagnosis().issues : [],
      root_cause_groups: validationStatus === "NEEDS_DECISION" ? diagnosis().root_cause_groups : [],
      revision_items: validationStatus === "NEEDS_DECISION" ? diagnosis().revision_items : [],
      mapping: null,
    },
    b2_handoff_eligible: eligible,
    provider_requests: 0,
  };
}

async function mockRevisionApi(
  page: import("@playwright/test").Page,
  readyAfterRevision: boolean,
  requestLog: string[],
) {
  const corsHeaders = {
    "access-control-allow-origin": "http://127.0.0.1:3100",
    "access-control-allow-methods": "GET,POST,OPTIONS",
    "access-control-allow-headers": "content-type",
  };
  await page.route("http://127.0.0.1:8100/**", async (route) => {
    const request = route.request();
    if (request.method() === "OPTIONS") {
      await route.fulfill({status: 204, headers: corsHeaders, body: ""});
      return;
    }
    const url = new URL(request.url());
    requestLog.push(request.method() + " " + url.pathname);
    if (url.pathname.endsWith("/diagnosis") && request.method() === "GET") {
      await route.fulfill({status: 200, headers: corsHeaders, json: diagnosis()});
      return;
    }
    if (url.pathname.endsWith("/revisions") && request.method() === "GET") {
      await route.fulfill({status: 200, headers: corsHeaders, json: {revisions: [], handoffs: []}});
      return;
    }
    if (url.pathname.endsWith("/revisions") && request.method() === "POST") {
      const payload = request.postDataJSON() as {approved_paths: string[]; operations: Array<{path: string; expected: unknown; value?: unknown}>};
      requestLog.push("PATCH " + JSON.stringify(payload));
      const result = revision(
        readyAfterRevision ? "READY_FOR_B2_WITH_GAPS" : "NEEDS_DECISION",
        readyAfterRevision,
      );
      await route.fulfill({status: 201, headers: corsHeaders, json: result});
      return;
    }
    if (url.pathname.endsWith("/handoffs") && request.method() === "POST") {
      requestLog.push("B2_DISPATCH");
      await route.fulfill({
        status: 201,
        headers: corsHeaders,
        json: {
          handoff_id: "handoff-1",
          source_run_id: runId,
          source_revision_id: "revision-1",
          candidate_sha256: "e".repeat(64),
          handoff_status: "PREPARED_FOR_B2_REVIEW",
          created_at: "2026-11-23T00:02:00Z",
          payload: {
            schema_version: "combat_skillkit_b2_handoff_candidate_v1",
            source_identity: sourceIdentity,
            source_revision_version: 1,
            validation_status: "READY_FOR_B2_WITH_GAPS",
            intent: diagnosis().intent,
            dependency_plan: {events: []},
            runtime_gap_provenance: [
              {gap_id: "delayed_foldback"},
              {gap_id: "independent_split_projectile"},
            ],
            b2_dispatch_status: "NOT_STARTED",
            provider_requests: 0,
          },
        },
      });
      return;
    }
    await route.fulfill({status: 404, headers: corsHeaders, json: {error: {message: "Unexpected mock route"}}});
  });
}

test("shows root-cause diagnostics and keeps an unresolved local edit from B2 handoff", async ({page}) => {
  const requests: string[] = [];
  await mockRevisionApi(page, false, requests);
  await page.goto("/skills/v6-b1-revision");
  await page.getByRole("button", {name: "读取原始诊断"}).click();
  await expect(page.getByText("1 条发现，1 个根因组")).toBeVisible();
  await page.locator(".v6-b1-root-cause summary").click();
  await expect(page.getByText("EFFECT_REFERENCE_NAMESPACE_CONFLICT", {exact: true})).toBeVisible();
  const originalEffect = page.locator(".v6-b1-root-cause dd").first();
  await expect(originalEffect).toContainText("后续纸牌穿过回响");
  await expect(originalEffect).toContainText("回响窗口");
  await expect(originalEffect).toContainText("回响储备");
  await expect(originalEffect).toContainText("independent_split_projectile");

  await page.getByLabel("选择诊断建议的字段").selectOption("/effects/3/resource_ref");
  await page.locator(".v6-b1-edit-card select").selectOption("");
  await page.getByRole("button", {name: "加入字段修订"}).click();
  const pathApproval = page.locator(".v6-b1-approval-row input[type=checkbox]");
  await pathApproval.check();
  await page.getByText("我确认本次修订内容和所选字段变化均由我决定。").click();
  await page.getByRole("button", {name: "保存为独立修订并完整复验"}).click();

  await expect(page.locator(".v6-b1-message")).toContainText("仍需策划决定");
  await expect(page.getByRole("button", {name: "准备 B2 交接候选"})).toBeDisabled();
  expect(requests.some((item) => item === "B2_DISPATCH")).toBe(false);
  const submitted = requests.find((item) => item.startsWith("PATCH "));
  expect(submitted).toContain('"/effects/3/resource_ref"');
  expect(submitted).toContain('"expected":"resource_1"');
});

test("requires explicit handoff confirmation and does not dispatch B2", async ({page}) => {
  const requests: string[] = [];
  await mockRevisionApi(page, true, requests);
  await page.goto("/skills/v6-b1-revision");
  await page.getByRole("button", {name: "读取原始诊断"}).click();
  await page.getByLabel("选择诊断建议的字段").selectOption("/effects/3/resource_ref");
  await page.locator(".v6-b1-edit-card select").selectOption("");
  await page.getByRole("button", {name: "加入字段修订"}).click();
  await page.locator(".v6-b1-approval-row input[type=checkbox]").check();
  await page.getByText("我确认本次修订内容和所选字段变化均由我决定。").click();
  await page.getByRole("button", {name: "保存为独立修订并完整复验"}).click();
  await expect(page.locator(".v6-b1-message")).toContainText("可交接，保留 Runtime GAP");
  const handoffButton = page.getByRole("button", {name: "准备 B2 交接候选"});
  await expect(handoffButton).toBeDisabled();
  await page.getByText("我确认以该版本准备独立 B2 交接候选；此操作不会调用模型。").click();
  await expect(handoffButton).toBeEnabled();
  await handoffButton.click();
  await expect(page.getByText("交接候选已准备")).toBeVisible();
  await expect(page.getByText("PREPARED_FOR_B2_REVIEW · 修订 1 · B2 NOT_STARTED")).toBeVisible();
  expect(requests.filter((item) => item === "B2_DISPATCH")).toHaveLength(1);
});
