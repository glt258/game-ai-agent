import assert from "node:assert/strict";
import test from "node:test";

import type {CombatSkillKitGenerationRunV2} from "../lib/api/types";
import {buildRepairCenterModel, describeDiagnosticPath, groupCurrentDraftIssues, issueSection, mechanismNotesForRun, normalizeGenerationFailureSummaryForDisplay, presentCombatDiagnosticMessage, skillSlotFromDiagnosticPath} from "../features/combat-designer/diagnostics";

function makeRun(overrides: Partial<CombatSkillKitGenerationRunV2> = {}): CombatSkillKitGenerationRunV2 {
  return {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 3,
    run_id: "diagnostic-unit-run",
    character_id: "char_office_006",
    source_fingerprint: "diagnostic-source",
    provider: "fake",
    model: "fake-provider",
    status: "FAILED",
    current_stage: "skill_mechanics",
    stage_status: {skill_mechanics: "FAILED"},
    core_proposal: null,
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failure",
      details: {response_contract: "combat_skillkit_skill_ir_v2", automatic_repair_status: "NOT_ATTEMPTED"},
    },
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 6,
    manual_resume_call_limit: 1,
    created_at: "2026-10-27T00:00:00Z",
    updated_at: "2026-10-27T00:00:00Z",
    ...overrides,
  };
}

test("failure summaries decode numeric HTML entities in every displayed text field", () => {
  const encoded = {
    title: "&#x81EA;动修复失败",
    diagnostic: {run_id_label: "&#x52;un ID", last_success: "&#x6838;心玩法"},
    invalid_scalar: "&#xD800;",
  };

  const displayed = normalizeGenerationFailureSummaryForDisplay(encoded);

  assert.deepEqual(displayed, {
    title: "自动修复失败",
    diagnostic: {run_id_label: "Run ID", last_success: "核心玩法"},
    invalid_scalar: "&#xD800;",
  });
  assert.equal(encoded.title, "&#x81EA;动修复失败");
});

test("missing action timing is presented as a schema defect, while real Runtime gaps stay intact", () => {
  const schemaMessage = presentCombatDiagnosticMessage(
    "an unmapped skill action requires an explicit Runtime gap",
    "STAGE_RESPONSE_SCHEMA_INVALID",
  );
  assert.match(schemaMessage, /动作缺少可映射的触发时机/);
  assert.match(schemaMessage, /Schema 错误本身不能证明 Runtime 不支持/);
  assert.doesNotMatch(schemaMessage, /an unmapped skill action/);

  const runtimeGap = "当前 Runtime 不支持跨行动延迟协同。";
  assert.equal(presentCombatDiagnosticMessage(runtimeGap, "RUNTIME_GAP"), runtimeGap);
});

test("field paths retain zero-based data while presenting a Chinese skill/action target", () => {
  const run = makeRun({
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed",
      details: {
        response_contract: "combat_skillkit_skill_ir_v2",
        field_errors: [{
          field_path: "skills.basic_attack.actions[2].resource_gain.kind_ref",
          error_type: "missing",
          rule_code: "FIELD_REQUIRED",
          automatic_repair: "NOT_ATTEMPTED",
        }],
      },
    },
  });

  const issue = buildRepairCenterModel(run).issues[0];
  assert.equal(issue.target.kind, "action");
  assert.equal(issue.target.slot, "basic_attack");
  assert.equal(issue.target.index, 2);
  assert.equal(issue.target.source, "stage_b");
  assert.equal(issue.technicalDetails.field_path, "skills.basic_attack.actions[2].resource_gain.kind_ref");
  assert.equal(issue.title, "缺少资源引用");
  assert.match(issue.draftImpact, /失败提案未覆盖原有草稿/);
});

