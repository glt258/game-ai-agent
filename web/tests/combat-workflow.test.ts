import assert from "node:assert/strict";
import test from "node:test";

import {expandNumericLevelsPreview} from "../features/combat-designer/draft-presentation";
import {numericGroupId} from "../features/combat-designer/presentation";
import {authoringProviderCallsUsed, canOfferGenerationResume, deriveGuidedAction, generationProgress, generationProviderCallsUsed, generationRequestBudget, generationRunNeedsStatusCheck, generationRunStatusUnconfirmed, hasUnsavedCreativeBrief, resolveProposalReviewDestination, type GuidedActionInput} from "../features/combat-designer/workflow";

const readyWorkspace: GuidedActionInput = {
  hasKit: true,
  isNewCharacterDraft: false,
  busy: false,
  guidedOperationActive: false,
  providerReady: true,
  aiBriefPresent: true,
  hasUnsavedEdits: false,
  hasInvalidEditor: false,
  hasPendingKitProposal: false,
  hasPendingAuthoringProposal: false,
  hasPendingNumericProposal: false,
  missingKitSkills: [],
  hasAnyDefinedKitSkill: true,
  missingKitNumericTargets: [],
  generation: null,
  authoring: null,
};

test("resumes the saved failed task before considering new generation", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    generation: {status: "FAILED", resumeAvailable: true},
    missingKitSkills: ["Support"],
  });

  assert.equal(action.kind, "RESUME_RUN");
  assert.equal(action.label, "继续完成角色");
  assert.match(action.description, /不会重跑/);
});

test("routes pending constellation names to the growth review panel", () => {
  assert.deepEqual(resolveProposalReviewDestination({
    numeric: null,
    skill: [],
    names: [{target_type: "constellation", target_id: "C4", status: "REVIEW_REQUIRED"}],
    constellation: [],
  }), {
    view: "growth",
    focus: "authoring-constellations",
    constellationId: "C4",
  });
});

test("routes a pending skill name proposal to its matching skill slot", () => {
  assert.deepEqual(resolveProposalReviewDestination({
    numeric: null,
    skill: [],
    names: [{target_type: "skill", target_id: "q", status: "REVIEW_REQUIRED"}],
    constellation: [],
  }), {view: "skill_editor", focus: null, skillSlot: "q"});
});

test("routes the newest projected pending skill proposal instead of an older slot", () => {
  assert.deepEqual(resolveProposalReviewDestination({
    numeric: null,
    skill: [
      {slot: "support", status: "REVIEW_REQUIRED"},
      {slot: "e", status: "REVIEW_REQUIRED"},
    ],
    names: [],
    constellation: [],
  }), {view: "skill_editor", focus: null, skillSlot: "support"});
});

test("labels the guided review action with the destination proposal type", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    hasPendingAuthoringProposal: true,
    pendingProposalDestination: {view: "growth", focus: "authoring-constellations", constellationId: "C4"},
  });

  assert.equal(action.kind, "REVIEW_PROPOSAL");
  assert.match(action.description, /命座/);
});

test("uses the repaired current draft instead of replaying its historical failed stage", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    generation: {status: "FAILED", resumeAvailable: true},
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: true},
  });

  assert.equal(action.kind, "CONTINUE_AUTHORING_NUMERIC");
  assert.equal(action.label, "设计数值");
});

test("continues the first missing authoring skill without exposing stage selection", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: ["Support"], needsConstellations: true, needsNumeric: true},
  });

  assert.equal(action.kind, "CONTINUE_AUTHORING_SKILLS");
  assert.equal(action.label, "继续完成角色");
  assert.match(action.description, /Support/);
});

test("chooses numeric completion after required skills are complete", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: true},
  });

  assert.equal(action.kind, "CONTINUE_AUTHORING_NUMERIC");
  assert.equal(action.label, "设计数值");
});

