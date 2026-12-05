export type GuidedActionKind =
  | "NONE"
  | "START_SKILL_DESIGN"
  | "RESUME_RUN"
  | "CONTINUE_AUTHORING_SKILLS"
  | "COMPLETE_AUTHORING_MECHANICS"
  | "REVIEW_AUTHORING_MECHANICS"
  | "CONTINUE_AUTHORING_CONSTELLATIONS"
  | "CONTINUE_AUTHORING_NUMERIC"
  | "CONTINUE_SKILLKIT"
  | "CONTINUE_SKILLKIT_NUMERIC"
  | "SAVE_DRAFT"
  | "REVIEW_PROPOSAL"
  | "REVIEW_DESIGN"
  | "VIEW_FINAL_DESIGN"
  | "RECOVERY_DETAILS";

export interface GuidedActionInput {
  hasKit: boolean;
  isNewCharacterDraft: boolean;
  busy: boolean;
  guidedOperationActive: boolean;
  providerReady: boolean;
  aiBriefPresent: boolean;
  hasUnsavedEdits: boolean;
  hasInvalidEditor: boolean;
  hasPendingKitProposal: boolean;
  hasPendingAuthoringProposal: boolean;
  hasPendingNumericProposal: boolean;
  missingKitSkills: string[];
  hasAnyDefinedKitSkill: boolean;
  missingKitNumericTargets: string[];
  generation: {
    status: string;
    resumeAvailable: boolean;
  } | null;
  authoring: {
    loading: boolean;
    missingCoreConcept: boolean;
    missingSkills: string[];
    needsConstellations: boolean;
    needsNumeric: boolean;
    unresolvedMechanicSourceCount?: number;
    hasPendingStageBMechanicCandidate?: boolean;
    hasPendingMechanicRecoveryProposal?: boolean;
    dirty?: boolean;
    busy?: boolean;
    draftRevision?: number | null;
    finalized?: boolean;
  } | null;
}

export interface GuidedAction {
  kind: GuidedActionKind;
  label: string;
  description: string;
  disabled: boolean;
}

function action(
  kind: GuidedActionKind,
  label: string,
  description: string,
  disabled = false,
): GuidedAction {
  return {kind, label, description, disabled};
}

function canGenerateAuthoringNumbers(input: GuidedActionInput): boolean {
  const authoring = input.authoring;
  return Boolean(
    authoring
    && !authoring.loading
    && !authoring.finalized
    && !authoring.missingCoreConcept
    && authoring.missingSkills.length === 0
    && !authoring.needsConstellations
    && authoring.needsNumeric,
  );
}

function authoringNumericAction(input: GuidedActionInput, hasOtherPendingProposal = false): GuidedAction {
  if (input.hasInvalidEditor) {
    return action("SAVE_DRAFT", "先修正内容格式", "保存的技能和 C1–C6 才会作为数值生成依据；修正结构错误后再继续。", true);
  }
  if (input.hasUnsavedEdits) {
    return action("SAVE_DRAFT", "保存当前修改", "数值提案只读取已保存修订；先保存当前编辑，待审候选不会自动合并。", false);
  }

  const revision = input.authoring?.draftRevision;
  const source = revision === null || revision === undefined ? "当前已保存草稿" : `已保存草稿修订 ${revision}`;
  const pendingNote = hasOtherPendingProposal ? "其他待审候选保持原状，不会被接受或并入数值输入。" : "待审候选不会被自动接受或并入数值输入。";
  return action(
    "CONTINUE_AUTHORING_NUMERIC",
    "设计数值",
    `根据${source}中的技能与 C1–C6 提出数值；${pendingNote}`,
    !input.providerReady,
  );
}

