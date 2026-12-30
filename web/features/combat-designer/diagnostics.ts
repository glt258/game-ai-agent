import type {CombatSkillSlotV2} from "../../lib/api/types";
import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import {skillOfflineRecovery, skillRunErrorText} from "../generation-tasks/generation-task-state";
import {SKILL_SLOT_LABELS} from "./combat-labels";

export type RepairCenterSection = "open" | "automatic" | "gaps" | "history";
export type RepairCenterStatus =
  | "REQUESTED"
  | "SUGGESTED"
  | "AWAITING_ACCEPTANCE"
  | "STALE"
  | "APPLIED"
  | "REVALIDATED"
  | "REVALIDATION_FAILED"
  | "REJECTED";

export type DiagnosticTarget = {
  kind: "skill" | "action" | "condition" | "constellation" | "number" | "task";
  source: "stage_b" | "stage_c" | "authoring" | "task";
  slot?: CombatSkillSlotV2;
  index?: number;
  fieldPath?: string;
};

export type RepairDiagnostic = {
  id: string;
  title: string;
  explanation: string;
  possibleCause: string;
  draftImpact: string;
  severity: "ERROR" | "GAP" | "INFO";
  scope: "FAILED_PROPOSAL" | "CURRENT_DRAFT" | "SYSTEM" | "MECHANISM_GAP" | "REPAIR_HISTORY";
  target: DiagnosticTarget;
  suggestedActions: string[];
  repairEligibility: "AI_SKILL" | "MANUAL_STAGE_B" | "MANUAL_AUTHORING" | "MANUAL_STAGE_C" | "SYSTEM_ONLY" | "NONE";
  repairStatus: string;
  autoRepairReason: string;
  technicalDetails: Record<string, unknown>;
};

export function presentCombatDiagnosticMessage(message: string | null | undefined, ruleCode?: string | null): string {
  if (!message) return "";
  message = decodeNumericHtmlEntities(message);
  if (ruleCode?.startsWith("RUNTIME_GAP")) return message;

  if (message === "an unmapped skill action requires an explicit Runtime gap") {
    return "动作缺少可映射的触发时机，也没有说明 Runtime 能力缺口。请先选择当前支持的触发时机；若 Runtime 无法表达，请填写具体缺口。此 Schema 错误本身不能证明 Runtime 不支持或机制已验证。";
  }
  if (message === "a Runtime-mapped action cannot also declare a mapping gap") {
    return "该动作已有可映射的触发时机，不能同时声明 Runtime 缺口。请保留支持的触发时机，或移除与它矛盾的缺口声明。";
  }
  return message;
}

export type RepairDiagnosticGroup = {
  id: string;
  title: string;
  summary: string;
  possibleCause: string;
  issueIds: string[];
};

export type CurrentDraftValidation = {
  contract: "combat_authoring_draft_v1";
  status: "PASSED" | "INCOMPLETE";
  revision: number;
  issues: Array<{
    field_path: string;
    rule_code: string;
    message: string;
    authoring_id?: string;
    target_id?: string;
    source_path?: string;
    unit?: string;
    parameter_label?: string;
    decision_id?: string;
    decision_status?: string;
    decision_skill_slot?: string;
    decision_constellation_id?: string;
  }>;
};

export type CurrentDraftIssueGroup = {
  id: string;
  title: string;
  summary: string;
  issues: CurrentDraftValidation["issues"];
};

export type RepairCenterModel = {
  issues: RepairDiagnostic[];
  groups: RepairDiagnosticGroup[];
  history: RepairDiagnostic[];
  hasSystemFailure: boolean;
};

const SLOT_LABELS = SKILL_SLOT_LABELS;

const CURRENT_DRAFT_RULE_LABELS: Record<string, string> = {
  FIELD_REQUIRED: "必需设计内容未填写",
  NUMERIC_RESOURCE_CAP_REQUIRED: "资源容量目标未覆盖",
  NUMERIC_DECLARED_FIELD_REQUIRED: "声明的数值参数未填写",
  NUMERIC_MECHANIC_COVERAGE_REQUIRED: "技能机制缺少数值目标",
  NUMERIC_TARGET_DEFINITION_REQUIRED: "缺少可验证的 Typed 机制",
  NUMERIC_TARGET_UNKNOWN: "已保存数值未匹配机制目标",
  NUMERIC_TARGET_SOURCE_CHANGED: "数值来源已变化",
  NUMERIC_TARGET_UNIT_MISMATCH: "数值单位不匹配",
};

export function skillSlotFromDiagnosticPath(fieldPath: string): CombatSkillSlotV2 | null {
  const skillPath = /^skills\.(basic_attack|passive|e|q|support|r)(?:\.|$)/.exec(fieldPath);
  if (skillPath) return skillPath[1] as CombatSkillSlotV2;

  const numericPath = /^numeric\.values\.(?:skill_)?(basic_attack|passive|e|q|support|r)(?:[._]|$)|^numeric\.values\.resource_(basic_attack|passive|e|q|support|r)_/.exec(fieldPath);
  const slot = numericPath?.[1] ?? numericPath?.[2];
  return slot ? slot as CombatSkillSlotV2 : null;
}

/**
 * Group only validation results with a shared skill and rule, or a shared
 * constellation rule. Other fields stay separate because their relationship
 * is not established by the validator's evidence.
 */