test("offers one batch structure proposal before numeric work for a historical draft", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    authoring: {
      loading: false,
      missingCoreConcept: false,
      missingSkills: [],
      needsConstellations: false,
      needsNumeric: true,
      unresolvedMechanicSourceCount: 9,
    },
  });

  assert.equal(action.kind, "COMPLETE_AUTHORING_MECHANICS");
  assert.equal(action.label, "AI 批量补全结构化机制");
  assert.match(action.description, /一次生成/);
  assert.match(action.description, /不会自动写入草稿/);
});

test("numeric generation can continue from the saved draft while a non-numeric proposal is pending", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    hasPendingAuthoringProposal: true,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: true, draftRevision: 7},
  });

  assert.equal(action.kind, "CONTINUE_AUTHORING_NUMERIC");
  assert.equal(action.label, "设计数值");
  assert.match(action.description, /已保存草稿修订 7/);
  assert.match(action.description, /不会被接受或并入数值输入/);
});

test("a pending numeric proposal must be reviewed before another numeric generation", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    hasPendingAuthoringProposal: true,
    hasPendingNumericProposal: true,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: true},
  });

  assert.equal(action.kind, "REVIEW_PROPOSAL");
});

test("pending non-numeric proposals do not bypass saved constellation prerequisites", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    hasPendingAuthoringProposal: true,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: true, needsNumeric: true},
  });

  assert.equal(action.kind, "REVIEW_PROPOSAL");
});

test("numeric generation asks to save unsaved draft edits first", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    hasPendingAuthoringProposal: true,
    hasUnsavedEdits: true,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: true},
  });

  assert.equal(action.kind, "SAVE_DRAFT");
});

test("keeps mechanism gaps reviewable when the authoring draft is complete", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: false},
  });

  assert.equal(action.kind, "REVIEW_DESIGN");
  assert.equal(action.label, "审核角色设计");
  assert.match(action.description, /机制 GAP/);
});

test("generates C1-C6 after skills and before numeric design", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: true, needsNumeric: true},
  });

  assert.equal(action.kind, "CONTINUE_AUTHORING_CONSTELLATIONS");
  assert.equal(action.label, "生成六命座");
});

test("opens a persisted finalized work instead of offering more generation", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    authoring: {loading: false, missingCoreConcept: false, missingSkills: [], needsConstellations: false, needsNumeric: false, finalized: true},
  });

  assert.equal(action.kind, "VIEW_FINAL_DESIGN");
  assert.equal(action.label, "查看已定稿设计");
});

test("routes the primary action to a pending proposal review", () => {
  const action = deriveGuidedAction({...readyWorkspace, hasPendingKitProposal: true});

  assert.equal(action.kind, "REVIEW_PROPOSAL");
  assert.equal(action.label, "审核 AI 提案");
  assert.equal(action.disabled, false);
});

test("routes a new character's normal action to an isolated complete candidate", () => {
  const action = deriveGuidedAction({
    ...readyWorkspace,
    isNewCharacterDraft: true,
    hasUnsavedEdits: true,
    missingKitSkills: ["普通攻击", "E"],
    hasAnyDefinedKitSkill: false,
  });

  assert.equal(action.kind, "START_SKILL_DESIGN");
  assert.equal(action.label, "生成完整技能方案");
  assert.match(action.description, /初始数值与 C1–C6/);
  assert.match(action.description, /不会改写当前作品/);
});

test("counts persisted product steps rather than draft revisions", () => {
  const progress = generationProgress({
    core_concept: "SUCCEEDED",
    skill_mechanics: "SUCCEEDED",
    numeric_constellations: "RUNNING",
  });

  assert.equal(progress.completed, 2);
  assert.equal(progress.total, 6);
  assert.equal(progress.currentLabel, "数值与命座");
  assert.equal(progress.nextLabel, "结构检查");
  assert.deepEqual(progress.completedLabels, ["核心玩法", "技能内容"]);
});

test("counts the V6 initial numeric design separately and maps calibration to its actual stage", () => {
  const progress = generationProgress({
    core_concept: "SUCCEEDED",
    skill_mechanics: "SUCCEEDED",
    initial_numeric_design: "SUCCEEDED",
    numeric_constellations: "RUNNING",
  }, "combat_designer_v6_unified");

  assert.equal(progress.completed, 3);
  assert.equal(progress.total, 7);
  assert.equal(progress.currentLabel, "数值校准");
  assert.equal(progress.nextLabel, "结构检查");
  assert.deepEqual(progress.completedLabels, ["角色战斗概念", "完整技能机制", "初始数值与 C1–C6"]);
});