test("mechanism diagnostics explain timing and contradictory costs without opening a legacy editor", () => {
  const path = "skills.e.modes[1].actions[0].timing_intent";
  const run = makeRun({
    error: {
      ...makeRun().error!,
      details: {
        response_contract: "combat_skillkit_mechanic_intent_ir_v1",
        field_errors: [
          {field_path: path, rule_code: "ACTION_TIMING_OR_RUNTIME_GAP_REQUIRED"},
          {field_path: "skills.r.activation_cost_mode", rule_code: "FREE_ACTIVATION_CONFLICT"},
        ],
        automatic_repair_status: "NOT_ATTEMPTED",
        automatic_repair_reason: "REPAIR_SCOPE_UNVERIFIABLE",
      },
    },
  });
  const [timing, cost] = buildRepairCenterModel(run).issues;
  assert.match(describeDiagnosticPath(path, run), /E 技能.*第 2 个模式.*第 1 个动作.*触发时机/);
  assert.match(timing.explanation, /触发时机/);
  assert.match(cost.explanation, /无消耗.*冷却.*充能.*资源/);
  for (const issue of [timing, cost]) {
    assert.equal(issue.repairEligibility, "NONE");
    assert.equal(issue.scope, "FAILED_PROPOSAL");
    assert.doesNotMatch(issue.title, /修复入口|系统处理/);
    assert.match(issue.autoRepairReason, /纠错范围/);
  }
});

test("duplicate keys without saved field details still show the safe reason and recovery advice", () => {
  const run = makeRun({
    error: {...makeRun().error!, reason_code: "JSON_DUPLICATE_KEY", details: {}},
  });
  const [legacy] = buildRepairCenterModel(run).issues;
  assert.match(legacy.explanation, /重复字段/);
  assert.doesNotMatch(legacy.explanation, /冲突|已合并/);
  const reason = "同一动作声明了两个不同的动作类型，无法安全合并。";
  const repair = "系统无法确认纠错范围，本次没有调用模型。";
  const next = "可从技能机制展开继续。";
  type FailureSummary = NonNullable<typeof run.failure_summary>;
  const summary: Pick<FailureSummary, "reason" | "repair" | "next_action" | "affected_fields"> = {
    reason, repair: {text: repair, status: "NOT_ATTEMPTED", attempts: 0, remaining_issues: []},
    next_action: {text: next, kind: "EXPLICIT_RESUME", provider_call_may_occur: true}, affected_fields: [],
  };
  run.failure_summary = summary as FailureSummary;
  const [clarified] = buildRepairCenterModel(run).issues;
  assert.equal(clarified.explanation, reason);
  assert.equal(clarified.autoRepairReason, repair);
  assert.ok(clarified.suggestedActions.includes(next));
  assert.match(clarified.draftImpact, /没有因此被覆盖/);
  run.failure_summary.affected_fields.push({
    field_path: "skills.e.actions[0].kind", source: "INITIAL_RESPONSE", label: "E 技能动作类型",
    rule_code: "JSON_DUPLICATE_KEY", reason, error_type: "value_error", actual_type: null, expected_type: null,
  });
  const [field] = buildRepairCenterModel(run).issues;
  assert.match(field.title, /值冲突/);
  assert.equal(field.explanation, reason);
  assert.equal(field.target.slot, "e");
  assert.equal(field.repairEligibility, "NONE");
});

test("the issue center uses the latest checked proposal, never the obsolete raw state errors", () => {
  const initial = {
    source: "INITIAL_RESPONSE", label: "被动", field_path: "skills.passive",
    rule_code: "SKILL_ACTION_REQUIRED", reason: "被动缺少动作。", error_type: "value_error",
    actual_type: null, expected_type: null,
  };
  const correction = {
    ...initial, source: "AUTO_REPAIR", label: "动态资源结算", field_path: "$",
    rule_code: "SCALING_VERSION_MISMATCH", reason: "缺少资源结算参数。",
  };
  const run = makeRun({
    pipeline_version: 6, generation_contract: "combat_designer_v6_unified",
    error: {...makeRun().error!, details: {
      response_contract: "combat_skillkit_mechanic_intent_ir_v1",
      field_errors: [{field_path: "skills.q.actions[0].state", rule_code: "STATE_REFERENCE_INVALID"}],
    }},
  });
  run.failure_summary = {
    affected_fields: [initial], repair: {remaining_issues: [correction], status: "FAILED", text: "已检查纠错稿。"},
    next_action: {kind: "EXPLICIT_RESUME", text: "保留原稿。"},
  } as unknown as NonNullable<typeof run.failure_summary>;
  const {issues, hasSystemFailure} = buildRepairCenterModel(run);
  assert.equal(hasSystemFailure, false);
  assert.equal(issues.length, 1);
  assert.equal(issues[0].explanation, correction.reason);
  assert.equal(issues[0].technicalDetails.field_path, "$");
  assert.equal(issues[0].repairEligibility, "NONE");
  assert.match(issues[0].title, /纠错稿.*动态资源结算/);

  run.current_stage = "initial_numeric_design";
  run.error = {...run.error!, stage: "initial_numeric_design", code: "COMBAT_SKILLKIT_OFFLINE_REPLAY_SUCCEEDED"};
  assert.deepEqual(buildRepairCenterModel(run).issues, []);
  assert.equal(run.failure_summary.affected_fields.length, 1);
  assert.equal(run.failure_summary.repair.remaining_issues.length, 1);
});