export function groupCurrentDraftIssues(
  issues: CurrentDraftValidation["issues"],
): CurrentDraftIssueGroup[] {
  const groups = new Map<string, CurrentDraftValidation["issues"]>();
  const decisionTargetsByAuthoringId = new Map<string, Set<string>>();

  for (const issue of issues) {
    if (!issue.target_id || !issue.decision_status || !issue.authoring_id) continue;
    const targets = decisionTargetsByAuthoringId.get(issue.authoring_id) ?? new Set<string>();
    targets.add(issue.target_id);
    decisionTargetsByAuthoringId.set(issue.authoring_id, targets);
  }

  for (const issue of issues) {
    const constellation = /^numeric\.constellations\[(\d+)\]/.exec(issue.field_path);
    const sourceConstellation = /^numeric\.constellations\.(C[1-6])(?:\.|$)/.exec(issue.source_path ?? "");
    const decisionConstellation = issue.decision_constellation_id ?? sourceConstellation?.[1];
    const slot = issue.decision_skill_slot && SLOT_LABELS[issue.decision_skill_slot as CombatSkillSlotV2]
      ? issue.decision_skill_slot as CombatSkillSlotV2
      : skillSlotFromDiagnosticPath(issue.field_path);
    const numericPathId = /^numeric\.values\.([a-z][a-z0-9_]{1,119})(?:\.|$)/.exec(issue.field_path)?.[1];
    const numericId = issue.authoring_id ?? numericPathId;
    const relatedDecisionTargets = numericId ? decisionTargetsByAuthoringId.get(numericId) : undefined;
    const decisionTargetId = issue.target_id && issue.decision_status
      ? issue.target_id
      : relatedDecisionTargets?.size === 1 ? [...relatedDecisionTargets][0] : undefined;
    const key = decisionTargetId
      ? `decision-target:${decisionTargetId}`
      : numericId ? `numeric-value:${numericId}`
      : constellation
      ? `constellations:${issue.rule_code}`
      : slot
        ? `skill:${slot}:${issue.rule_code}`
        : `field:${issue.field_path}:${issue.rule_code}`;
    groups.set(key, [...(groups.get(key) ?? []), issue]);
  }

  return [...groups.entries()].map(([id, groupedIssues]) => {
    const first = groupedIssues[0];
    const constellationNumbers = groupedIssues.flatMap((issue) => {
      const match = /^numeric\.constellations\[(\d+)\]/.exec(issue.field_path);
      return match ? [Number(match[1]) + 1] : [];
    });
    const sourceConstellation = /^numeric\.constellations\.(C[1-6])(?:\.|$)/.exec(first.source_path ?? "");
    const decisionConstellation = first.decision_constellation_id ?? sourceConstellation?.[1];
    const slot = first.decision_skill_slot && SLOT_LABELS[first.decision_skill_slot as CombatSkillSlotV2]
      ? first.decision_skill_slot as CombatSkillSlotV2
      : skillSlotFromDiagnosticPath(first.field_path);
    const ruleLabel = CURRENT_DRAFT_RULE_LABELS[first.rule_code] ?? "校验未通过";
    const numericId = first.authoring_id
      ?? /^numeric\.values\.([a-z][a-z0-9_]{1,119})(?:\.|$)/.exec(first.field_path)?.[1];
    const numericConstellation = numericId ? /^c([1-6])_/i.exec(numericId) : null;
    const numericLabel = first.parameter_label ?? numericId;
    const title = decisionConstellation
      ? `${decisionConstellation} · ${numericLabel ?? "机制决定关联数值"} · ${ruleLabel}`
      : numericConstellation
      ? `C${numericConstellation[1]} · ${numericLabel} · ${ruleLabel}`
      : numericId
        ? `${numericLabel} · ${ruleLabel}`
        : constellationNumbers.length > 0
      ? `${constellationNumbers.length === 6 ? "C1–C6" : constellationNumbers.map((number) => `C${number}`).join("、")} · ${ruleLabel}`
      : slot
        ? `${SLOT_LABELS[slot]} · ${ruleLabel}`
        : first.field_path.startsWith("states.")
          ? `状态来源 · ${ruleLabel}`
          : first.field_path.startsWith("numeric.values.resource_")
            ? `资源数值 · ${ruleLabel}`
            : `设计字段 · ${ruleLabel}`;
    const messages = [...new Set(groupedIssues.map((issue) => issue.message))];
    const summary = groupedIssues.length === 1
      ? first.message
      : `${groupedIssues.length} 条原始校验：${messages.join("；")}`;

    return {id, title, summary, issues: groupedIssues};
  });
}

const FIELD_LABELS: Record<string, string> = {
  skills: "技能组",
  ...SKILL_SLOT_LABELS,
  actions: "技能动作",
  timing_intent: "触发时机",
  runtime_gap: "暂不支持的机制",
  activation_cost_mode: "释放消耗方式",
  kind: "类型",
  conditions: "触发条件",
  resource_gain: "资源获取",
  resource_spend: "资源消耗",
  kind_ref: "资源类型",
  reference_id: "关联资源或状态",
  constellations: "命座",
  values: "数值参数",
  growth_curve_overrides: "成长曲线",
  anchors: "成长锚点",
  character_id: "角色关联",
  display_name: "角色名称",
  schema_version: "技能数据格式",
  source_fingerprint: "角色资料版本",
  name: "名称",
  description: "描述",
  trigger: "触发方式",
  input_type: "输入方式",
  target: "作用目标",
  detail: "效果说明",
  unit: "数值单位",
  states: "状态效果",
  state_id: "状态标识",
  resource_id: "资源标识",
  operation: "效果操作",
  mechanic_program: "机制执行定义",
  feature_bindings: "机制关联证据",
  rules: "机制规则",
  operation_ids: "机制操作关联",
  acceptance_expectation_ids: "验证目标",
};