export function deriveGuidedAction(input: GuidedActionInput): GuidedAction {
  if (!input.hasKit) {
    return action("NONE", "选择角色或新建草稿", "选择角色后，系统会根据当前作品决定下一步。", true);
  }

  if (input.generation?.status === "QUEUED" || input.generation?.status === "RUNNING") {
    return action("NONE", "AI 正在完成角色…", "任务正在运行；完成的阶段会保留，取消后不会启动后续调用。", true);
  }

  if (input.guidedOperationActive) {
    return action("NONE", "AI 正在补全角色…", "系统正在保存每项已完成内容；当前操作结束后会显示下一步。", true);
  }

  if (input.busy || (input.authoring?.loading && !input.generation?.resumeAvailable)) {
    return action("NONE", "正在读取当前任务…", "正在恢复已保存的草稿和任务进度。", true);
  }

  if (input.hasPendingKitProposal) {
    return action("REVIEW_PROPOSAL", "审核 AI 提案", "查看提案内容与修改范围；接受前不会替换当前草稿。", false);
  }

  if (input.authoring?.hasPendingStageBMechanicCandidate) {
    return action(
      "REVIEW_AUTHORING_MECHANICS",
      "审核 Stage B 结构化候选",
      "本次技能生成已包含结构化机制候选；查看并确认后保存，不需要再次调用 AI 补全。",
      false,
    );
  }

  if (input.authoring?.hasPendingMechanicRecoveryProposal) {
    return action(
      "REVIEW_AUTHORING_MECHANICS",
      "审核结构化机制建议",
      "批量候选尚未写入草稿；审核关系与来源后保存已确认项。",
      false,
    );
  }

  if (input.hasPendingAuthoringProposal) {
    if (input.hasPendingNumericProposal || !canGenerateAuthoringNumbers(input)) {
      return action("REVIEW_PROPOSAL", "审核 AI 提案", "查看提案内容与修改范围；接受前不会替换当前草稿。", false);
    }
    return authoringNumericAction(input, true);
  }

  if (input.authoring?.finalized) {
    return action("VIEW_FINAL_DESIGN", "查看已定稿设计", "作品已定稿；你可以查看完整内容，或明确选择继续修改。", false);
  }

  if (
    input.isNewCharacterDraft
    && input.hasUnsavedEdits
    && input.missingKitSkills.length > 0
    && !input.hasAnyDefinedKitSkill
    && !input.generation
    && !input.hasInvalidEditor
  ) {
    return action("START_SKILL_DESIGN", "生成完整技能方案", "生成角色战斗概念、技能机制、初始数值与 C1–C6，再进行数值校准；候选只待审核，不会改写当前作品。", !input.providerReady || !input.aiBriefPresent);
  }

  if (input.hasInvalidEditor) {
    return action("SAVE_DRAFT", "先修正内容格式", "修正结构错误后，才能安全保存当前草稿。", true);
  }

  if (input.hasUnsavedEdits) {
    return action("SAVE_DRAFT", "保存当前修改", "先保存你的编辑，再继续生成；已有内容会按修订号保护。", false);
  }

  if (input.authoring) {
    if (input.authoring.missingCoreConcept) {
      if (input.generation && ["FAILED", "INTERRUPTED_UNKNOWN", "CANCELLED"].includes(input.generation.status) && input.generation.resumeAvailable) {
        return action("RESUME_RUN", "继续完成角色", "从已保存的核心玩法步骤继续；已保存的技能草稿会保留。", false);
      }
      return action("RECOVERY_DETAILS", "查看恢复说明", "角色构思尚未恢复；系统会保留现有内容并说明可用恢复方式。", false);
    }
    if (input.authoring.missingSkills.length > 0) {
      return action(
        "CONTINUE_AUTHORING_SKILLS",
        "继续完成角色",
        `将依次补全：${input.authoring.missingSkills.join("、")}。每项完成后立即保存。`,
        !input.providerReady,
      );
    }
    if ((input.authoring.unresolvedMechanicSourceCount ?? 0) > 0) {
      return action(
        "COMPLETE_AUTHORING_MECHANICS",
        "AI 批量补全结构化机制",
        input.authoring.dirty
          ? "当前作品有未保存修改；先在草稿中保存或取消这些编辑，再生成结构化候选。"
        : "从已保存技能、Stage A、可读取的历史 Stage B 响应和当前 Numeric Target 一次生成一份候选；可能产生费用，确认前不会调用，审核并保存前不会自动写入草稿。",
        !input.providerReady || input.authoring.dirty === true || input.authoring.busy === true,
      );
    }
    if (input.authoring.needsConstellations) {
      return action(
        "CONTINUE_AUTHORING_CONSTELLATIONS",
        "生成六命座",
        "根据已保存的技能机制提出 C1–C6；接受后只保存命座内容。",
        !input.providerReady,
      );
    }
    if (input.authoring.needsNumeric) {
      return authoringNumericAction(input);
    }
    return action("REVIEW_DESIGN", "审核角色设计", "技能、命座与数值已保存；查看完整作品并确认定稿。机制 GAP 会如实保留。", false);
  }

  if (input.generation && ["FAILED", "INTERRUPTED_UNKNOWN", "CANCELLED"].includes(input.generation.status)) {
    if (input.generation.resumeAvailable) {
      return action("RESUME_RUN", "继续完成角色", "从已保存的失败步骤继续；已经完成的步骤不会重跑。", false);
    }
    return action("RECOVERY_DETAILS", "查看已保留成果与诊断", "当前任务不能自动重试；先查看已保存内容和失败原因。", false);
  }

  if (input.missingKitSkills.length > 0) {
    const firstPass = !input.hasAnyDefinedKitSkill;
    return action(
      firstPass ? "START_SKILL_DESIGN" : "CONTINUE_SKILLKIT",
      firstPass ? "生成完整技能方案" : "补全缺失技能",
      firstPass
        ? "生成完整技能、初始数值、C1–C6 与校准结果；候选只待审核，不会改写当前作品。"
        : `只补全 ${input.missingKitSkills[0]}；其他已保存技能不会重新生成。`,
      !input.providerReady || !input.aiBriefPresent,
    );
  }

  if (input.missingKitNumericTargets.length > 0) {
    return action(
      "CONTINUE_SKILLKIT_NUMERIC",
      "继续生成数值与命座",
      `优先补全：${input.missingKitNumericTargets[0]}。已保存技能保持不变。`,
      !input.providerReady || !input.aiBriefPresent,
    );
  }

    return action("REVIEW_DESIGN", "审核角色设计", "初稿已就绪；机制 GAP 会保留展示，但不会阻止创作定稿。", false);
}

