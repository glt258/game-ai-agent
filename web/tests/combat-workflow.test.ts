import assert from "node:assert/strict";
import test from "node:test";

import {authoringProviderCallsUsed, deriveGuidedAction, generationProgress, generationProviderCallsUsed, generationRunNeedsStatusCheck, hasUnsavedCreativeBrief, type GuidedActionInput} from "../features/combat-designer/workflow";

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

test("labels an old active run as unconfirmed without treating it as failed", () => {
  const now = Date.parse("2026-11-16T08:30:00.000Z");

  assert.equal(generationRunNeedsStatusCheck("RUNNING", "2026-11-16T08:28:01.000Z", now), false);
  assert.equal(generationRunNeedsStatusCheck("RUNNING", "2026-11-16T08:28:01.000Z", now + 1_000), true);
  assert.equal(generationRunNeedsStatusCheck("QUEUED", null, now), true);
  assert.equal(generationRunNeedsStatusCheck("FAILED", "2026-11-16T08:00:00.000Z", now), false);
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
