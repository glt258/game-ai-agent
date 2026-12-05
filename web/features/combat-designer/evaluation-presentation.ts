import type {CombatSkillSlotV2} from "../../lib/api/types";
import {SKILL_SLOT_LABELS} from "./combat-labels";

export type EvaluationFinding = {
  code: string;
  field_path: string;
  blocking: boolean;
  message: string;
  suggestion: string;
  approval_only?: boolean;
};

export type EvaluationFindingPresentation = {
  title: string;
  explanation: string;
  action: string;
  impact: string;
  category: "设计问题" | "验证证据" | "能力限制" | "建议确认" | "数据格式" | "诊断信息";
};

export type EvaluationEditTarget = {
  label: string;
  panel: "kit" | "skills" | "growth";
  slot?: CombatSkillSlotV2;
  diagnosticPath: string;
};

const SLOT_LABELS = SKILL_SLOT_LABELS;

type DiagnosticCopy = {
  title: string;
  explanation: string;
  action: string;
  category?: EvaluationFindingPresentation["category"];
};

// Only map codes whose meaning is fixed by the evaluator contract. Unknown
// codes fall through to a neutral, non-committal explanation so a new backend
// diagnostic cannot be presented as a proven design defect.
const CODE_COPY: Record<string, DiagnosticCopy> = {
  IDENTITY_ELEMENT_UNRESOLVED: {
    title: "角色属性还没有确定",
    explanation: "正式属性会影响技能反应和展示；当前草稿仍把属性留作未确定。",
    action: "从正式属性列表中选择属性，保存后重新检查。",
  },
  IDENTITY_PROFESSION_UNRESOLVED: {
    title: "战斗职业还没有确定",
    explanation: "系统无法把当前职业归入正式六职业分类，因此不能完成角色结构审核。",
    action: "核对正式职业后选择强袭、破势、触媒、协击、增幅或防护。",
  },
  IDENTITY_ROLE_COLLAPSED: {
    title: "队伍职责和战斗职业混用了",
    explanation: "当前值让系统无法区分角色在队伍中的职责与它的战斗职业。",
    action: "把战斗职业与主 C／副 C／辅助等队伍职责分开填写。",
  },
  CONSTELLATION_COUNT: {
    title: "六命座还没有补齐",
    explanation: "当前命座记录没有覆盖 C1–C6，系统无法完成完整角色审核。",
    action: "补齐六个命座；未确认效果请标记为待审核，不要编造。",
  },
  REQUIRED_SKILL_UNRESOLVED: {
    title: "有必备技能还没有形成可审核设计",
    explanation: "必备技能仍是未完成状态，系统无法按当前规则继续检查整套技能。",
    action: "补齐技能名称和最小可执行规则，保存后重新检查。",
  },
  OPTIONAL_R_UNRESOLVED: {
    title: "可选 R 技能的状态还没有明确",
    explanation: "系统无法判断角色是设计了 R 技能，还是明确没有 R 技能。",
    action: "完成 R 设计，或明确标记为无 R 技能后重新检查。",
  },
  RESOURCE_AMOUNT_INVALID: {
    title: "资源收支数值不合法",
    explanation: "资源数量必须是非负数值；当前值无法判断是消耗还是获取。",
    action: "分别记录消耗与获取，填写非负数值后重新检查。",
  },
  RESOURCE_RULE_AMOUNT_INVALID: {
    title: "技能资源规则数量不合法",
    explanation: "技能的资源获取或消耗数量必须是非负数值，当前规则无法通过校验。",
    action: "明确这是获取还是消耗，并填写合法数量。",
  },
  RESOURCE_CAP_MISSING: {
    title: "可累积资源没有设置上限",
    explanation: "资源可以累积但没有容量上限，系统无法判断它会不会无限增长。",
    action: "填写容量上限，或明确写出这项资源不可累积。",
  },
  STATE_EXPIRY_MISSING: {
    title: "状态没有明确的结束条件",
    explanation: "系统不知道这个状态会持续多久、何时结束，因此无法可靠推演战斗过程。",
    action: "设置持续时间，或填写可以观察到的结束事件。",
  },
  SKILL_STATE_EXPIRY_MISSING: {
    title: "技能状态没有明确的结束条件",
    explanation: "技能创建或刷新的状态缺少持续时间或终止事件，战斗推演无法判断它何时失效。",
    action: "填写持续时间或终止事件后重新检查。",
  },
  EFFECT_ID_DUPLICATE: {
    title: "两个效果使用了同一个标识",
    explanation: "效果标识必须唯一；重复会让系统无法区分两次独立结算。",
    action: "为每个独立结算效果分配稳定且唯一的 ID。",
  },
  EVENT_SOURCE_INCOMPLETE: {
    title: "效果缺少来源信息",
    explanation: "系统无法确认效果由谁产生、来自哪个技能，因而不能可靠结算。",
    action: "补齐来源角色、来源技能和触发动作；不要用猜测补全。",
  },
  INFINITE_TRIGGER_RISK: {
    title: "效果可能反复触发自身",
    explanation: "当前效果可能进入循环触发，而且没有按单次动作去重。",
    action: "限制触发链，并按单次动作去重后重新检查。",
  },
  EXTREME_VALUE_REVIEW: {
    title: "数值超过常规范围，需要人工确认",
    explanation: "当前倍率高于常规检查阈值；这不一定错误，但需要确认单位和叠加方式。",
    action: "核对单位、成长层级和是否重复叠加。",
  },
  LEVEL_SCALING_INCOMPLETE: {
    title: "技能等级成长没有覆盖 1–15 级",
    explanation: "当前倍率表没有覆盖全部有效技能等级，系统无法完成成长校验。",
    action: "补齐等级表；三命加级后按 15 级封顶。",
  },
  C3_FIXED_LEVEL_RULE_MISSING: {
    title: "C3 的固定技能等级规则缺失",
    explanation: "C3 固定提供技能等级提升；当前结构没有保留这项规则。",
    action: "恢复 C3 的固定技能等级规则，不要用自由文本替代。",
  },
  C3_FIXED_EFFECT_MISMATCH: {
    title: "C3 效果与固定规则不一致",
    explanation: "C3 的效果由程序按固定规则组装；当前文本可能覆盖了程序生成的效果。",
    action: "保留命座名称，按程序生成的固定效果修正说明。",
  },
  SKILL_LEVEL_RULE_OUTSIDE_C3: {
    title: "技能等级提升规则放错了命座",
    explanation: "技能等级提升固定属于 C3；当前命座不能承载这项规则。",
    action: "将技能等级提升移回 C3，其他命座不要保留该规则。",
  },
  CANON_SOURCE_STALE: {
    title: "正式角色资料已经更新",
    explanation: "当前草稿基于较旧的正式角色资料；继续写回可能覆盖新内容。",
    action: "重新载入正式角色，并把草稿修改迁移到最新版本。",
    category: "建议确认",
  },
  CANON_IDENTITY_MISMATCH: {
    title: "草稿身份与正式设定不一致",
    explanation: "正式 Canon 已经确定了这项战斗身份，当前草稿使用了不同的值。",
    action: "保留 Canon 已确定的身份；未确定字段可以继续作为待审核设计。",
    category: "建议确认",
  },
  CANON_IDENTITY_UNRESOLVED: {
    title: "正式设定还没有确认这项身份",
    explanation: "这不等于草稿错误；只是当前候选值还不能当作正式设定使用。",
    action: "保留为待审核草稿，确认后再写入 Canon。",
    category: "建议确认",
  },
  CANON_NOT_LINKED: {
    title: "这是尚未建立正式 Canon 的新角色",
    explanation: "当前作品仍是工作台草稿，没有对应的正式 Canon 角色记录。",
    action: "保持为草稿；正式建档需要独立的人工流程。",
    category: "建议确认",
  },
};

