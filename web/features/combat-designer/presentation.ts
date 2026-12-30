import type {CombatSkillKitV2, CombatSkillSlotV2, CombatSkillV2} from "../../lib/api/types";

export type ActionPresentation = {
  title: string;
  facts: string[];
  hasUntranslatedMechanics: boolean;
  technicalText: string;
};

export type TextDiffPart = {
  kind: "same" | "removed" | "added";
  text: string;
};

export type NumericPresentationEntry = {
  authoring_id: string;
  label: string;
  value: string;
  unit: string;
  target_id?: string | null;
  level_12: string | null;
  level_15: string | null;
  level_values: string[];
};

export type NumericGroupId = "basic_attack" | "passive" | "e" | "q" | "support" | "r" | `C${1 | 2 | 3 | 4 | 5 | 6}` | "other";

export type NumericPresentationGroup = {
  id: NumericGroupId;
  label: string;
  values: NumericPresentationEntry[];
};

export type NumericUnitPresentation = {
  label: string;
  hasUntranslatedMechanics: boolean;
  technicalText: string;
};

export type ActionListChange = {
  kind: "unchanged" | "changed" | "removed" | "added";
  before?: string;
  after?: string;
  index: number;
};

export type NumericLevelChange = {level: number; before: string; after: string};

const ACTION_KIND_LABELS: Record<string, string> = {
  damage: "造成伤害",
  resource_gain: "获得资源",
  resource_spend: "消耗资源",
  state_apply: "施加状态",
  state_consume: "消耗状态",
  trigger: "触发效果",
};

const EVENT_LABELS: Record<string, string> = {
  combat_start: "进入战斗时",
  second_hit: "E 二段实际命中时",
  direct_hit: "直接命中时",
  skill_hit: "技能命中时",
  on_use: "施放时",
  support_entry: "支援切入时",
  on_crystal_break: "触发晶裂时",
  second_beat: "第二拍时",
  create_after_direct_hit: "直接命中后生成",
  consume_on_direct_hit: "直接命中时消耗",
  frost_momentum: "凝霜动势",
  // Machine events emitted by the canonical SkillKit serializer
  // (src/character_intelligence/combat_skillkit_creative_ir.py _MACHINE_EVENT_IDS);
  // wording reused from STRUCTURED_EVENT_LABELS in CombatDesigner.tsx.
  legal_support_switch: "合法支援切入时",
  state_consumed: "状态被消耗时",
  next_actor_legal_direct_hit: "下一位行动者合法命中时",
  target_invalidated: "目标失效时",
  axis_first_beat_bonus: "Q 首拍加成时",
  axis_second_beat_bonus: "Q 二拍加成时",
  // Serializer sentinel for an action with no bound machine event
  // (combat_skillkit_creative_ir.py: event=machine_event or "proposal_only",
  // execution_status DESIGN_INTENT_ONLY). Not an unreadable enum.
  proposal_only: "仅设计意图（未绑定执行事件）",
};

const TARGET_LABELS: Record<string, string> = {
  enemy: "敌人",
  selected_enemy: "当前目标",
  all_enemies: "所有敌人",
  self: "角色自身",
  team: "全队",
  ally: "队友",
  next_ally: "下一位队友",
  partner: "协同角色",
};

// Known operations are exactly STRUCTURED_ACTION_OPTIONS in CombatDesigner.tsx
// plus the serializer aliases ("deal_damage" for damage, emitted by
// src/character_intelligence/combat_skillkit_creative_ir.py).
const OPERATION_LABELS: Record<string, string> = {
  damage: "造成伤害",
  deal_damage: "造成伤害",
  heal: "治疗",
  shield: "提供护盾",
  resource_gain: "获得资源",
  grant_resource: "获得资源",
  resource_spend: "消耗资源",
  state_apply: "施加状态",
  state_consume: "消耗状态",
  state_clear: "清除状态",
  team_followup: "触发队伍追击",
  interrupt: "打断意图",
  trigger: "触发效果",
  create: "生成",
  extend: "延长",
};

const UNIT_LABELS: Record<string, string> = {
  percent_atk: "按攻击力倍率",
  percent: "百分比",
  seconds: "秒",
  charges: "次充能",
  flat: "固定数值",
};

