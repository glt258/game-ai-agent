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
  direct_hit: "直接命中时",
  skill_hit: "技能命中时",
  on_use: "施放时",
  support_entry: "支援切入时",
  on_crystal_break: "触发晶裂时",
  second_beat: "第二拍时",
  create_after_direct_hit: "直接命中后生成",
  consume_on_direct_hit: "直接命中时消耗",
  frost_momentum: "凝霜动势",
};

const TARGET_LABELS: Record<string, string> = {
  enemy: "敌人",
  selected_enemy: "当前目标",
  all_enemies: "所有敌人",
  self: "角色自身",
  team: "全队",
};

const OPERATION_LABELS: Record<string, string> = {
  damage: "造成伤害",
  resource_gain: "获得资源",
  resource_spend: "消耗资源",
  state_apply: "施加状态",
  state_consume: "消耗状态",
  trigger: "触发效果",
  create: "生成",
  extend: "延长",
};

const UNIT_LABELS: Record<string, string> = {
  percent_atk: "按攻击力倍率",
  percent: "百分比",
  seconds: "秒",
  charges: "次充能",
};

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
  if (TARGET_LABELS[value]) return {text: `目标：${TARGET_LABELS[value]}`, category: "target"};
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
  if (event) {
    const mapped = EVENT_LABELS[event];
    if (mapped) appendUnique(facts, `时机：${mapped}`);
  }

  const target = safeText(effect.target);
  if (target) {
    const mapped = TARGET_LABELS[target] ?? resourceNames[target] ?? stateNames[target];
    if (mapped) appendUnique(facts, `目标：${mapped}`);
  }

  const amount = effect.amount;
  const unit = safeText(effect.unit);
  if (typeof amount === "number" && Number.isFinite(amount)) {
    const unitLabel = unit ? UNIT_LABELS[unit] ?? (isMachineIdentifier(unit) ? null : unit) : null;
    if (unitLabel) appendUnique(facts, `数值：${amount} ${unitLabel}`);
  }

  const details = safeRecord(effect.details);
  const description = safeText(details?.description) ?? safeText(details?.detail) ?? safeText(effect.detail);
  if (description) appendUnique(facts, `说明：${description}`);

  const hasUntranslatedMechanics = !operation || !OPERATION_LABELS[operation]
    || Boolean(event && !EVENT_LABELS[event])
    || Boolean(target && !TARGET_LABELS[target] && !resourceNames[target] && !stateNames[target])
    || Boolean(unit && isMachineIdentifier(unit) && !UNIT_LABELS[unit]);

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

export function numericGroupId(authoringId: string): NumericGroupId {
  const constellation = /^c([1-6])_/i.exec(authoringId);
  if (constellation) return `C${constellation[1]}` as NumericGroupId;
  const slot = /^(basic_attack|passive|support|e|q|r)_/i.exec(authoringId);
  if (slot) return slot[1].toLowerCase() as NumericGroupId;
  const typedSlot = /^(?:damage|heal|shield|resource|skill|mode)_(basic_attack|normal_attack|passive|support|e|q|r)_/i.exec(authoringId);
  return typedSlot ? typedSlot[1].replace("normal_attack", "basic_attack").toLowerCase() as NumericGroupId : "other";
}

export function groupAuthoringNumbers(values: NumericPresentationEntry[]): NumericPresentationGroup[] {
  const grouped = new Map<NumericGroupId, NumericPresentationEntry[]>(
    SLOT_GROUPS.map((group) => [group.id, []]),
  );
  for (const value of values) grouped.get(numericGroupId(value.authoring_id))?.push(value);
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