test("keeps authoring proposals out of the V4 stage call budget", () => {
  const audits = [
    {stage: "core_concept", attempt_id: "core", attempt_kind: "INITIAL_GENERATION", final_status: "REUSED", provider_call_status: "NOT_CALLED"},
    {stage: "skill_mechanics", attempt_id: "skill", attempt_kind: "AI_REPAIR", provider_call_status: "RESPONSE_RECEIVED", attempt_count: 2, retry_count: 1},
    {stage: "initial_numeric_design", attempt_id: "initial-numeric", attempt_kind: "INITIAL_GENERATION", provider_call_status: "RESPONSE_RECEIVED"},
    {stage: "authoring_skill", attempt_id: "local-skill", attempt_kind: "USER_SKILL_PROPOSAL"},
    {stage: "authoring_numeric", attempt_id: "local-numeric", attempt_kind: "USER_NUMERIC_PROPOSAL"},
    {stage: "compile", outcome: "SUCCEEDED"},
  ];

  assert.equal(generationProviderCallsUsed(audits), 2);
  assert.equal(authoringProviderCallsUsed(audits), 2);
});

test("resume uses the physical request ledger and follows the server's insufficient-budget warning", () => {
  const audits = ["core_concept", "core_concept", "skill_mechanics"].map((stage, index) => ({stage, attempt_id: String(index)}));
  const base = {audits, max_provider_calls: 6};
  const ledger = {
    schema_version: "combat-provider-transport-budget/1.0", limit: 6, used: 5, remaining: 1,
    logical_calls: 3, reservation_count: 5, reserved: 0, dispatched: 5, responses_received: 2,
    state_unknown: 3, blocked: 0, retries: 2, legacy_detail_complete: true,
  };
  assert.deepEqual(generationRequestBudget({...base, provider_transport_budget: ledger}), {used: 5, remaining: 1, limit: 6});
  assert.deepEqual(generationRequestBudget(base), {used: 3, remaining: 3, limit: 6});
  const warning = {next_action: {kind: "REVIEW_BEFORE_NEW_RUN"}} as NonNullable<Parameters<typeof canOfferGenerationResume>[0]["failure_summary"]>;
  assert.equal(canOfferGenerationResume({resume_available: true, failure_summary: warning}), false);
  assert.equal(canOfferGenerationResume({resume_available: true}), true);
  assert.equal(canOfferGenerationResume({resume_available: false}), false);
});

test("labels an old active run as unconfirmed without treating it as failed", () => {
  const now = Date.parse("2026-11-16T08:30:00.000Z");

  assert.equal(generationRunNeedsStatusCheck("RUNNING", "2026-11-16T08:28:01.000Z", now), false);
  assert.equal(generationRunNeedsStatusCheck("RUNNING", "2026-11-16T08:28:01.000Z", now + 1_000), true);
  assert.equal(generationRunNeedsStatusCheck("QUEUED", null, now), true);
  assert.equal(generationRunNeedsStatusCheck("FAILED", "2026-11-16T08:00:00.000Z", now), false);
});