test("growth anchor failures name the curve and level and open the Stage C editor", () => {
  const run = makeRun({
    pipeline_version: 4,
    current_stage: "numeric_constellations",
    stage_status: {numeric_constellations: "FAILED"},
    error: {
      code: "COMBAT_SKILLKIT_NUMERIC_IR_INVALID",
      stage: "numeric_constellations",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "成长锚点无效",
      details: {
        field_errors: [{
          field_path: "growth_curve_overrides[0].anchors",
          error_type: "value_error",
          rule_code: "GROWTH_ANCHOR_LEVELS_INVALID",
          message: "自定义曲线必须分别提供等级 6、12、15 的锚点。",
        }],
      },
    },
  });

  const issue = buildRepairCenterModel(run).issues[0];
  assert.equal(issue.title, "成长锚点等级不完整");
  assert.equal(issue.target.kind, "number");
  assert.equal(issue.target.source, "stage_c");
  assert.equal(issue.repairEligibility, "MANUAL_STAGE_C");
  assert.match(issue.suggestedActions.join(" "), /补齐等级 6、12、15 锚点/);
  assert.equal(
    describeDiagnosticPath("growth_curve_overrides[0].anchors[2].factor", run),
    "自定义成长曲线 1 · 等级 15 锚点系数",
  );
});

test("eleven schema errors are grouped as a suspected mismatch without losing field records", () => {
  const paths = [
    "character_id", "display_name", "schema_version", "skills",
    "skills.basic_attack.actions[0]", "skills.basic_attack.actions[1]",
    "skills.passive.actions[0]", "skills.e.actions[0]", "skills.q.actions[0]",
    "states[0]", "constellations[0]",
  ];
  const run = makeRun({
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed",
      details: {
        response_contract: "combat_skillkit_skill_ir_v2",
        field_errors: paths.map((field_path) => ({field_path, error_type: "missing", rule_code: "FIELD_REQUIRED"})),
      },
    },
  });

  const model = buildRepairCenterModel(run);
  assert.equal(model.issues.length, 11);
  assert.equal(model.groups.length, 1);
  assert.equal(model.groups[0].title, "疑似生成数据结构不匹配");
  assert.match(model.groups[0].summary, /11 条字段异常/);
  assert.match(model.groups[0].possibleCause, /可能/);
  assert.doesNotMatch(model.groups[0].possibleCause, /已确认/);
});

test("fifteen missing draft fields do not imply a mismatched generation response", () => {
  const fields = [
    "core_concept", "skills.basic_attack", "skills.passive", "skills.e", "skills.q", "skills.r", "skills.support",
    "numeric.values", "numeric.growth", ...Array.from({length: 6}, (_, index) => `numeric.constellations[${index}]`),
  ];
  const validation = {
    contract: "combat_authoring_draft_v1" as const, status: "INCOMPLETE" as const, revision: 5,
    issues: fields.map(field_path => ({field_path, rule_code: "FIELD_REQUIRED", message: "内容尚未填写。"})),
  };
  const model = buildRepairCenterModel(makeRun(), [], validation);
  const current = model.issues.filter(issue => issue.scope === "CURRENT_DRAFT");
  assert.equal(current.length, 15);
  assert.equal(model.groups.length, 0);
  assert.ok(current.every(issue => issue.target.source === "authoring" && issueSection(issue) === "open"));
  assert.ok(model.history.some(issue => issue.scope === "REPAIR_HISTORY"));
  assert.match(current.find(issue => issue.target.slot === "q")!.title, /Q.*未填写/);
  assert.match(current.find(issue => issue.target.index === 5)!.title, /C6/);
});