const SCHEMA_CODES = new Set([
  "SCHEMA_VALIDATION_FAILED",
  "STAGE_RESPONSE_SCHEMA_INVALID",
  "COMBAT_SKILLKIT_SKILL_IR_INVALID",
  "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
  "COMBAT_AUTHORING_DRAFT_INVALID",
  "IR_INVALID",
  "TYPE_MISMATCH",
]);

const REVISION_CODES = new Set([
  "REVISION_CONFLICT",
  "COMBAT_SKILLKIT_CONFLICT",
  "COMBAT_SKILLKIT_DRAFT_CONFLICT",
]);

const EDITABLE_SKILL_FIELDS = new Set([
  "status",
  "name",
  "input_type",
  "cooldown_seconds",
  "charges",
  "base_level",
  "description",
  "conditions",
  "target",
  "effects",
  "resource_rules",
  "state_transitions",
  "level_scaling",
]);

export function presentEvaluationFinding(finding: EvaluationFinding): EvaluationFindingPresentation {
  if (finding.code === "MECHANISM_VERIFICATION_REQUIRED") {
    return {
      title: "机制还没有通过当前场景验证",
      explanation: "技能结构可以检查，但还没有与当前版本匹配的完整场景证据。这说明证据不足，不表示技能设计一定错误。",
      action: "前往配队推演，录入预期行为并运行确定性推演；保存草稿后重新检查。",
      impact: "草稿可以保存。此检查不能替代创作定稿审核或 Runtime 验证；正式写回仍需要匹配当前版本的验证证据。",
      category: "验证证据",
    };
  }

  if (finding.code === "MECHANIC_CAPABILITY_GAP") {
    return {
      title: "战斗执行能力还没有覆盖这项机制",
      explanation: "这项能力目前超出本工作台确定性推演的支持范围。它是工具能力限制，不一定是用户设计错误。",
      action: "查看技术详情中的缺口位置；目前没有安全的字段级修复入口。",
      impact: "草稿可以保存。该缺口不能作为机制已验证的证据，也不能据此宣称 Runtime 已通过。",
      category: "能力限制",
    };
  }

  const category = finding.approval_only
    ? "建议确认"
    : finding.blocking ? "设计问题" : "建议确认";
  const impact = finding.blocking
    ? "草稿仍可保存；当前 SkillKit 审核或写回会被此项阻止。Authoring Draft 创作定稿由独立的完整性审核决定。"
    : "草稿可以保存；此项不会单独阻止当前审核。Authoring Draft 创作定稿和 Runtime 验收仍由各自流程决定。";

  const copy = codeCopy(finding.code)
    ?? pathCopy(finding.field_path)
    ?? unknownCopy(finding.blocking, Boolean(finding.approval_only));

  return {
    title: copy.title,
    explanation: copy.explanation,
    action: copy.action,
    impact,
    category: copy.category ?? category,
  };
}