const PRODUCT_STEPS = [
  "core_concept",
  "skill_mechanics",
  "numeric_constellations",
  "compile",
  "mechanism_validation",
  "human_review",
] as const;

const PRODUCT_STEP_LABELS: Record<(typeof PRODUCT_STEPS)[number], string> = {
  core_concept: "核心玩法",
  skill_mechanics: "技能内容",
  numeric_constellations: "数值与命座",
  compile: "结构检查",
  mechanism_validation: "机制核验",
  human_review: "人工审核",
};

const V6_PRODUCT_STEPS = [
  "core_concept",
  "skill_mechanics",
  "initial_numeric_design",
  "numeric_constellations",
  "compile",
  "mechanism_validation",
  "human_review",
] as const;

const V6_PRODUCT_STEP_LABELS: Record<(typeof V6_PRODUCT_STEPS)[number], string> = {
  core_concept: "角色战斗概念",
  skill_mechanics: "完整技能机制",
  initial_numeric_design: "初始数值与 C1–C6",
  numeric_constellations: "数值校准",
  compile: "结构检查",
  mechanism_validation: "机制核验",
  human_review: "审核方案",
};

export function generationProgress(
  stageStatus: Record<string, string>,
  generationContract?: string | null,
): {
  completed: number;
  total: number;
  currentLabel: string;
  nextLabel: string;
  completedLabels: string[];
} {
  const unifiedV6 = generationContract === "combat_designer_v6_unified";
  const steps: readonly string[] = unifiedV6 ? V6_PRODUCT_STEPS : PRODUCT_STEPS;
  const labels: Record<string, string> = unifiedV6 ? V6_PRODUCT_STEP_LABELS : PRODUCT_STEP_LABELS;
  const completedLabels = steps.filter((step) => {
    const status = stageStatus[step];
    return status === "SUCCEEDED" || status === "MECHANISM_VERIFIED" || status === "REVIEW_REQUIRED";
  }).map((step) => labels[step]);
  const currentStep = steps.find((step) =>
    ["RUNNING", "QUEUED", "AI_REPAIRING", "REVALIDATING", "VALIDATING"].includes(stageStatus[step]),
  );
  const currentIndex = currentStep ? steps.indexOf(currentStep) : -1;
  const nextStep = currentIndex < 0
    ? steps.find((step) => !completedLabels.includes(labels[step]))
    : steps.slice(currentIndex + 1).find((step) => {
      const status = stageStatus[step];
      return status !== "SUCCEEDED" && status !== "MECHANISM_VERIFIED" && status !== "REVIEW_REQUIRED";
    });

  return {
    completed: completedLabels.length,
    total: steps.length,
    currentLabel: currentStep ? labels[currentStep] : "整理已保存结果",
    nextLabel: nextStep ? labels[nextStep] : "检查已保存结果",
    completedLabels,
  };
}

const GENERATION_PROVIDER_PHASES = new Set(["core_concept", "skill_mechanics", "initial_numeric_design", "numeric_constellations"]);
const AUTHORING_PROVIDER_PHASES = new Set(["authoring_skill", "authoring_numeric"]);

export function generationProviderCallsUsed(audits: Array<Record<string, unknown>>): number {
  return audits.filter((audit) =>
    Boolean(audit.attempt_id)
    && GENERATION_PROVIDER_PHASES.has(String(audit.stage))
    && audit.provider_call_status !== "NOT_CALLED"
    && audit.final_status !== "REUSED",
  ).length;
}

const GENERATION_STATUS_STALE_AFTER_MS = 2 * 60 * 1000;

export function generationRunNeedsStatusCheck(
  status: string,
  updatedAt: string | null | undefined,
  nowMs = Date.now(),
): boolean {
  if (status !== "QUEUED" && status !== "RUNNING") return false;
  if (typeof updatedAt !== "string") return true;
  const updatedAtMs = Date.parse(updatedAt);
  if (!Number.isFinite(updatedAtMs)) return true;
  if (updatedAtMs > nowMs + 30_000) return true;
  return nowMs - updatedAtMs >= GENERATION_STATUS_STALE_AFTER_MS;
}

export function authoringProviderCallsUsed(audits: Array<Record<string, unknown>>): number {
  return audits.filter((audit) =>
    Boolean(audit.attempt_id) && AUTHORING_PROVIDER_PHASES.has(String(audit.stage)),
  ).length;
}

/**
 * 「角色战斗设计要求」是否存在未保存修改。
 *
 * 基线是最近一次成功载入或成功写入 Draft 的文本：保存失败时调用方不得更新基线，
 * 因此提示会保留；用户把文本改回基线内容时提示自动消失。
 */
export function hasUnsavedCreativeBrief(input: {
  loading: boolean;
  characterId: string;
  brief: string;
  baseline: string;
}): boolean {
  if (input.loading || !input.characterId) return false;
  return input.brief !== input.baseline;
}