test("different draft rules keep separate selections and never inflate real generation groups", () => {
  const run = makeRun();
  const paths = ["schema_version", "character_id", "display_name", "source_fingerprint", "unrecognized"];
  run.error!.details.field_errors = paths.map(field_path => ({field_path, rule_code: "FIELD_NOT_ALLOWED"}));
  const validation = {
    contract: "combat_authoring_draft_v1" as const, status: "INCOMPLETE" as const, revision: 6,
    issues: ["FIELD_REQUIRED", "TYPED_MECHANIC_SOURCE_MISSING"].map(rule_code =>
      ({field_path: "skills.r", rule_code, message: "检查 R 技能。"})),
  };
  const model = buildRepairCenterModel(run, [], validation);
  const current = model.issues.filter(issue => issue.scope === "CURRENT_DRAFT");
  assert.equal(new Set(current.map(issue => issue.id)).size, 2);
  const group = model.groups.find(item => item.id === "suspected-contract-mismatch");
  assert.ok(group);
  assert.equal(group.issueIds.length, paths.length);
  assert.ok(current.every(issue => !group.issueIds.includes(issue.id)));
});

test("unknown field failures stay generic and do not invent a business cause", () => {
  const run = makeRun({
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed",
      details: {field_errors: [{field_path: "mystery_blob[0].secret_part", error_type: "custom_error", rule_code: "UNKNOWN_RULE"}]},
    },
  });

  const issue = buildRepairCenterModel(run).issues[0];
  assert.equal(issue.title, "技能数据出现了暂时无法归类的结构问题");
  assert.match(issue.possibleCause, /原因尚未确认/);
  assert.equal(issue.repairEligibility, "SYSTEM_ONLY");
});

test("internal routing failures remain task-level and never offer field forms", () => {
  const run = makeRun({
    error: {
      code: "COMBAT_SKILLKIT_GENERATION_INTERNAL_ERROR",
      stage: "skill_mechanics",
      reason_code: "STAGED_GENERATION_INTERNAL_ERROR",
      message: "internal failure",
      details: {},
    },
  });

  const model = buildRepairCenterModel(run);
  assert.equal(model.hasSystemFailure, true);
  assert.equal(model.issues[0].target.kind, "task");
  assert.equal(model.issues[0].repairEligibility, "SYSTEM_ONLY");
  assert.equal(model.issues[0].title, "系统处理或校验路由发生故障");
});

test("V4 authoring-contract errors route to the editable authoring draft, not the V2 repair workspace", () => {
  const run = makeRun({
    pipeline_version: 4,
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed",
      details: {
        response_contract: "combat_skillkit_authoring_ir_v1",
        field_errors: [{field_path: "skills.support.actions[2]", error_type: "missing", rule_code: "FIELD_REQUIRED"}],
      },
    },
  });

  const issue = buildRepairCenterModel(run).issues[0];
  assert.equal(issue.target.source, "authoring");
  assert.equal(issue.repairEligibility, "MANUAL_AUTHORING");
  assert.equal(issue.scope, "FAILED_PROPOSAL");
});

test("unknown Stage B contracts stay task-level instead of offering an unsupported repair form", () => {
  const run = makeRun({
    pipeline_version: 4,
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed",
      details: {
        response_contract: "unknown_stage_b_ir",
        field_errors: [{field_path: "skills.support.name", error_type: "missing", rule_code: "FIELD_REQUIRED"}],
      },
    },
  });

  const issue = buildRepairCenterModel(run).issues[0];
  assert.equal(issue.target.source, "task");
  assert.equal(issue.repairEligibility, "SYSTEM_ONLY");
  assert.equal(issue.scope, "SYSTEM");
  assert.equal(issue.title, "当前响应契约没有可用的修复入口");
});