const RULE_EXPLANATIONS: Record<string, {title: string; explanation: string; cause: string}> = {
  ACTION_TIMING_OR_RUNTIME_GAP_REQUIRED: {
    title: "动作缺少可识别的触发时机",
    explanation: "动作缺少有效的触发时机，也没有标明现有战斗系统无法表达的部分。",
    cause: "校验需要明确动作在什么条件下发生。缺少触发时机并不代表系统不支持该动作。",
  },
  FREE_ACTIVATION_CONFLICT: {
    title: "技能释放条件冲突",
    explanation: "技能标为无消耗，却同时设置了冷却、充能或激活时的资源消耗。",
    cause: "释放方式与实际消耗需要一致，系统不能直接删掉已有消耗。",
  },
  JSON_DUPLICATE_KEY: {
    title: "重复字段的值冲突",
    explanation: "同一字段出现了不同的值，系统无法安全合并。",
    cause: "选择其中一个值可能改动技能设计，原草稿已保留。",
  },
  MECHANIC_ID_NAMESPACE_COLLISION: {
    title: "Resource 与 State 标识冲突",
    explanation: "State ID 与 Stage A Resource ID 重名；namespace 标签不同也不能共用同一标识。",
    cause: "为该 State 使用独立 ID，并一致更新它的 State 引用；保持 Stage A Resource 与其他技能内容不变。",
  },
  STATE_CREATION_PATH_REQUIRED: {
    title: "状态引用缺少创建来源",
    explanation: "技能条件读取了已声明 State，但没有受支持、先于触发命中的创建动作。",
    cause: "检查真实创建事件；若来源是当前 Runtime 无法表达的外部事件，保留完整效果为能力缺口，不要删掉机制或改成无条件伤害。",
  },
  VALID_CONTENT_CHANGED: {
    title: "自动修复超出允许范围",
    explanation: "自动修复改动了与诊断无关的内容，因此候选未被采用。",
    cause: "保留原始技能与备注；只修复错误路径和明确授权的依赖引用。",
  },
  FIELD_REQUIRED: {
    title: "缺少必需内容",
    explanation: "当前技能设计少了一项必需内容，因此系统无法按本阶段的规则继续校验。",
    cause: "可能是生成结果漏掉了该项，也可能是生成阶段与校验契约不一致；现有信息不足以确认具体原因。",
  },
  FIELD_NOT_ALLOWED: {
    title: "配置位置与技能格式不匹配",
    explanation: "这项配置出现在当前技能格式不接受的位置。原提案没有被应用。",
    cause: "可能是输出使用了其他阶段的字段结构，或该动作类型不支持此配置；需要结合实际字段和响应契约判断。",
  },
  SCHEMA_RULE_NOT_CLASSIFIED: {
    title: "技能数据结构暂时无法归类",
    explanation: "技能数据没有满足当前结构约束，但系统没有足够证据解释具体业务原因。",
    cause: "原因尚未确认。请查看安全技术详情或由系统侧检查响应契约。",
  },
  FIELD_TYPE_STRING: {
    title: "内容类型不符合要求",
    explanation: "此处需要填写文本内容。",
    cause: "可能是模型返回了不符合当前字段类型的数据；需要按实际字段修正。",
  },
  FIELD_TYPE_NUMBER: {
    title: "数值格式不符合要求",
    explanation: "此处需要有效数值，当前内容无法按数值规则校验。",
    cause: "可能是数值格式错误，或字段与当前阶段的数值契约不匹配。",
  },
  FIELD_TYPE_OBJECT: {
    title: "技能结构不完整",
    explanation: "此处需要一组有明确字段的内容，当前结构无法通过校验。",
    cause: "可能是输出遗漏了结构层级；现有诊断不能确认应补入哪些业务内容。",
  },
  FIELD_TYPE_LIST: {
    title: "动作或条件列表格式不符合要求",
    explanation: "此处需要按顺序组织的动作或条件列表。",
    cause: "可能是输出把单项内容放在了列表字段，或列表结构与当前契约不一致。",
  },
  FIELD_VALUE_NOT_ALLOWED: {
    title: "选项不在支持范围内",
    explanation: "当前选项不属于此字段允许的取值。",
    cause: "可能是模型使用了未支持的动作类型或枚举值。",
  },
  GROWTH_ANCHOR_LEVELS_INVALID: {
    title: "成长锚点等级不完整",
    explanation: "这条自定义成长曲线需要等级 6、12、15 各一个锚点；缺少或重复的等级会阻止数值提案校验。",
    cause: "当前错误定位到具体曲线和锚点组；在可视化修复区补齐缺失等级，或删除多余锚点。",
  },
  GROWTH_ANCHOR_VALUE_INVALID: {
    title: "成长锚点系数无效",
    explanation: "成长锚点必须是有限的正数，当前曲线无法通过数值校验。",
    cause: "请在对应等级输入有效系数，再重新校验。",
  },
  GROWTH_ANCHOR_LEVEL_1_INVALID: {
    title: "等级 1 成长系数无效",
    explanation: "等级 1 是成长基准，系数必须固定为 1。",
    cause: "请保留等级 1 基准，并只编辑等级 6、12、15 的锚点。",
  },
  GROWTH_CURVE_ID_RESERVED: {
    title: "自定义曲线标识与标准曲线冲突",
    explanation: "自定义成长曲线不能占用项目标准曲线的标识。",
    cause: "请为自定义曲线保留独立标识；数值和目标引用仍会保留。",
  },
  GROWTH_TARGET_ID_DUPLICATE: {
    title: "成长曲线重复关联数值",
    explanation: "同一条成长曲线不能重复关联同一个数值参数。",
    cause: "请在该曲线的数值参数列表中删除重复项，再重新校验。",
  },
};

function decodeNumericHtmlEntities(value: string): string {
  return value.replace(/&#(?:x([0-9a-f]{1,6})|(\d{1,7}));/gi, (entity, hexadecimal: string | undefined, decimal: string | undefined) => {
    const codePoint = Number.parseInt(hexadecimal ?? decimal ?? "", hexadecimal ? 16 : 10);
    if (!Number.isInteger(codePoint) || codePoint <= 0 || codePoint > 0x10ffff || (codePoint >= 0xd800 && codePoint <= 0xdfff)) {
      return entity;
    }
    return String.fromCodePoint(codePoint);
  });
}

function decodeNumericHtmlEntitiesDeep<T>(value: T): T {
  if (typeof value === "string") return decodeNumericHtmlEntities(value) as T;
  if (Array.isArray(value)) return value.map((item) => decodeNumericHtmlEntitiesDeep(item)) as T;
  if (typeof value === "object" && value !== null) {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [key, decodeNumericHtmlEntitiesDeep(item)]),
    ) as T;
  }
  return value;
}

/** Decode numeric entities in the plain-text failure summary before React renders it. */
export function normalizeGenerationFailureSummaryForDisplay<T>(summary: T): T {
  return decodeNumericHtmlEntitiesDeep(summary);
}

const AUTOMATIC_REPAIR_REASONS: Record<string, string> = {
  REPAIR_SCOPE_UNVERIFIABLE: "系统无法确认纠错范围，为避免改动其他有效内容，未发起自动纠错。",
  PROVIDER_OR_INTERNAL_FAILURE_NOT_REPAIRABLE: "这是 Provider 或系统运行故障，不属于可安全改写的模型结构错误，因此自动修复未启动。",
  LEGACY_RUN_NOT_AUTHORIZED: "该任务使用旧版流程，历史任务没有授权自动纠错，因此未发起额外调用。",
  AUTO_REPAIR_LIMIT_REACHED: "本阶段已达到自动纠错次数上限，没有继续调用模型。",
  CANCELLED_BEFORE_REPAIR: "任务在自动纠错调用前被取消，没有发起额外调用。",
  AUTO_REPAIR_ARTIFACT_STORE_UNAVAILABLE: "本机加密响应不可用，系统没有原始失败内容可供安全修复。",
  AUTO_REPAIR_INTERNAL_ERROR: "自动纠错流程发生内部错误，系统保留了原始失败状态。",
};

type PathToken = {kind: "field"; value: string} | {kind: "index"; value: number};

function parseFieldPath(path: string): PathToken[] {
  const tokens: PathToken[] = [];
  const expression = /([A-Za-z_][A-Za-z0-9_-]*)|\[(\d+)\]/g;
  for (const match of path.matchAll(expression)) {
    if (match[1]) tokens.push({kind: "field", value: match[1]});
    else if (match[2]) tokens.push({kind: "index", value: Number(match[2])});
  }
  return tokens;
}

function fieldLabel(field: string): string | null {
  return FIELD_LABELS[field] ?? null;
}

function firstField(tokens: PathToken[], value: string): number {
  return tokens.findIndex((token) => token.kind === "field" && token.value === value);
}

function stageBRepairSource(run: CombatDesignerGenerationRun): DiagnosticTarget["source"] {
  const responseContract = typeof run.error?.details.response_contract === "string"
    ? run.error.details.response_contract
    : null;
  if (responseContract === "combat_skillkit_authoring_ir_v1" || responseContract === "combat_authoring_skill_ir_v1") {
    return "authoring";
  }
  if (responseContract === "combat_skillkit_skill_ir_v2" || (!responseContract && run.pipeline_version === 3)) {
    return "stage_b";
  }
  return "task";
}