test("V6 structured model calls stay active for the full deadline and two polling intervals", () => {
  const updatedAt = "2026-11-16T08:28:00.000Z";
  const started = Date.parse(updatedAt);
  const run = {
    status: "RUNNING", generation_contract: "combat_designer_v6_unified", generation_mode: "runtime",
    current_stage: "skill_mechanics", stage_status: {skill_mechanics: "RUNNING"}, updated_at: updatedAt,
  } as const;
  for (const stage of ["core_concept", "skill_mechanics", "initial_numeric_design", "numeric_constellations"]) {
    for (const phase of ["RUNNING", "AI_REPAIRING"]) {
      const active = {...run, current_stage: stage, stage_status: {[stage]: phase}};
      assert.equal(generationRunStatusUnconfirmed(active, started + 120_000), false);
      assert.equal(generationRunStatusUnconfirmed(active, started + 180_000), false);
      const cutoff = stage === "core_concept" ? 190_000 : 310_000;
      assert.equal(generationRunStatusUnconfirmed(active, started + cutoff - 1), false);
      assert.equal(generationRunStatusUnconfirmed(active, started + cutoff), true);
      assert.equal(generationRunStatusUnconfirmed({...active, stop_after_stage: "skill_mechanics"}, started + 190_000), true);
    }
  }

  const atTwoMinutes = started + 120_000;
  assert.equal(generationRunStatusUnconfirmed({...run, status: "QUEUED"}, atTwoMinutes), true);
  assert.equal(generationRunStatusUnconfirmed({...run, generation_mode: "design_first"}, atTwoMinutes), true);
  assert.equal(generationRunStatusUnconfirmed({...run, generation_contract: null}, atTwoMinutes), true);
  assert.equal(generationRunStatusUnconfirmed({...run, stage_status: {skill_mechanics: "VALIDATING"}}, atTwoMinutes), true);
  assert.equal(generationRunStatusUnconfirmed({...run, current_stage: "compile", stage_status: {compile: "RUNNING"}}, atTwoMinutes), true);
  assert.equal(generationRunStatusUnconfirmed({...run, updated_at: "invalid"}, started), true);
  assert.equal(generationRunStatusUnconfirmed(run, started - 30_001), true);
  assert.equal(generationRunStatusUnconfirmed({...run, status: "INTERRUPTED_UNKNOWN"}, started), true);
  assert.equal(generationRunStatusUnconfirmed({...run, status_evidence: {confidence: "UNCONFIRMED"}}, started), true);
  assert.equal(generationRunStatusUnconfirmed({...run, status: "FAILED"}, started + 200_000), false);
});

test("shows the creative brief unsaved hint only after the text leaves its load/save baseline", () => {
  const baseline = {loading: false, characterId: "combat_demo", baseline: "原始设计要求"};

  assert.equal(hasUnsavedCreativeBrief({...baseline, brief: "原始设计要求"}), false);
  assert.equal(hasUnsavedCreativeBrief({...baseline, brief: "修改后的要求"}), true);
  // 用户改回基线内容时提示消失；仅空白差异仍视为未保存。
  assert.equal(hasUnsavedCreativeBrief({...baseline, brief: "原始设计要求 "}), true);
  assert.equal(hasUnsavedCreativeBrief({loading: true, characterId: "combat_demo", brief: "修改后的要求", baseline: "原始设计要求"}), false);
  assert.equal(hasUnsavedCreativeBrief({loading: false, characterId: "", brief: "修改后的要求", baseline: ""}), false);
});

test("expands level 1-15 numeric preview matching backend anchor interpolation", () => {
  const levels = expandNumericLevelsPreview("55", "73", "79");
  assert.deepEqual(levels, [
    "55.0", "56.6", "58.3", "59.9", "61.5",
    "63.2", "64.8", "66.5", "68.1", "69.7",
    "71.4", "73.0", "75.0", "77.0", "79.0",
  ]);
  assert.deepEqual(expandNumericLevelsPreview("55", null, "79"), []);
  assert.deepEqual(expandNumericLevelsPreview("0", "10", "20"), []);
});

test("groups ba_ prefixed and target_id basic_attack numeric entries under basic_attack", () => {
  assert.equal(numericGroupId("ba_first_hit_damage"), "basic_attack");
  assert.equal(numericGroupId("ba_line_hit_damage"), "basic_attack");
  assert.equal(numericGroupId("ba_first_hit_ding_shi_gain"), "basic_attack");
  assert.equal(numericGroupId("custom_multiplier", "damage_basic_attack_main_a_123"), "basic_attack");
  assert.equal(numericGroupId("e_cooldown_seconds"), "e");
  assert.equal(numericGroupId("ding_shi_cap", "resource_ding_shi_cap"), "other");
});