test("pathless compiler notes stay readable without inflating the open issue count", () => {
  const notes = Array.from({length: 9}, (_, i) => ({
    gap_id: `authoring_intent_${i + 1}`, missing_primitive: "UNMAPPED_AUTHORING_INTENT",
    intent: i === 0 ? "闪避后的动画尚未模拟。" : `设计说明 ${i}`, field_path: null,
    affects_numeric_simulation: true, requires_human_input: true,
  }));
  const run = makeRun({
    status: "RUNNING", error: null, current_stage: "initial_numeric_design",
    skill_proposal: {
      mechanism_notes: ["  闪避后的动画尚未模拟。  "],
      mechanic_program: {capability_gaps: notes},
    },
  });
  assert.deepEqual(mechanismNotesForRun(run), notes.map((note) => note.intent));
  assert.deepEqual(mechanismNotesForRun(null), []);
  assert.deepEqual(buildRepairCenterModel(run).issues, []);
  const failed = makeRun({
    skill_proposal: run.skill_proposal,
    error: {...makeRun().error!, details: {
      capability_gaps: [notes[0]],
      field_errors: [{field_path: "skills.e", rule_code: "FIELD_REQUIRED"}],
    }},
  });
  assert.deepEqual(mechanismNotesForRun(failed), notes.map((note) => note.intent));
  // The manual Stage B workspace duplicates each gap with only safe IDs/paths.
  const model = buildRepairCenterModel(failed, [notes[1], {gap_id: notes[2].gap_id, field_path: null}]);
  assert.equal(model.issues.length, 1);
  assert.equal(model.issues[0].scope, "FAILED_PROPOSAL");
});

test("a real missing primitive groups only within its slot and keeps each action and limitation", () => {
  const gap = {
    gap_id: "crossing_0", intent: "穿过敌人时获得能量", missing_primitive: "crossing_event",
    unrepresented_part: "无法判断角色是否穿过目标", field_path: "skills.e.actions[0].timing_intent",
    affects_numeric_simulation: true,
  };
  const second = {...gap, gap_id: "crossing_1", intent: "穿过敌人时施加标记", field_path: "skills.e.actions[1].timing_intent"};
  const otherSlot = {...gap, gap_id: "crossing_q", field_path: "skills.q.modes[0].actions[0].timing_intent"};
  const otherCause = {...gap, gap_id: "facing", missing_primitive: "facing_event", intent: "背后命中", unrepresented_part: "缺少朝向事件"};
  const run = makeRun({
    status: "SUCCEEDED", error: null,
    skill_proposal: {mechanic_program: {capability_gaps: [gap, second, otherSlot, otherCause]}},
  });
  const model = buildRepairCenterModel(run, [gap, {gap_id: second.gap_id, field_path: second.field_path}]);
  assert.equal(model.issues.length, 3);
  const [combined, q, facing] = model.issues;
  assert.equal(combined.target.slot, "e");
  assert.equal(combined.target.fieldPath, gap.field_path);
  assert.equal(combined.target.source, "task");
  assert.match(combined.explanation, /穿过敌人时获得能量/);
  assert.match(combined.explanation, /穿过敌人时施加标记/);
  assert.match(combined.explanation, /无法判断角色是否穿过目标/);
  assert.deepEqual(combined.technicalDetails.field_paths, [gap.field_path, second.field_path]);
  assert.equal(q.target.slot, "q");
  assert.match(q.explanation, /第 1 个模式/);
  assert.match(facing.explanation, /缺少朝向事件/);
  assert.equal(new Set(model.issues.map((issue) => issue.title)).size, 3);
  assert.ok(model.issues.every((issue) => issueSection(issue) === "gaps" && issue.repairEligibility === "NONE"));
  assert.deepEqual(mechanismNotesForRun(run), []);
});