export type SkillComparisonSide = {
  state: "DEFINED" | "UNRESOLVED" | "NO_SKILL" | "MISSING";
  name: string | null;
  description: string;
  effectLines: string[];
  parameterLines: string[];
};

export type SkillSlotComparison = {
  slot: CombatSkillSlotV2;
  kind: "unchanged" | "changed" | "only_before" | "only_after";
  changedFields: string[];
  parameterChanges: Array<{label: string; before: string; after: string}>;
  before: SkillComparisonSide;
  after: SkillComparisonSide;
  technicalText: {before: string; after: string};
};

export type SkillKitComparison = {
  status: "COMPARABLE" | "CHARACTER_MISMATCH";
  characterName: string;
  designVersions: {before: string | null; after: string | null};
  slots: SkillSlotComparison[];
};

const COMPARISON_SLOT_IDS: CombatSkillSlotV2[] = ["basic_attack", "passive", "e", "q", "support", "r"];

/** Key-order-independent JSON so equal objects never compare as different. Array order is kept. */
function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().filter((key) => record[key] !== undefined)
      .map((key) => `${JSON.stringify(key)}:${stableJson(record[key])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

function comparisonParam(value: number | null, unit: string): string {
  if (value === null) return "未设置";
  return unit ? `${value} ${unit}` : String(value);
}

function comparisonSide(skill: CombatSkillV2 | undefined): SkillComparisonSide {
  if (!skill) return {state: "MISSING", name: null, description: "", effectLines: [], parameterLines: []};
  const defined = skill.status === "DEFINED";
  const effectLines = defined
    ? skill.effects.map((effect, index) => {
      const presentation = presentStructuredEffect(effect);
      return `${index + 1}. ${presentation.title}${presentation.facts.length ? `｜${presentation.facts.join("；")}` : ""}`
        + (presentation.hasUntranslatedMechanics ? "（机制说明不完整，见技术详情）" : "");
    })
    : [];
  const parameterLines: string[] = [];
  if (defined) {
    if (skill.cooldown_seconds !== null) parameterLines.push(`冷却 ${skill.cooldown_seconds} 秒`);
    if (skill.charges !== null) parameterLines.push(`充能 ${skill.charges}`);
    if (skill.effects.length) parameterLines.push(`技能效果 ${skill.effects.length} 项`);
    if (skill.resource_rules.length) parameterLines.push(`资源规则 ${skill.resource_rules.length} 项`);
    if (skill.state_transitions.length) parameterLines.push(`状态规则 ${skill.state_transitions.length} 项`);
    const modeCount = Object.keys(skill.modes ?? {}).length;
    if (modeCount) parameterLines.push(`技能模式 ${modeCount} 个`);
    if (skill.conditions.length) parameterLines.push(`触发条件 ${skill.conditions.length} 条`);
  }
  return {
    state: skill.status,
    name: skill.name,
    description: skill.description ?? "",
    effectLines,
    parameterLines,
  };
}

/**
 * Deterministic field comparison of one character's current kit against a
 * proposed kit. It reports facts only (which fields changed, which side has the
 * skill); it never claims a proposal is stronger or better to play.
 */
export function compareSkillKits(before: CombatSkillKitV2, after: CombatSkillKitV2): SkillKitComparison {
  const slots = COMPARISON_SLOT_IDS.map((slot): SkillSlotComparison => {
    const current = before.skills?.[slot];
    const proposed = after.skills?.[slot];
    const beforeSide = comparisonSide(current);
    const afterSide = comparisonSide(proposed);
    const bothDefined = current?.status === "DEFINED" && proposed?.status === "DEFINED";
    const changedFields: string[] = [];
    const parameterChanges: SkillSlotComparison["parameterChanges"] = [];
    if (bothDefined && current && proposed) {
      if ((current.name ?? "") !== (proposed.name ?? "")) changedFields.push("名称");
      if ((current.description ?? "") !== (proposed.description ?? "")) changedFields.push("说明");
      if (stableJson(current.effects) !== stableJson(proposed.effects)) changedFields.push("技能效果");
      if (stableJson([current.cooldown_seconds, current.charges, current.resource_rules, current.state_transitions, current.conditions, current.target, current.input_type])
        !== stableJson([proposed.cooldown_seconds, proposed.charges, proposed.resource_rules, proposed.state_transitions, proposed.conditions, proposed.target, proposed.input_type])) {
        changedFields.push("使用条件");
      }
      if (stableJson(current.modes ?? {}) !== stableJson(proposed.modes ?? {})) changedFields.push("技能模式");
      if (current.cooldown_seconds !== proposed.cooldown_seconds) {
        parameterChanges.push({label: "冷却", before: comparisonParam(current.cooldown_seconds, "秒"), after: comparisonParam(proposed.cooldown_seconds, "秒")});
      }
      if (current.charges !== proposed.charges) {
        parameterChanges.push({label: "充能", before: comparisonParam(current.charges, ""), after: comparisonParam(proposed.charges, "")});
      }
      const countChanges: Array<[string, number, number, string]> = [
        ["技能效果", current.effects.length, proposed.effects.length, "项"],
        ["资源规则", current.resource_rules.length, proposed.resource_rules.length, "项"],
        ["状态规则", current.state_transitions.length, proposed.state_transitions.length, "项"],
      ];
      for (const [label, beforeCount, afterCount, unit] of countChanges) {
        if (beforeCount !== afterCount) parameterChanges.push({label, before: `${beforeCount} ${unit}`, after: `${afterCount} ${unit}`});
      }
    }
    const kind: SkillSlotComparison["kind"] = bothDefined
      ? (changedFields.length ? "changed" : "unchanged")
      : beforeSide.state === "DEFINED" ? "only_before" : afterSide.state === "DEFINED" ? "only_after" : "unchanged";
    return {
      slot,
      kind,
      changedFields,
      parameterChanges,
      before: beforeSide,
      after: afterSide,
      technicalText: {before: stableJson(current ?? null), after: stableJson(proposed ?? null)},
    };
  });
  return {
    status: before.character_id === after.character_id ? "COMPARABLE" : "CHARACTER_MISMATCH",
    characterName: after.display_name || before.display_name,
    designVersions: {before: before.design_version ?? null, after: after.design_version ?? null},
    slots,
  };
}

export type SkillNamingReview = {
  code: "NAME_PLACEHOLDER" | "NAME_DUPLICATE" | "NAME_SERIES";
  title: string;
  message: string;
  suggestion: string;
};

const SKILL_NAME_PLACEHOLDERS = new Set(["todo", "tbd", "placeholder", "待命名", "未命名", "测试技能", "技能名称"]);

function normalizedSkillName(name: string): string {
  return name.normalize("NFKC").replace(/\s+/g, " ").trim().toLocaleLowerCase();
}

/** First and last two-character fragment; single-character overlap is too weak to report. */
function skillNameEdgeFragments(name: string): string[] {
  const han = name.match(/\p{Script=Han}+/gu) ?? [];
  return [...new Set(han.flatMap((run) => {
    if (run.length < 2) return [];
    if (run.length === 2) return [run];
    return [run.slice(0, 2), run.slice(-2)];
  }))];
}

/**
 * Deterministic, non-blocking naming hints for one saved skill group. It never
 * rewrites names and never infers taste: repeated structures are reported as a
 * question for the designer, not as a defect. Names are not mutated.
 */
export function presentSkillNamingReview(
  skills: ReadonlyArray<{label: string; name: string | null}>,
): SkillNamingReview[] {
  const entries = skills.flatMap((skill) => {
    const name = typeof skill.name === "string" ? skill.name.trim() : "";
    return name ? [{label: skill.label, name, key: normalizedSkillName(name)}] : [];
  });
  const notices: SkillNamingReview[] = [];

  const placeholders = entries.filter((entry) => SKILL_NAME_PLACEHOLDERS.has(entry.key)
    || /^(?:技能|命座|名称|技能名)\s*[0-9一二三四五六]+$/.test(entry.key));
  if (placeholders.length > 0) {
    notices.push({
      code: "NAME_PLACEHOLDER",
      title: "可能是占位名称",
      message: `${placeholders.map((entry) => `${entry.label}「${entry.name}」`).join("、")} 仍像占位符。`,
      suggestion: "请确认是否还需要改成可展示的技能名；系统不会自动改名。",
    });
  }

  const byName = new Map<string, typeof entries>();
  for (const entry of entries) byName.set(entry.key, [...(byName.get(entry.key) ?? []), entry]);
  const duplicates = [...byName.values()].filter((group) => group.length > 1);
  if (duplicates.length > 0) {
    notices.push({
      code: "NAME_DUPLICATE",
      title: "名称完全相同",
      message: duplicates.map((group) => `${group.map((entry) => entry.label).join("、")} 都叫「${group[0].name}」`).join("；"),
      suggestion: "可以检查是否为有意共用同一个名字。",
    });
  }

  // ponytail: edge bigrams only and >=3 names carrying them; add interior
  // fragments or fuzzy ratio only after real drafts show missed series.
  if (entries.length >= 3) {
    const fragmentSlots = new Map<string, string[]>();
    for (const entry of entries) {
      for (const fragment of skillNameEdgeFragments(entry.name)) {
        fragmentSlots.set(fragment, [...(fragmentSlots.get(fragment) ?? []), entry.label]);
      }
    }
    const threshold = Math.max(3, Math.ceil(entries.length / 2));
    const series = [...fragmentSlots.entries()]
      .filter(([, labels]) => labels.length >= threshold)
      .sort((left, right) => right[1].length - left[1].length)[0];
    if (series) {
      notices.push({
        code: "NAME_SERIES",
        title: "命名结构高度相似",
        message: `${series[1].join("、")} 的名称都含「${series[0]}」。`,
        suggestion: "可以检查是否为有意设计的系列化命名；若不是，可换一个不同意象。",
      });
    }
  }

  return notices;
}

/**
 * Format one SkillKit effect magnitude. The SkillKit schema only defines
 * percent_atk (percent of ATK) and flat; "percent" carries no declared basis,
 * so it stays a bare percentage instead of claiming a life/ATK/damage base.
 */
function presentEffectAmount(amount: number, unit: string | null): {text: string; unknownUnit: boolean} {
  if (unit === "percent_atk") return {text: `攻击力的 ${amount}%`, unknownUnit: false};
  if (unit === "percent" || unit === "%") return {text: `${amount}%`, unknownUnit: false};
  if (unit === "flat") return {text: `${amount}（固定值）`, unknownUnit: false};
  if (unit === "seconds") return {text: `${amount} 秒`, unknownUnit: false};
  if (unit === "charges") return {text: `${amount} 次充能`, unknownUnit: false};
  if (!unit) return {text: `${amount}（未声明单位）`, unknownUnit: false};
  if (isMachineIdentifier(unit)) return {text: `${amount}（单位待确认）`, unknownUnit: true};
  return {text: `${amount} ${unit}`, unknownUnit: false};
}

const SLOT_GROUPS: Array<{id: NumericGroupId; label: string}> = [
  {id: "basic_attack", label: "普通攻击"},
  {id: "passive", label: "被动"},
  {id: "e", label: "E 技能"},
  {id: "q", label: "Q 技能"},
  {id: "support", label: "Support"},
  {id: "r", label: "R 技能"},
  {id: "C1", label: "C1"},
  {id: "C2", label: "C2"},
  {id: "C3", label: "C3"},
  {id: "C4", label: "C4"},
  {id: "C5", label: "C5"},
  {id: "C6", label: "C6"},
  {id: "other", label: "其他参数"},
];

const NUMERIC_UNIT_LABELS: Record<string, string> = {
  percent_atk: "攻击力倍率",
  percent: "%",
  seconds: "秒",
  charges: "次充能",
  resource_units: "资源点",
  flat: "固定数值",
  times: "次",
  frames: "帧",
  "%ATK": "%ATK",
  "%": "%",
};

function isMachineIdentifier(value: string): boolean {
  return /^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$/.test(value);
}

/** Hide unknown enum-like units from the readable label while retaining a technical detail. */
export function presentNumericUnit(unit: string): NumericUnitPresentation {
  const known = NUMERIC_UNIT_LABELS[unit];
  if (known) return {label: known, hasUntranslatedMechanics: false, technicalText: unit};
  if (isMachineIdentifier(unit)) {
    return {label: "单位说明待完善", hasUntranslatedMechanics: true, technicalText: unit};
  }
  return {label: unit || "单位待确定", hasUntranslatedMechanics: false, technicalText: unit};
}

/** Stage A rotations are action references from a fixed vocabulary, not free text. */
const ACTION_REF_LABELS: Record<string, string> = {
  basic_attack: "普通攻击",
  passive: "被动",
  e: "E",
  q: "Q",
  support: "Support",
  r: "R",
  crystal_break: "晶裂",
  partner_attack: "伙伴追击",
  support_switch: "支援切入",
};

/**
 * Mirrors the ten mechanic_features the mechanic compiler can verify against a
 * typed program (src/combat_semantics/mechanic_verification.py). A concept may
 * declare any other lowercase feature id; those stay visible as custom semantics
 * instead of being renamed into a built-in one.
 */
const MECHANIC_FEATURE_LABELS: Record<string, string> = {
  resource_tracking: "资源追踪",
  state_lifecycle: "状态生命周期",
  support_axis: "支援轴",
  two_beat_axis: "双拍轴",
  cooldown_charge: "冷却充能",
  explicit_reaction: "显式反应",
  ordered_sampling: "有序采样",
  offbeat_timing: "错拍时机",
  delayed_settlement: "延迟结算",
  sequence_stack: "序列叠栈",
};

export type MechanicFeaturePresentation = {
  label: string;
  hasUntranslatedMechanics: boolean;
  technicalText: string;
};

/** Label one rotation step without inventing an action the concept did not declare. */
export function presentActionRef(value: string): string {
  const known = ACTION_REF_LABELS[value];
  if (known) return known;
  return value || "动作待确定";
}

export function presentMechanicFeature(feature: string): MechanicFeaturePresentation {
  const known = MECHANIC_FEATURE_LABELS[feature];
  if (known) return {label: known, hasUntranslatedMechanics: false, technicalText: feature};
  if (isMachineIdentifier(feature)) {
    return {label: "自定义机制语义", hasUntranslatedMechanics: true, technicalText: feature};
  }
  return {label: feature || "机制语义待确定", hasUntranslatedMechanics: false, technicalText: feature};
}

export type ConceptResourcePresentation = {name: string; purpose: string};

/**
 * Display projection of one saved Stage A concept.
 *
 * Every field is independently optional because a saved draft may predate the
 * current concept contract. A field that is absent stays null/empty so the UI can
 * omit it; nothing here derives design text the concept never declared.
 */
export type ConceptSummaryPresentation = {
  name: string | null;
  rule: string | null;
  trigger: string | null;
  payoff: string | null;
  limitation: string | null;
  mechanicFeatures: string[];
  normalRotation: string[];
  advancedRotation: string[];
  designTradeoffs: string[];
  synergyTrigger: string | null;
  synergyEffect: string | null;
  synergyLimitation: string | null;
  partnerIds: string[];
  resources: ConceptResourcePresentation[];
};

function appendUnique(items: string[], value: string): void {
  if (value && !items.includes(value)) items.push(value);
}

function humanToken(
  value: string,
  resourceNames: Readonly<Record<string, string>>,
  stateNames: Readonly<Record<string, string>>,
): {text: string | null; category: "event" | "target" | "unit" | "resource" | "text" | "unknown"} {
  if (EVENT_LABELS[value]) return {text: `时机：${EVENT_LABELS[value]}`, category: "event"};
  if (TARGET_LABELS[value]) return {text: `作用目标：${TARGET_LABELS[value]}`, category: "target"};
  if (UNIT_LABELS[value]) return {text: `计量：${UNIT_LABELS[value]}`, category: "unit"};
  if (resourceNames[value]) return {text: `资源：${resourceNames[value]}`, category: "resource"};
  if (stateNames[value]) return {text: `状态：${stateNames[value]}`, category: "resource"};
  if (value === "create") return {text: "效果：生成", category: "text"};
  if (value === "extend") return {text: "效果：延长", category: "text"};
  if (isMachineIdentifier(value)) return {text: null, category: "unknown"};
  return {text: value, category: "text"};
}

/** Translate only known action tokens; unknown machine identifiers stay in technical details. */
export function presentAuthoringAction(
  action: string,
  resourceNames: Readonly<Record<string, string>> = {},
  stateNames: Readonly<Record<string, string>> = {},
): ActionPresentation {
  const parts = action.split(" · ").map((part) => part.trim()).filter(Boolean);
  let title = "机制效果";
  const facts: string[] = [];
  let hasUntranslatedMechanics = false;

  for (const part of parts) {
    const operation = ACTION_KIND_LABELS[part];
    if (operation) {
      if (title === "机制效果") title = operation;
      else appendUnique(facts, `效果：${operation}`);
      continue;
    }
    const token = humanToken(part, resourceNames, stateNames);
    if (token.text) appendUnique(facts, token.text);
    else hasUntranslatedMechanics = true;
  }

  return {
    title,
    facts,
    hasUntranslatedMechanics,
    technicalText: action,
  };
}

function safeText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function safeRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

/** Build a readable summary from the typed SkillKit effect fields without guessing unsupported values. */
export function presentStructuredEffect(
  value: unknown,
  resourceNames: Readonly<Record<string, string>> = {},
  stateNames: Readonly<Record<string, string>> = {},
): ActionPresentation {
  const effect = safeRecord(value);
  if (!effect) {
    return {title: "效果说明待完善", facts: [], hasUntranslatedMechanics: true, technicalText: ""};
  }

  const operation = safeText(effect.operation);
  const title = operation && OPERATION_LABELS[operation]
    ? OPERATION_LABELS[operation]
    : "效果说明待完善";
  const facts: string[] = [];
  const event = safeText(effect.event);
  const details = safeRecord(effect.details);
  // trigger_text is the human-readable sentence authored for the same machine
  // event; show it in full and fall back to the enum label only when absent.
  // Some generated fixtures put a machine id into trigger_text; that must not
  // leak an internal enum into the readable layer.
  const triggerText = safeText(details?.trigger_text);
  const triggerIsMachine = Boolean(triggerText && isMachineIdentifier(triggerText));
  if (triggerText && !triggerIsMachine) appendUnique(facts, `触发：${triggerText}`);
  else if (event && event !== "proposal_only" && EVENT_LABELS[event]) appendUnique(facts, `时机：${EVENT_LABELS[event]}`);

  // Serializer sentinel: machine_event is null, the action is design intent only.
  if (event === "proposal_only") appendUnique(facts, "限制：仅设计意图（未绑定执行事件）");

  const target = safeText(effect.target);
  if (target) {
    const mapped = TARGET_LABELS[target] ?? resourceNames[target] ?? stateNames[target];
    if (mapped) appendUnique(facts, `作用目标：${mapped}`);
  }

  const amount = effect.amount;
  const unit = safeText(effect.unit);
  let unknownUnit = false;
  if (typeof amount === "number" && Number.isFinite(amount)) {
    const formatted = presentEffectAmount(amount, unit);
    unknownUnit = formatted.unknownUnit;
    appendUnique(facts, `数值：${formatted.text}`);
  }

  if (effect.once_per_action === true) appendUnique(facts, "限制：每次动作至多生效一次");

  const description = safeText(details?.description) ?? safeText(details?.detail) ?? safeText(effect.detail);
  // The authoring schema invites similar prose in trigger_text and detail;
  // repeating the same sentence under two labels adds noise, not information.
  if (description && description !== triggerText) appendUnique(facts, `说明：${description}`);

  const hasUntranslatedMechanics = !operation || !OPERATION_LABELS[operation]
    || Boolean(event && !EVENT_LABELS[event])
    || Boolean(triggerIsMachine && !(event && EVENT_LABELS[event]))
    || Boolean(target && !TARGET_LABELS[target] && !resourceNames[target] && !stateNames[target])
    || unknownUnit;

  return {
    title,
    facts,
    hasUntranslatedMechanics,
    technicalText: JSON.stringify(effect),
  };
}

function splitReadableText(value: string): string[] {
  return value.match(/[^，,；。！？\n]+[，,；。！？\n]?/gu)?.filter(Boolean) ?? (value ? [value] : []);
}

function pushDiffPart(parts: TextDiffPart[], kind: TextDiffPart["kind"], text: string): void {
  if (!text) return;
  const previous = parts[parts.length - 1];
  if (previous?.kind === kind) previous.text += text;
  else parts.push({kind, text});
}

function prefixSuffixDiff(before: string, after: string): TextDiffPart[] {
  const left = Array.from(before);
  const right = Array.from(after);
  let prefix = 0;
  while (prefix < left.length && prefix < right.length && left[prefix] === right[prefix]) prefix += 1;
  let suffix = 0;
  while (suffix < left.length - prefix && suffix < right.length - prefix
    && left[left.length - 1 - suffix] === right[right.length - 1 - suffix]) suffix += 1;
  const parts: TextDiffPart[] = [
    {kind: "same", text: left.slice(0, prefix).join("")},
    {kind: "removed", text: left.slice(prefix, left.length - suffix).join("")},
    {kind: "added", text: right.slice(prefix, right.length - suffix).join("")},
    {kind: "same", text: suffix ? left.slice(left.length - suffix).join("") : ""},
  ];
  return parts.filter((part) => part.text);
}

/** A bounded phrase-level diff that preserves all unchanged text and marks additions/removals. */
export function diffReadableText(before: string, after: string): TextDiffPart[] {
  if (before === after) return before ? [{kind: "same", text: before}] : [];
  const left = splitReadableText(before);
  const right = splitReadableText(after);
  if (left.length * right.length > 100_000) return prefixSuffixDiff(before, after);

  const columns = right.length + 1;
  const table = new Uint16Array((left.length + 1) * columns);
  for (let row = left.length - 1; row >= 0; row -= 1) {
    for (let column = right.length - 1; column >= 0; column -= 1) {
      const index = row * columns + column;
      table[index] = left[row] === right[column]
        ? table[(row + 1) * columns + column + 1] + 1
        : Math.max(table[(row + 1) * columns + column], table[row * columns + column + 1]);
    }
  }

  const parts: TextDiffPart[] = [];
  let row = 0;
  let column = 0;
  while (row < left.length && column < right.length) {
    if (left[row] === right[column]) {
      pushDiffPart(parts, "same", left[row]);
      row += 1;
      column += 1;
    } else if (table[(row + 1) * columns + column] >= table[row * columns + column + 1]) {
      pushDiffPart(parts, "removed", left[row]);
      row += 1;
    } else {
      pushDiffPart(parts, "added", right[column]);
      column += 1;
    }
  }
  while (row < left.length) pushDiffPart(parts, "removed", left[row++]);
  while (column < right.length) pushDiffPart(parts, "added", right[column++]);
  return parts;
}

/** Keep exact unchanged actions aligned around insertions and removals. */
export function diffAuthoringActions(before: string[], after: string[]): ActionListChange[] {
  const oldItems = before.filter(Boolean);
  const newItems = after.filter(Boolean);
  const columns = newItems.length + 1;
  const table = new Uint16Array((oldItems.length + 1) * columns);
  for (let oldIndex = oldItems.length - 1; oldIndex >= 0; oldIndex -= 1) {
    for (let newIndex = newItems.length - 1; newIndex >= 0; newIndex -= 1) {
      const cell = oldIndex * columns + newIndex;
      table[cell] = oldItems[oldIndex] === newItems[newIndex]
        ? table[(oldIndex + 1) * columns + newIndex + 1] + 1
        : Math.max(table[(oldIndex + 1) * columns + newIndex], table[oldIndex * columns + newIndex + 1]);
    }
  }

  const matches: Array<[number, number]> = [];
  let oldIndex = 0;
  let newIndex = 0;
  while (oldIndex < oldItems.length && newIndex < newItems.length) {
    if (oldItems[oldIndex] === newItems[newIndex]) {
      matches.push([oldIndex, newIndex]);
      oldIndex += 1;
      newIndex += 1;
    } else if (table[(oldIndex + 1) * columns + newIndex] >= table[oldIndex * columns + newIndex + 1]) {
      oldIndex += 1;
    } else {
      newIndex += 1;
    }
  }

  const changes: ActionListChange[] = [];
  let previousOld = -1;
  let previousNew = -1;
  for (const [matchOld, matchNew] of [...matches, [oldItems.length, newItems.length] as [number, number]]) {
    const removed = oldItems.slice(previousOld + 1, matchOld);
    const added = newItems.slice(previousNew + 1, matchNew);
    const pairedCount = Math.min(removed.length, added.length);
    for (let offset = 0; offset < pairedCount; offset += 1) {
      changes.push({kind: "changed", before: removed[offset], after: added[offset], index: previousNew + 1 + offset});
    }
    for (let offset = pairedCount; offset < removed.length; offset += 1) {
      changes.push({kind: "removed", before: removed[offset], index: previousOld + 1 + offset});
    }
    for (let offset = pairedCount; offset < added.length; offset += 1) {
      changes.push({kind: "added", after: added[offset], index: previousNew + 1 + offset});
    }
    if (matchOld < oldItems.length) {
      changes.push({kind: "unchanged", before: oldItems[matchOld], after: newItems[matchNew], index: matchNew});
    }
    previousOld = matchOld;
    previousNew = matchNew;
  }
  return changes;
}

/** Report only the actual level entries whose stored values changed. */
export function diffNumericLevels(before: unknown, after: unknown): NumericLevelChange[] {
  if (!Array.isArray(before) || !Array.isArray(after) || before.length !== after.length) return [];
  return after.flatMap((value, index) => before[index] === value
    ? []
    : [{level: index + 1, before: String(before[index]), after: String(value)}]);
}

export function numericGroupId(authoringId: string, targetId?: string | null): NumericGroupId {
  for (const candidate of [authoringId, targetId ?? ""]) {
    if (!candidate) continue;
    const constellation = /^c([1-6])_/i.exec(candidate);
    if (constellation) return `C${constellation[1]}` as NumericGroupId;
    const slot = /^(basic_attack|normal_attack|ba|passive|support|e|q|r)_/i.exec(candidate);
    if (slot) {
      const normalized = slot[1].toLowerCase();
      return (normalized === "ba" || normalized === "normal_attack" ? "basic_attack" : normalized) as NumericGroupId;
    }
    const typedSlot = /^(?:damage|heal|shield|resource|skill|mode)_(basic_attack|normal_attack|ba|passive|support|e|q|r)_/i.exec(candidate);
    if (typedSlot) {
      const normalized = typedSlot[1].toLowerCase();
      return (normalized === "ba" || normalized === "normal_attack" ? "basic_attack" : normalized) as NumericGroupId;
    }
  }
  return "other";
}

export function groupAuthoringNumbers(values: NumericPresentationEntry[]): NumericPresentationGroup[] {
  const grouped = new Map<NumericGroupId, NumericPresentationEntry[]>(
    SLOT_GROUPS.map((group) => [group.id, []]),
  );
  for (const value of values) grouped.get(numericGroupId(value.authoring_id, value.target_id))?.push(value);
  return SLOT_GROUPS
    .map((group) => ({...group, values: grouped.get(group.id) ?? []}))
    .filter((group) => group.values.length > 0);
}


function conceptTextList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => safeText(item))
    .filter((item): item is string => Boolean(item));
}

/**
 * Project one saved Stage A concept for display.
 *
 * A saved draft may predate the current concept contract, so each field is read
 * independently: a field the concept never declared stays null/empty and the UI
 * omits it instead of inventing design text.
 */
export function readConceptSummary(concept: unknown): ConceptSummaryPresentation {
  const root = safeRecord(concept);
  const mechanic = safeRecord(root?.core_mechanic);
  const synergy = safeRecord(root?.team_synergy);
  const resources = Array.isArray(root?.resources) ? root.resources : [];
  return {
    name: safeText(mechanic?.name),
    rule: safeText(mechanic?.rule),
    trigger: safeText(mechanic?.trigger),
    payoff: safeText(mechanic?.payoff),
    limitation: safeText(mechanic?.limitation),
    mechanicFeatures: conceptTextList(mechanic?.mechanic_features),
    normalRotation: conceptTextList(root?.normal_rotation),
    advancedRotation: conceptTextList(root?.advanced_rotation),
    designTradeoffs: conceptTextList(root?.design_tradeoffs),
    synergyTrigger: safeText(synergy?.trigger),
    synergyEffect: safeText(synergy?.effect),
    synergyLimitation: safeText(synergy?.limitation),
    partnerIds: conceptTextList(synergy?.partner_ids),
    resources: resources.flatMap((resource) => {
      const item = safeRecord(resource);
      if (!item) return [];
      return [{
        name: safeText(item.name) ?? "资源",
        purpose: safeText(item.purpose) ?? "用途待补充",
      }];
    }),
  };
}