function codeCopy(code: string): DiagnosticCopy | null {
  if (SCHEMA_CODES.has(code)) {
    return {
      title: "技能数据格式校验未通过",
      explanation: "系统收到的技能数据不符合当前结构要求，不能保存为可审核技能。这是数据格式问题，不代表玩法创意质量有问题。",
      action: "打开技术详情查看字段位置，按字段要求修正；如果来自 AI 生成，可重新生成该部分。",
      category: "数据格式",
    };
  }
  if (REVISION_CODES.has(code)) {
    return {
      title: "当前作品已被其他修改更新",
      explanation: "你看到的作品不是最新修订；系统没有覆盖新内容，也没有应用这次操作。",
      action: "重新读取最新修订后再操作；需要保留的本地内容请先另存或复制。",
      category: "建议确认",
    };
  }
  return CODE_COPY[code] ?? null;
}

function pathCopy(fieldPath: string): DiagnosticCopy | null {
  if (/(^|\.)resource_(gain|spend)(\.|\[|$)/.test(fieldPath)) {
    return {
      title: "资源收支说明需要补充",
      explanation: "问题位于资源获取或消耗字段；系统需要明确资源类型和数量才能继续验证。",
      action: "检查资源收支字段，选择已定义资源并填写合法数量。",
    };
  }
  if (/(^|\.)states(\.|\[|$)|(^|\.)state_transitions(\.|\[|$)/.test(fieldPath)) {
    return {
      title: "状态持续与结束规则需要补充",
      explanation: "问题位于状态或状态变化字段；系统需要知道状态何时创建、刷新或结束。",
      action: "检查持续时间或结束事件，保存后重新检查。",
    };
  }
  return null;
}

function unknownCopy(blocking: boolean, approvalOnly: boolean): DiagnosticCopy {
  return {
    title: approvalOnly ? "这项检查需要人工确认" : blocking ? "这项检查没有通过" : "这项检查需要留意",
    explanation: "系统发现了需要关注的问题，但当前诊断没有提供足够信息把它归入具体设计原因。",
    action: "打开技术详情查看原始错误代码和字段位置，再修改对应内容并重新检查。",
    category: "诊断信息",
  };
}

export function mechanismStatusLabel(status: unknown): string {
  switch (status) {
    case "MECHANISM_VERIFIED": return "已在声明场景中观察到预期行为";
    case "STRUCTURAL_ONLY": return "结构可检查，尚无完整推演证据";
    case "STRUCTURED_NOT_EXECUTABLE": return "技能结构已生成，但尚无可执行的机制规则";
    case "EXECUTED_NO_EFFECT": return "推演已运行，但没有观察到机制效果";
    case "NOT_RUN": return "尚未运行机制推演";
    case "EXECUTION_FAILED": return "机制推演没有完成";
    case "GAP": return "当前工作台还无法验证这项机制";
    case "EXECUTABLE_WITH_GAPS": return "机制推演存在能力缺口，不能视为通过";
    case "MECHANISM_VERIFICATION_REQUIRED": return "等待场景验证";
    default: return "状态未知，不能视为通过";
  }
}

export function evaluationEditTarget(fieldPath: string): EvaluationEditTarget | null {
  const skillMatch = /^skills\.(basic_attack|passive|e|q|support|r)(?:\.([A-Za-z_][A-Za-z0-9_-]*))?/.exec(fieldPath);
  if (skillMatch) {
    const slot = skillMatch[1] as CombatSkillSlotV2;
    const field = skillMatch[2] ?? "status";
    if (!EDITABLE_SKILL_FIELDS.has(field)) return null;

    const diagnosticPath = field === "level_scaling"
      ? `skills.${slot}.level_scaling`
      : `skills.${slot}.${field}`;
    const modeMatch = field === "modes" ? /^skills\.[^.]+\.modes\.([^.[]+)/.exec(fieldPath) : null;
    if (field === "modes" && !modeMatch) return null;
    const targetPath = modeMatch ? `skills.${slot}.modes.${modeMatch[1]}` : diagnosticPath;
    return {
      label: `${SLOT_LABELS[slot]} · ${skillFieldLabel(field)}`,
      panel: field === "level_scaling" ? "growth" : "skills",
      slot,
      diagnosticPath: targetPath,
    };
  }

  const constellationMatch = /^constellations\.(C[1-6])\.(name|effect)/.exec(fieldPath);
  if (constellationMatch) {
    const field = constellationMatch[2];
    return {
      label: `${constellationMatch[1]} 命座 · ${field === "name" ? "名称" : "效果说明"}`,
      panel: "growth",
      diagnosticPath: `constellations.${constellationMatch[1]}.${field}`,
    };
  }

  const identityMatch = /^combat_identity\.(element|combat_profession|team_role)$/.exec(fieldPath);
  if (identityMatch) {
    const labels: Record<string, string> = {
      element: "角色属性",
      combat_profession: "战斗职业",
      team_role: "队伍职责",
    };
    return {
      label: labels[identityMatch[1]],
      panel: "kit",
      diagnosticPath: `combat_identity.${identityMatch[1]}`,
    };
  }

  return null;
}

function skillFieldLabel(field: string): string {
  const labels: Record<string, string> = {
    status: "状态",
    name: "技能名称",
    input_type: "输入类型",
    cooldown_seconds: "冷却时间",
    charges: "充能次数",
    base_level: "基础等级",
    description: "设计描述",
    conditions: "触发条件",
    target: "目标选择",
    effects: "效果",
    resource_rules: "资源收支",
    state_transitions: "状态变化",
    modes: "技能模式参数",
    level_scaling: "等级成长",
  };
  return labels[field] ?? "技能字段";
}