test("generated action gaps, explicit feature blockers and distinct pathless limits are never suppressed as notes", () => {
  const action = {
    gap_id: "authoring_intent_1", missing_primitive: "UNMAPPED_AUTHORING_INTENT",
    field_path: "skills.passive.actions[0].timing_intent", intent: "闪避成功后触发",
  };
  const run = makeRun({
    error: null, status: "RUNNING",
    skill_proposal: {mechanic_program: {capability_gaps: [
      action,
      {...action, gap_id: "authoring_intent_2", field_path: null, feature_id: "required_feature"},
      {...action, gap_id: "explicit_gap", field_path: null},
      {description: "缺少独立位移轨迹。"}, {description: "伙伴资源账本未共享。"},
    ]}},
  });
  const model = buildRepairCenterModel(run);
  assert.equal(model.issues.length, 5);
  assert.match(model.issues[0].title, /被动/);
  assert.equal(model.issues[0].target.index, 0);
  assert.deepEqual(mechanismNotesForRun(run), []);
  assert.ok(model.issues.every((item) => item.severity === "GAP" && item.repairEligibility === "NONE"));
});

test("a later strict stage pass moves old fields to history while preserving mechanism GAP", () => {
  const run = makeRun({
    stage_status: {skill_mechanics: "SUCCEEDED"},
    skill_proposal: {mechanic_program: {capability_gaps: [{gap_id: "gap-unmodeled", feature_id: "state_lifecycle"}]}},
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed",
      details: {field_errors: [{field_path: "skills.support.actions[0]", error_type: "missing", rule_code: "FIELD_REQUIRED"}]},
    },
  });

  const model = buildRepairCenterModel(run);
  const oldIssue = model.issues.find((issue) => issue.scope === "REPAIR_HISTORY");
  const gap = model.issues.find((issue) => issue.scope === "MECHANISM_GAP");
  assert.ok(oldIssue);
  assert.equal(issueSection(oldIssue), "history");
  assert.ok(gap);
  assert.equal(gap.severity, "GAP");
  assert.equal(gap.title, "当前工作台还无法验证这项机制");
  assert.match(gap.repairStatus, /未验证/);
  assert.match(gap.repairStatus, /能力限制/);
  assert.doesNotMatch(gap.title, /GAP/);
});

test("current Authoring Draft validation resolves old proposal errors without rewriting FAILED history", () => {
  const run = makeRun({
    pipeline_version: 4,
    status: "FAILED",
    stage_status: {skill_mechanics: "FAILED"},
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed proposal",
      details: {
        response_contract: "combat_skillkit_authoring_ir_v1",
        field_errors: [{field_path: "skills.e", error_type: "value_error", rule_code: "DEFINED_SKILL_CONTENT_REQUIRED"}],
      },
    },
  });
  const validation = {
    contract: "combat_authoring_draft_v1" as const,
    status: "PASSED" as const,
    revision: 4,
    issues: [],
  };

  const model = buildRepairCenterModel(run, [], validation);
  const oldFailure = model.history.find((issue) => issue.scope === "REPAIR_HISTORY");

  assert.equal(run.status, "FAILED");
  assert.equal(run.stage_status.skill_mechanics, "FAILED");
  assert.ok(oldFailure);
  assert.equal(issueSection(oldFailure), "history");
  assert.match(oldFailure.draftImpact, /当前 Authoring Draft 修订 4 已通过/);
  assert.equal(model.issues.some((issue) => issue.scope === "CURRENT_DRAFT"), false);
  assert.equal(model.issues.some((issue) => issue.scope === "FAILED_PROPOSAL"), false);
});