function targetForPath(path: string, run: CombatDesignerGenerationRun): {
  target: DiagnosticTarget;
  location: string;
} {
  const tokens = parseFieldPath(path);
  const skillRoot = firstField(tokens, "skills");
  const stage = run.current_stage;
  const isProductDraftPath = run.workflow_mode === "product_workbench_vnext"
    && ["skills", "numeric", "core_concept"].includes(tokens[0]?.kind === "field" ? tokens[0].value : "");
  const source: DiagnosticTarget["source"] = isProductDraftPath
    ? "authoring"
    : stage === "numeric_constellations"
      ? "stage_c"
      : stage === "skill_mechanics"
        ? stageBRepairSource(run)
        : "task";

  if (skillRoot >= 0) {
    const slotToken = tokens[skillRoot + 1];
    const slot = slotToken?.kind === "field" && slotToken.value in SLOT_LABELS
      ? slotToken.value as CombatSkillSlotV2
      : undefined;
    const slotLabel = slot ? SLOT_LABELS[slot] : "技能组";
    const modesIndex = firstField(tokens, "modes");
    const mode = modesIndex >= 0 ? tokens[modesIndex + 1] : undefined;
    const modeLabel = mode?.kind === "index" ? ` · 第 ${mode.value + 1} 个模式` : "";
    const actionsIndex = firstField(tokens, "actions");
    const conditionsIndex = firstField(tokens, "conditions");
    if (actionsIndex >= 0 && tokens[actionsIndex + 1]?.kind === "index") {
      const index = (tokens[actionsIndex + 1] as Extract<PathToken, {kind: "index"}>).value;
      const suffix = tokens.slice(actionsIndex + 2).flatMap((token) => {
        if (token.kind === "index") return [`第 ${token.value + 1} 项`];
        const label = fieldLabel(token.value);
        return label && token.value !== slot ? [label] : [];
      });
      return {
        target: {kind: "action", source, slot, index, fieldPath: path},
        location: `${slotLabel}${modeLabel} · 第 ${index + 1} 个动作${suffix.length ? ` · ${suffix.join(" · ")}` : ""}`,
      };
    }
    if (conditionsIndex >= 0 && tokens[conditionsIndex + 1]?.kind === "index") {
      const index = (tokens[conditionsIndex + 1] as Extract<PathToken, {kind: "index"}>).value;
      return {
        target: {kind: "condition", source, slot, index, fieldPath: path},
        location: `${slotLabel} · 第 ${index + 1} 个触发条件`,
      };
    }
    const knownSuffix = tokens.slice(skillRoot + 2).flatMap((token) => {
      if (token.kind === "index") return [`第 ${token.value + 1} 项`];
      const label = fieldLabel(token.value);
      return label ? [label] : [];
    });
    return {
      target: {kind: "skill", source, slot, fieldPath: path},
      location: `${slotLabel}${knownSuffix.length ? ` · ${knownSuffix.join(" · ")}` : ""}`,
    };
  }

  const constellationIndex = firstField(tokens, "constellations");
  if (constellationIndex >= 0) {
    const indexToken = tokens[constellationIndex + 1];
    const index = indexToken?.kind === "index" ? indexToken.value : undefined;
    const label = index === undefined ? "命座" : `C${index + 1} 命座`;
    return {
      target: {kind: "constellation", source, index, fieldPath: path},
      location: label,
    };
  }

  const growthMatch = /^growth_curve_overrides\[(\d+)\](?:\.anchors(?:\[(\d+)\])?(?:\.factor)?)?/.exec(path);
  if (growthMatch) {
    const curveNumber = Number(growthMatch[1]) + 1;
    const anchorIndex = growthMatch[2] === undefined ? null : Number(growthMatch[2]);
    const anchorLevel = anchorIndex !== null ? [6, 12, 15][anchorIndex] : undefined;
    return {
      target: {kind: "number", source, fieldPath: path},
      location: anchorLevel === undefined
        ? `自定义成长曲线 ${curveNumber} · 成长锚点组`
        : `自定义成长曲线 ${curveNumber} · 等级 ${anchorLevel} 锚点系数`,
    };
  }

  const valuesIndex = firstField(tokens, "values");
  if (valuesIndex >= 0 || /(^|\.)(numeric|values)(\.|\[|$)/.test(path)) {
    return {
      target: {kind: "number", source, index: undefined, fieldPath: path},
      location: "数值与成长参数",
    };
  }

  const root = tokens.find((token): token is Extract<PathToken, {kind: "field"}> => token.kind === "field");
  const rootLabel = root ? fieldLabel(root.value) : null;
  if (rootLabel && ["character_id", "display_name", "schema_version", "source_fingerprint"].includes(root!.value)) {
    return {
      target: {kind: "task", source: "task", fieldPath: path},
      location: `角色与响应关联信息 · ${rootLabel}`,
    };
  }
  return {target: {kind: "task", source: "task", fieldPath: path}, location: "任务响应结构"};
}

function isSystemFailure(run: CombatDesignerGenerationRun): boolean {
  const code = run.error?.code ?? "";
  const reason = run.error?.reason_code ?? "";
  const failureCategory = typeof run.error?.details.failure_category === "string"
    ? run.error.details.failure_category
    : "";
  return /INTERNAL_ERROR|ROUTE|DISPATCH|CONTRACT_MISMATCH|VALIDATOR_INTERNAL/i.test(`${code} ${reason}`)
    || failureCategory === "system";
}

function ruleExplanation(ruleCode: string | null, path: string, location: string): {
  title: string;
  explanation: string;
  cause: string;
} {
  if (path.startsWith("growth_curve_overrides[") && path.includes(".anchors") && ruleCode === "COLLECTION_MINIMUM_NOT_MET") {
    return {
      title: "成长锚点等级不完整",
      explanation: `${location}需要等级 6、12、15 各一个系数；当前曲线缺少必需锚点。`,
      cause: "请在可视化修复区补齐缺失等级，再保存并重新校验。",
    };
  }
  if (ruleCode === "FIELD_REQUIRED" && location.includes("资源")) {
    return {
      title: "缺少资源引用",
      explanation: `${location}缺少必需的资源类型引用。请从角色已定义的资源中选择，并重新校验。`,
      cause: "可能是动作类型与资源配置不匹配，或引用在响应中遗漏；现有信息不足以确认是哪一种。",
    };
  }
  if (ruleCode === "FIELD_REQUIRED" && location.includes("命座")) {
    return {
      title: "命座内容不完整",
      explanation: `${location}缺少必需内容；数值提案没有因此覆盖已有草稿。`,
      cause: "可能是命座名称或效果内容遗漏；应按实际设计补全后重新校验。",
    };
  }
  if (ruleCode === "FIELD_REQUIRED" && location.includes("动作")) {
    return {
      title: "技能动作缺少必需内容",
      explanation: `${location}缺少当前动作所需内容，系统无法按本阶段的规则继续校验。`,
      cause: "可能是动作输出不完整，也可能是动作类型与对应字段不匹配；根因尚未确认。",
    };
  }
  if (ruleCode && RULE_EXPLANATIONS[ruleCode]) return RULE_EXPLANATIONS[ruleCode];
  if (ruleCode?.includes("REFERENCE")) {
    return {
      title: "资源或状态引用未能匹配",
      explanation: `${location} 中的引用无法与当前角色已定义的资源或状态对应。原提案没有被应用。`,
      cause: "可能是引用标识与角色定义不一致；需要用已定义资源或状态重新选择，并重新校验。",
    };
  }
  if (ruleCode?.includes("CONSTELLATION") || path.includes("constellations")) {
    return {
      title: "命座结构需要检查",
      explanation: "命座内容没有通过当前数值阶段的结构校验；其他已保存内容没有因此被覆盖。",
      cause: "可能是命座标识、效果内容或数值结构不完整；请查看具体定位后再修改。",
    };
  }
  return {
    title: "技能数据出现了暂时无法归类的结构问题",
    explanation: "系统无法从已保存的诊断信息安全判断具体业务原因。原有草稿保持不变。",
    cause: "原因尚未确认。请查看定位信息和安全技术详情；不要据此删除有效技能或机制。",
  };
}

function autoRepairStatus(run: CombatDesignerGenerationRun): {status: string; reason: string} {
  const details = run.error?.details ?? {};
  const status = typeof details.automatic_repair_status === "string"
    ? details.automatic_repair_status
    : "NOT_ATTEMPTED";
  const reasonCode = typeof details.automatic_repair_reason === "string"
    ? details.automatic_repair_reason
    : status === "FAILED" ? "ATTEMPTED_FAILED" : "NOT_RECORDED";
  if (status === "SUCCEEDED") return {status: "已尝试并通过阶段校验", reason: "自动纠错结果已通过该阶段的严格结构校验；机制执行仍需单独验证。"};
  if (status === "FAILED") return {status: "已尝试，但仍未通过校验", reason: "系统已用完本阶段允许的一次自动纠错；失败提案未覆盖原有草稿。"};
  if (status === "IN_PROGRESS") return {status: "执行中", reason: "系统已为本阶段保留一次自动纠错额度。"};
  if (status === "NOT_ATTEMPTED") {
    return {
      status: "未执行",
      reason: AUTOMATIC_REPAIR_REASONS[reasonCode] ?? (reasonCode === "NOT_RECORDED"
        ? "历史诊断没有记录未执行原因；系统不能安全推断。"
        : "当前失败类型没有满足自动纠错条件；详细原因保留在技术诊断中。"),
    };
  }
  return {status: "状态未知", reason: "任务没有保存足够信息确认自动纠错是否执行。"};
}

function asSafeObject(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function gapText(value: unknown): string {
  return typeof value === "string" ? decodeNumericHtmlEntities(value).trim() : "";
}

function savedMechanismGaps(run: CombatDesignerGenerationRun): Record<string, unknown>[] {
  const program = asSafeObject(run.skill_proposal?.mechanic_program);
  const saved = run.error?.details.capability_gaps;
  return [program?.capability_gaps, saved]
    .flatMap((items) => Array.isArray(items) ? items : [])
    .map(asSafeObject)
    .filter((item): item is Record<string, unknown> => item !== null);
}

// Both Stage B compilers store mechanism_notes as numbered, pathless gaps.
// The same primitive with an action path is a real, unresolved trigger.
function compilerNote(gap: Record<string, unknown>): string {
  if (gap.missing_primitive !== "UNMAPPED_AUTHORING_INTENT"
    || !/^authoring_intent_\d+$/.test(gapText(gap.gap_id))
    || gap.field_path || gap.feature_id || gap.rule_id) return "";
  return gapText(gap.intent) || gapText(gap.unrepresented_part);
}

/** Keep authored text available for review without counting it as a failed check. */
export function mechanismNotesForRun(run: CombatDesignerGenerationRun | null | undefined): string[] {
  if (!run) return [];
  const notes = run.skill_proposal?.mechanism_notes;
  const explicit = Array.isArray(notes) ? notes.map(gapText) : [];
  return [...new Set([...explicit, ...savedMechanismGaps(run).map(compilerNote)].filter(Boolean))];
}

function mechanismGapIssues(
  run: CombatDesignerGenerationRun, additional: Record<string, unknown>[],
): RepairDiagnostic[] {
  const grouped = new Map<string, Record<string, unknown>[]>();
  const seen = new Set<string>();
  for (const gap of [...savedMechanismGaps(run), ...additional]) {
    if (!asSafeObject(gap)) continue;
    const path = gapText(gap.field_path);
    const slot = skillSlotFromDiagnosticPath(path);
    const primitive = gapText(gap.missing_primitive);
    const feature = gapText(gap.feature_id);
    const text = gapText(gap.unrepresented_part) || gapText(gap.intent) || gapText(gap.description);
    const id = gapText(gap.gap_id);
    // The repair workspace can echo only IDs and paths. Prefer the full
    // proposal above, including its classification as an authoring note.
    const key = JSON.stringify([id || [text, primitive], path, feature]);
    if (seen.has(key)) continue;
    seen.add(key);
    if (compilerNote(gap)) continue;
    // A catch-all primitive cannot prove two different limitations share a cause.
    const cause = primitive && primitive !== "UNMAPPED_AUTHORING_INTENT" ? primitive : text || id;
    const groupKey = JSON.stringify([slot ?? (path || id || text), feature, cause]);
    const items = grouped.get(groupKey) ?? [];
    items.push(gap);
    grouped.set(groupKey, items);
  }

  return [...grouped.values()].map((items, index) => {
    const first = items[0];
    const paths = [...new Set(items.map((item) => gapText(item.field_path)).filter(Boolean))];
    const location = paths.length ? targetForPath(paths[0], run) : null;
    const slot = location?.target.slot;
    const reason = gapText(first.unrepresented_part) || gapText(first.intent) || gapText(first.description);
    const label = reason.length > 32 ? reason.slice(0, 32) + "…" : reason;
    const explanations = items.map((item) => {
      const path = gapText(item.field_path);
      const intent = gapText(item.intent);
      const limitation = gapText(item.unrepresented_part) || gapText(item.description);
      const detail = intent && limitation && !intent.startsWith(limitation)
        ? `${intent}（${limitation}）` : intent || limitation;
      const address = path && slot ? targetForPath(path, run).location : path;
      return [address, detail].filter(Boolean).join(" · ");
    });
    const gapId = gapText(first.gap_id);
    return {
      id: `gap-${index}-${gapId}`,
      title: [slot && SLOT_LABELS[slot], label || "当前工作台还无法验证这项机制"].filter(Boolean).join(" · "),
      explanation: [...new Set(explanations)].filter(Boolean).join("；")
        || "这项机制目前超出确定性推演的支持范围；系统保留它，不会删除，也不会标成已验证。",
      possibleCause: "这是工作台的能力限制，不代表角色设计错误，也不代表技能应该被删除。",
      draftImpact: "这项机制保持未验证状态；不会自动删除技能或机制，也不会伪装成通过。",
      severity: "GAP",
      scope: "MECHANISM_GAP",
      target: location ? {...location.target, source: "task"} : {kind: "task", source: "task"},
      suggestedActions: ["保留原设计，查看暂时无法模拟的条件。重新生成技能不会增加模拟能力。"],
      repairEligibility: "NONE",
      repairStatus: "尚未验证 · 能力限制",
      autoRepairReason: "能力缺口不进入自动格式纠错。",
      technicalDetails: {
        gap_id: gapId, feature_id: first.feature_id ?? null, run_id: run.run_id,
        gap_ids: items.map((item) => gapText(item.gap_id)).filter(Boolean),
        field_path: paths[0] ?? null, field_paths: paths, missing_primitive: first.missing_primitive ?? null,
      },
    };
  });
}

function countSchemaOutliers(issues: RepairDiagnostic[]): boolean {
  if (issues.length < 5) return false;
  const eligible = issues.filter((issue) =>
    ["FIELD_REQUIRED", "FIELD_NOT_ALLOWED", "SCHEMA_RULE_NOT_CLASSIFIED"].includes(String(issue.technicalDetails.rule_code)),
  );
  if (eligible.length < 5) return false;
  const roots = new Set(eligible.map((issue) => {
    const path = String(issue.technicalDetails.field_path ?? "");
    return parseFieldPath(path).find((item): item is Extract<PathToken, {kind: "field"}> => item.kind === "field")?.value ?? "unknown";
  }));
  return roots.size >= 3 || eligible.length >= 8;
}

function draftDiagnostics(run: CombatDesignerGenerationRun, validation: CurrentDraftValidation | null): RepairDiagnostic[] {
  if (!validation) return [];
  const seenPaths = new Set<string>();
  return validation.issues.map((issue, index) => {
    const path = issue.field_path;
    const mapped = targetForPath(path, run);
    const target: DiagnosticTarget = {...mapped.target, source: "authoring"};
    const location = path === "core_concept" ? "核心玩法"
      : target.kind === "task" ? "草稿内容" : mapped.location;
    const label = CURRENT_DRAFT_RULE_LABELS[issue.rule_code] ?? "校验未通过";
    // Keep existing deep links for the first issue at a path. Additional
    // rules on the same field must remain individually selectable.
    const baseId = `current-draft-${validation.revision}-${path}`;
    const id = seenPaths.has(path) ? `${baseId}:${issue.rule_code}:${index}` : baseId;
    seenPaths.add(path);
    return {
      id, title: `${location} · ${label}`,
      explanation: presentCombatDiagnosticMessage(issue.message, issue.rule_code),
      possibleCause: "这项问题来自当前保存的草稿校验。生成任务的历史记录单独保留。",
      draftImpact: `当前草稿修订 ${validation.revision} 仍有此项未通过。保存修改后会重新校验。`,
      severity: "ERROR", scope: "CURRENT_DRAFT", target,
      suggestedActions: [`检查${location}`, "保存后查看最新校验结果"],
      repairEligibility: target.slot ? "MANUAL_AUTHORING" : "NONE",
      repairStatus: "当前草稿校验未通过",
      autoRepairReason: "查看问题和重新校验均不调用模型。",
      technicalDetails: {
        field_path: path, rule_code: issue.rule_code, response_contract: validation.contract,
        draft_revision: validation.revision, run_id: run.run_id,
      },
    };
  });
}

export function buildRepairCenterModel(
  run: CombatDesignerGenerationRun,
  capabilityGaps: Array<Record<string, unknown>> = [],
  currentDraftValidation: CurrentDraftValidation | null = null,
): RepairCenterModel {
  const error = run.error;
  const gaps = mechanismGapIssues(run, capabilityGaps);
  const draftIssues = draftDiagnostics(run, currentDraftValidation);
  if (!error) return {issues: [...draftIssues, ...gaps], groups: [], history: [], hasSystemFailure: false};

  const systemFailure = isSystemFailure(run);
  const details = error.details;
  const rawFieldErrors = Array.isArray(details.field_errors)
    ? details.field_errors.map(asSafeObject).filter((item): item is Record<string, unknown> => item !== null)
    : [];
  const summary = run.failure_summary;
  // The server rechecks older artifacts without rewriting their original error.
  // A legacy state-table failure can have spurious references in that raw error.
  const recovery = skillOfflineRecovery(run);
  const checkedIntent = run.current_stage === "skill_mechanics"
    && details.response_contract === "combat_skillkit_mechanic_intent_ir_v1" && Boolean(summary);
  const correctionFields = checkedIntent ? summary?.repair?.remaining_issues ?? [] : [];
  const summaryFields = correctionFields.length ? correctionFields : summary?.affected_fields ?? [];
  let fieldErrors = checkedIntent || recovery ? [] : rawFieldErrors;
  if (!fieldErrors.length && summaryFields.length && !recovery) {
    fieldErrors = summaryFields.map((field) => ({...field}));
  }
  if (!fieldErrors.length && !checkedIntent && !recovery && Array.isArray(details.field_paths)) {
    fieldErrors = details.field_paths.filter((path): path is string => typeof path === "string")
      .map((field_path) => ({field_path, error_type: "validation_error", rule_code: "SCHEMA_RULE_NOT_CLASSIFIED"}));
  }
  const autoRepair = autoRepairStatus(run);
  const repairReason = summary?.repair?.text || autoRepair.reason;
  const nextAction = summary?.next_action?.text;
  const failedStageWasRevalidated = Boolean(error.stage && run.stage_status[error.stage] === "SUCCEEDED");
  const hasCurrentDraftValidation = currentDraftValidation?.contract === "combat_authoring_draft_v1"
    && Number.isInteger(currentDraftValidation.revision);
  const issues: RepairDiagnostic[] = fieldErrors.map((field, index) => {
    const path = typeof field.field_path === "string" ? field.field_path : "";
    const location = targetForPath(path, run);
    const ruleCode = typeof field.rule_code === "string" ? field.rule_code : null;
    const unsupportedStageBContract = run.current_stage === "skill_mechanics" && stageBRepairSource(run) === "task";
    const summaryField = summaryFields.find((item) => item.field_path === path && item.rule_code === ruleCode);
    // A mechanism error can be explained even if the legacy Stage B editor cannot open it.
    const readOnlyMechanic = !systemFailure && (
      (checkedIntent && Boolean(summaryField)) || ruleCode === "JSON_DUPLICATE_KEY"
      || (unsupportedStageBContract && (ruleCode === "ACTION_TIMING_OR_RUNTIME_GAP_REQUIRED"
        || ruleCode === "FREE_ACTIVATION_CONFLICT"))
    );
    let explanation = ruleExplanation(ruleCode, path, location.location);
    if (checkedIntent && summaryField && !systemFailure) {
      explanation = {
        title: (correctionFields.length ? "自动纠错稿 · " : "初稿 · ") + summaryField.label,
        explanation: summaryField.reason,
        cause: repairReason,
      };
    } else if (unsupportedStageBContract && !readOnlyMechanic) {
      explanation = {
        title: "当前响应契约没有可用的修复入口",
        explanation: "此失败响应与现有离线修复工作区的契约不匹配。系统保留了原始响应和当前草稿，不要求你填写内部字段。",
        cause: "当前阶段返回的响应契约没有对应的安全修复路径；需要检查生成契约与修复工作区的版本路由。",
      };
    }
    const repairStatus = typeof field.automatic_repair === "string"
      ? field.automatic_repair === "ATTEMPTED_FAILED" ? "自动纠错已尝试但未通过" : field.automatic_repair === "NOT_ATTEMPTED" ? "自动纠错未执行" : field.automatic_repair
      : autoRepair.status;
    const isSystemTarget = !readOnlyMechanic && (systemFailure || unsupportedStageBContract || location.target.kind === "task" || location.target.source === "task");
    const currentDraftIsCurrent = hasCurrentDraftValidation && !isSystemTarget;
    const isHistorical = failedStageWasRevalidated || currentDraftIsCurrent;
    const editable = !readOnlyMechanic && !isSystemTarget;
    const canEditStageB = editable && location.target.source === "stage_b" && Boolean(location.target.slot);
    const canEditAuthoring = editable && location.target.source === "authoring" && Boolean(location.target.slot);
    const canEditStageC = editable && location.target.source === "stage_c" && ["number", "constellation"].includes(location.target.kind);
    const isGrowthAnchorIssue = (
      typeof ruleCode === "string" && ruleCode.startsWith("GROWTH_ANCHOR")
    ) || path.startsWith("growth_curve_overrides[") && path.includes(".anchors");
    const canRequestAi = !isSystemTarget && Boolean(location.target.slot)
      && ["stage_b", "authoring"].includes(location.target.source)
      && location.target.kind !== "condition";
    return {
      id: `field-${index}-${path || "unknown"}`,
      title: explanation.title,
      explanation: readOnlyMechanic && summaryField?.reason ? summaryField.reason : explanation.explanation,
      possibleCause: explanation.cause,
      draftImpact: currentDraftIsCurrent
        ? currentDraftValidation.status === "PASSED"
          ? `当前 Authoring Draft 修订 ${currentDraftValidation.revision} 已通过 combat_authoring_draft_v1 校验；此条生成提案失败保留为历史，不能据此认定旧 Stage B 记录成功。`
          : `当前 Authoring Draft 修订 ${currentDraftValidation.revision} 未通过校验；请查看“当前草稿校验”的剩余字段。此条生成提案失败仍作为历史保留。`
        : failedStageWasRevalidated
          ? "该阶段已由后续修复副本通过严格结构校验；此条原始字段诊断仅保留为历史记录。机制执行与 GAP 状态仍需单独判断。"
        : "这是最近一次生成提案的诊断，不代表当前已保存的技能草稿校验失败。失败提案未覆盖原有草稿。",
      severity: isHistorical ? "INFO" : "ERROR",
      scope: isSystemTarget ? "SYSTEM" : isHistorical ? "REPAIR_HISTORY" : "FAILED_PROPOSAL",
      target: readOnlyMechanic ? {...location.target, source: "task"} : location.target,
      suggestedActions: isHistorical
        ? ["查看当前草稿校验结果", "在任务历史中保留原生成失败记录"]
        : readOnlyMechanic
        ? [nextAction || "查看失败诊断中的处理建议，原草稿可继续编辑。"]
        : isSystemTarget
        ? ["打开任务技术诊断", "保留原有草稿并检查系统路由"]
        : canEditStageB
          ? ["定位到对应技能或动作", "查看离线修复建议", "使用可视化编辑后重新校验"]
          : canEditAuthoring
            ? ["定位到创作草稿中的对应技能", "按现有设计修改可编辑内容", "保存后重新读取并检查草稿"]
          : canEditStageC
            ? isGrowthAnchorIssue
              ? ["打开对应自定义成长曲线", "补齐等级 6、12、15 锚点或删除重复项", "保存后重新运行严格结构校验"]
              : ["定位到对应数值或命座", "查看修复差异", "重新运行严格结构校验"]
            : ["查看定位信息", "保留原有草稿", "查看安全技术详情"],
      repairEligibility: isSystemTarget
        ? "SYSTEM_ONLY"
        : isHistorical
          ? "NONE"
        : canEditStageB
          ? "MANUAL_STAGE_B"
          : canEditAuthoring
            ? "MANUAL_AUTHORING"
            : canEditStageC
              ? "MANUAL_STAGE_C"
              : "NONE",
      repairStatus: currentDraftIsCurrent
        ? currentDraftValidation.status === "PASSED" ? "当前草稿已通过 · 原生成失败为历史" : "原生成失败为历史 · 当前草稿仍有问题"
        : failedStageWasRevalidated ? "已通过后续严格结构复核 · 原诊断保留历史" : repairStatus,
      autoRepairReason: repairReason,
      technicalDetails: {
        field_path: path || null,
        error_type: field.error_type ?? null,
        rule_code: ruleCode,
        expected_type: field.expected_type ?? null,
        actual_type: field.actual_type ?? null,
        validation_rule_id: field.validation_rule_id ?? null,
        response_contract: details.response_contract ?? null,
        run_id: run.run_id,
      },
    };
  });

  if (fieldErrors.length === 0 && !recovery) {
    const isDuplicate = error.reason_code === "JSON_DUPLICATE_KEY" || details.reason_code === "JSON_DUPLICATE_KEY";
    const diagnosis = !systemFailure && (summary?.reason || isDuplicate) ? skillRunErrorText(run) : null;
    const systemTitle = systemFailure ? "系统处理或校验路由发生故障" : "任务未能完成";
    const currentDraftIsHistorical = hasCurrentDraftValidation && !systemFailure;
    issues.push({
      id: `run-${run.run_id}`,
      title: isDuplicate && !systemFailure ? "模型返回了重复字段" : systemTitle,
      explanation: systemFailure
        ? "这条诊断指向系统运行或契约路由，不是某项技能内容缺失。请不要通过手工填写技术字段来绕过。"
        : diagnosis || "任务没有保存可定位到业务字段的诊断。系统不会虚构具体技能原因。",
      possibleCause: systemFailure
        ? "系统已记录内部运行或路由故障；具体根因需要开发者依据安全技术详情确认。"
        : diagnosis ? repairReason : "现有信息不足以确认原因。",
      draftImpact: currentDraftIsHistorical
        ? `当前 Authoring Draft 修订 ${currentDraftValidation.revision} 具有独立校验结果；本次任务失败仍作为历史记录保留。`
        : "当前失败属于最近一次生成任务；现有已保存草稿没有因此被覆盖。",
      severity: currentDraftIsHistorical ? "INFO" : "ERROR",
      scope: systemFailure ? "SYSTEM" : currentDraftIsHistorical ? "REPAIR_HISTORY" : "FAILED_PROPOSAL",
      target: {kind: "task", source: "task"},
      suggestedActions: currentDraftIsHistorical
        ? ["查看当前草稿校验结果", "保留历史任务审计"]
        : diagnosis ? [nextAction || "查看失败诊断，保留当前草稿。"]
        : ["打开任务技术诊断", "保留当前草稿", "由系统侧检查路由和校验契约"],
      repairEligibility: systemFailure ? "SYSTEM_ONLY" : currentDraftIsHistorical ? "NONE" : "SYSTEM_ONLY",
      repairStatus: "没有可安全执行的字段修复",
      autoRepairReason: repairReason,
      technicalDetails: {
        error_code: error.code,
        reason_code: error.reason_code,
        stage: error.stage,
        response_contract: details.response_contract ?? null,
        run_id: run.run_id,
      },
    });
  }

  const groups: RepairDiagnosticGroup[] = [];
  const groupableIssues = issues.filter((issue) => !["REPAIR_HISTORY", "MECHANISM_GAP"].includes(issue.scope));
  if (countSchemaOutliers(groupableIssues)) {
    groups.push({
      id: "suspected-contract-mismatch",
      title: "疑似生成数据结构不匹配",
      summary: `关联 ${groupableIssues.length} 条字段异常。系统保留了全部字段诊断，可逐项展开查看。`,
      possibleCause: "可能是 AI 输出了其他阶段的数据，也可能是调用阶段与响应校验契约不匹配。当前证据不足以确认根因，优先由系统检查实际调用阶段和响应契约。",
      issueIds: groupableIssues.map((item) => item.id),
    });
  } else {
    const targets = new Map<string, RepairDiagnostic[]>();
    for (const issue of groupableIssues) {
      const key = issue.target.slot
        ? `${issue.target.slot}:${issue.target.index ?? ""}`
        : issue.target.kind === "task" ? "task" : issue.target.kind;
      targets.set(key, [...(targets.get(key) ?? []), issue]);
    }
    if (issues.length > 1) {
      for (const [key, grouped] of targets) {
        if (grouped.length < 2) continue;
        const first = grouped[0];
        groups.push({
          id: `target-${key}`,
          title: first.target.slot ? `${SLOT_LABELS[first.target.slot]}相关问题` : "关联问题",
          summary: `合并查看 ${grouped.length} 条相关字段异常；每条原始诊断仍可展开。`,
          possibleCause: "这些异常指向同一技能或动作，但是否由共同原因引起尚未确认。",
          issueIds: grouped.map((item) => item.id),
        });
      }
    }
  }

  // A missing field on the editable draft is not evidence of a malformed
  // model response. Group only the generation diagnostics above.
  issues.push(...draftIssues, ...gaps);

  const auditHistory = run.audits
    .filter((audit) => ["AI_REPAIR", "USER_SKILL_PROPOSAL", "USER_SKILL_REPAIR", "USER_NUMERIC_PROPOSAL"].includes(String(audit.attempt_kind)))
    .map((audit, index) => {
      const rawSlot = audit.target_slot;
      const slot = typeof rawSlot === "string" && rawSlot in SLOT_LABELS ? rawSlot as CombatSkillSlotV2 : null;
      const target = slot
        ? SLOT_LABELS[slot]
        : typeof audit.target_authoring_id === "string"
          ? `数值 ${audit.target_authoring_id}`
          : typeof audit.target_constellation_id === "string"
            ? `${audit.target_constellation_id} 命座`
            : "数值与六命座";
      const outcome = String(audit.outcome ?? audit.attempt_state ?? "UNKNOWN");
      const applied = audit.proposal_applied === true;
      const title = audit.attempt_kind === "AI_REPAIR"
        ? "自动纠错"
        : audit.attempt_kind === "USER_NUMERIC_PROPOSAL"
          ? `${target}提案`
          : `${target}局部建议`;
      const statusLabel = applied
        ? `已接受并保存 · r${String(audit.applied_draft_revision ?? "?")}`
        : outcome === "SUCCEEDED"
          ? "已生成 · 尚未保存"
          : outcome === "FAILED"
            ? "未通过"
            : "结果未知";
      return {
        id: `audit-${index}-${String(audit.attempt_id ?? "repair")}`,
        title,
        explanation: applied
          ? `该提案已保存到草稿修订 ${String(audit.applied_draft_revision ?? "未知")}；原生成任务状态保持不变。`
          : outcome === "SUCCEEDED"
            ? "Provider 返回了通过对应创作契约的提案；当前草稿尚未记录它已被接受。旧记录若没有提案正文，不会自动再次调用。"
            : outcome === "FAILED"
              ? "本次提案未通过对应校验；已保存的草稿内容保持不变。"
              : "本次调用结果未知；系统没有将它标记为成功或自动再次执行。",
        possibleCause: "这是任务历史记录，不会作为当前草稿的待修复问题。",
        draftImpact: applied
          ? `提案已应用到修订 ${String(audit.applied_draft_revision ?? "未知")}。`
          : "历史记录不会覆盖当前草稿；当前状态以最新草稿校验为准。",
        severity: "INFO" as const,
        scope: "REPAIR_HISTORY" as const,
        target: {kind: "task" as const, source: "task" as const},
        suggestedActions: ["查看该次调用的状态和用量审计"],
        repairEligibility: "NONE" as const,
        repairStatus: statusLabel,
        autoRepairReason: "历史记录。",
        technicalDetails: {
          stage: audit.stage ?? null,
          attempt_kind: audit.attempt_kind ?? null,
          outcome: audit.outcome ?? null,
          provider_call_status: audit.provider_call_status ?? null,
          usage: audit.usage ?? null,
        },
      };
    });

  const fieldHistory = issues.filter((issue) => issue.scope === "REPAIR_HISTORY");
  const history = [...fieldHistory, ...auditHistory];
  return {issues, groups, history, hasSystemFailure: systemFailure};
}

export function describeDiagnosticPath(path: string, run: CombatDesignerGenerationRun): string {
  return targetForPath(path, run).location;
}

export function issueSection(issue: RepairDiagnostic): RepairCenterSection {
  if (issue.scope === "MECHANISM_GAP") return "gaps";
  if (issue.scope === "REPAIR_HISTORY") return "history";
  return issue.repairStatus.includes("已尝试并通过阶段校验") || issue.repairStatus === "SUCCEEDED" || issue.repairStatus === "IN_PROGRESS"
    ? "automatic"
    : "open";
}

export function skillLabel(slot: CombatSkillSlotV2): string {
  return SLOT_LABELS[slot];
}