test("an accepted proposal that leaves a current field invalid exposes the exact remaining draft issue", () => {
  const run = makeRun({
    pipeline_version: 4,
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed proposal",
      details: {
        response_contract: "combat_skillkit_authoring_ir_v1",
        field_errors: [{field_path: "skills.e", error_type: "value_error", rule_code: "DEFINED_SKILL_CONTENT_REQUIRED"}],
      },
    },
  });
  const validation = {
    contract: "combat_authoring_draft_v1" as const,
    status: "INCOMPLETE" as const,
    revision: 5,
    issues: [{field_path: "skills.e.description", rule_code: "FIELD_REQUIRED", message: "E 技能描述不能为空。"}],
  };

  const model = buildRepairCenterModel(run, [], validation);
  const currentIssue = model.issues.find((issue) => issue.scope === "CURRENT_DRAFT");
  const oldFailure = model.history.find((issue) => issue.scope === "REPAIR_HISTORY");

  assert.ok(currentIssue);
  assert.equal(currentIssue.technicalDetails.field_path, "skills.e.description");
  assert.equal(currentIssue.repairEligibility, "MANUAL_AUTHORING");
  assert.equal(issueSection(currentIssue), "open");
  assert.ok(oldFailure);
  assert.match(oldFailure.draftImpact, /未通过校验/);
});

test("current Draft problems group only shared skill/rule evidence and preserve every source issue", () => {
  const issues = [
    ...Array.from({length: 6}, (_, index) => ({
      field_path: `numeric.constellations[${index}]`,
      rule_code: "FIELD_REQUIRED",
      message: `C${index + 1} 命座尚未完成。`,
    })),
    {field_path: "skills.basic_attack", rule_code: "NUMERIC_TARGET_DEFINITION_REQUIRED", message: "普攻还没有可验证的 Typed Skill IR。"},
    {field_path: "skills.passive", rule_code: "NUMERIC_TARGET_DEFINITION_REQUIRED", message: "被动还没有可验证的 Typed Skill IR。"},
    {field_path: "numeric.values.skill_e_cooldown_seconds", rule_code: "NUMERIC_DECLARED_FIELD_REQUIRED", message: "E 冷却时间尚未填写。"},
    {field_path: "numeric.values.e.resource_gain", rule_code: "NUMERIC_MECHANIC_COVERAGE_REQUIRED", message: "E 的资源获取目标尚未覆盖。"},
    {field_path: "numeric.values.q.resource_spend", rule_code: "NUMERIC_MECHANIC_COVERAGE_REQUIRED", message: "Q 的资源消耗目标尚未覆盖。"},
    {field_path: "numeric.values.resource_sample_stack_cap", rule_code: "NUMERIC_RESOURCE_CAP_REQUIRED", message: "采样容量上限尚未覆盖。"},
    {field_path: "states.2", rule_code: "NUMERIC_TARGET_DEFINITION_REQUIRED", message: "状态来源尚未确认。"},
  ];

  const groups = groupCurrentDraftIssues(issues);
  const constellationGroup = groups.find((group) => group.id === "constellations:FIELD_REQUIRED");

  assert.ok(constellationGroup);
  assert.equal(constellationGroup.issues.length, 6);
  assert.match(constellationGroup.title, /C1–C6/);
  assert.equal(groups.flatMap((group) => group.issues).length, issues.length);
  assert.equal(groups.find((group) => group.id === "skill:basic_attack:NUMERIC_TARGET_DEFINITION_REQUIRED")?.issues.length, 1);
  assert.equal(groups.find((group) => group.id === "skill:passive:NUMERIC_TARGET_DEFINITION_REQUIRED")?.issues.length, 1);
  assert.equal(skillSlotFromDiagnosticPath("numeric.values.skill_e_cooldown_seconds"), "e");
  assert.equal(skillSlotFromDiagnosticPath("numeric.values.q.resource_spend"), "q");
});

test("different C5 validators group by saved parameter identity without dropping raw evidence", () => {
  const groups = groupCurrentDraftIssues([
    {
      field_path: "numeric.values[0].target_id",
      rule_code: "NUMERIC_TARGET_UNKNOWN",
      authoring_id: "c5_q_per_stack_extra",
      target_id: "constellation_c5_layer",
      parameter_label: "五命Q每层采样额外提升",
      message: "C5 数值没有可用的已批准机制决定。",
    },
    {
      field_path: "numeric.values.c5_q_per_stack_extra",
      rule_code: "NUMERIC_TARGET_DEFINITION_REQUIRED",
      authoring_id: "c5_q_per_stack_extra",
      target_id: "constellation_c5_layer",
      parameter_label: "五命Q每层采样额外提升",
      message: "C5 效果来源仍需重新审核。",
    },
    {
      field_path: "numeric.values.c5_q_other_parameter",
      rule_code: "NUMERIC_TARGET_UNKNOWN",
      authoring_id: "c5_q_other_parameter",
      parameter_label: "另一个 C5 参数",
      message: "另一个参数目标未知。",
    },
  ]);

  const c5Group = groups.find((group) => group.id === "numeric-value:c5_q_per_stack_extra");
  assert.ok(c5Group);
  assert.match(c5Group.title, /C5.*五命Q每层采样额外提升/);
  assert.equal(c5Group.issues.length, 2);
  assert.match(c5Group.summary, /C5 数值没有可用的已批准机制决定/);
  assert.match(c5Group.summary, /C5 效果来源仍需重新审核/);
  assert.equal(groups.length, 2);
  assert.equal(groups.flatMap((group) => group.issues).length, 3);
});

test("decision-backed diagnostics group by target metadata for a non-C5 constellation", () => {
  const groups = groupCurrentDraftIssues([
    {
      field_path: "numeric.values.c2_e_decision_bonus.target_id",
      source_path: "numeric.constellations.C2.effect",
      rule_code: "NUMERIC_TARGET_UNKNOWN",
      authoring_id: "c2_e_decision_bonus",
      target_id: "constellation_c2_e_bonus",
      parameter_label: "二命 E 额外倍率",
      decision_id: "2A",
      decision_status: "SOURCE_MISMATCH",
      decision_skill_slot: "e",
      decision_constellation_id: "C2",
      message: "C2 命座的既有数值来源指纹与当前机制文本不一致。",
    },
    {
      field_path: "numeric.values.c2_e_decision_bonus.target_fingerprint",
      source_path: "numeric.constellations.C2.effect",
      rule_code: "NUMERIC_TARGET_SOURCE_CHANGED",
      authoring_id: "legacy_c2_e_bonus",
      target_id: "constellation_c2_e_bonus",
      parameter_label: "二命 E 额外倍率",
      decision_id: "2A",
      decision_status: "SOURCE_MISMATCH",
      decision_skill_slot: "e",
      decision_constellation_id: "C2",
      message: "C2 命座对应的机制决定需要重新审核。",
    },
  ]);

  const decisionGroup = groups.find((group) => group.id === "decision-target:constellation_c2_e_bonus");
  assert.ok(decisionGroup);
  assert.match(decisionGroup.title, /C2.*二命 E 额外倍率/);
  assert.equal(decisionGroup.issues.length, 2);
  assert.match(decisionGroup.summary, /来源指纹与当前机制文本不一致/);
  assert.match(decisionGroup.summary, /机制决定需要重新审核/);
});

test("automatic repair history distinguishes unattempted and failed outcomes", () => {
  const unattempted = buildRepairCenterModel(makeRun({
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed",
      details: {automatic_repair_status: "NOT_ATTEMPTED", automatic_repair_reason: "PROVIDER_OR_INTERNAL_FAILURE_NOT_REPAIRABLE", field_errors: [{field_path: "skills.e.actions[0]", error_type: "missing", rule_code: "FIELD_REQUIRED", automatic_repair: "NOT_ATTEMPTED"}]},
    },
  })).issues[0];
  assert.match(unattempted.repairStatus, /未执行/);
  assert.match(unattempted.autoRepairReason, /系统运行故障/);

  const failed = buildRepairCenterModel(makeRun({
    error: {
      code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
      stage: "skill_mechanics",
      reason_code: "STAGE_RESPONSE_SCHEMA_INVALID",
      message: "failed",
      details: {automatic_repair_status: "FAILED", field_errors: [{field_path: "skills.e.actions[0]", error_type: "missing", rule_code: "FIELD_REQUIRED", automatic_repair: "ATTEMPTED_FAILED"}]},
    },
  })).issues[0];
  assert.match(failed.repairStatus, /已尝试但未通过/);
  assert.equal(issueSection(failed), "open");
});
