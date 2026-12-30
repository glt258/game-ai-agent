import {skillLabel} from "./diagnostics";
import {COMBAT_SKILL_SLOTS} from "./combat-labels";
import type {AuthoringNumericTarget} from "./draft-types";
import {presentAuthoringAction} from "./presentation";

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function asText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

/** Resolve a numeric target to saved Draft language without guessing its owner. */
export function numericTargetReadablePurpose(
  target: AuthoringNumericTarget,
  draft: unknown,
): string {
  const draftRecord = asRecord(draft) ?? {};
  const actionMatch = /^skills\.([a-z_]+)\.actions\.(\d+)$/.exec(target.field_path);
  if (actionMatch) {
    const slot = actionMatch[1];
    const skills = asRecord(draftRecord.skills);
    const skill = asRecord(skills?.[slot]);
    const actions = Array.isArray(skill?.actions) ? skill.actions : [];
    const action = actions[Number(actionMatch[2])];
    if (typeof action === "string") {
      const skillName = asText(skill?.name) ?? slot;
      return `${skillName} · ${presentAuthoringAction(action).title}`;
    }
  }

  if (target.constellation_id) {
    const detail = target.kind === "damage" || target.kind === "damage_bonus"
      ? target.key.endsWith("_end") ? "结束伤害倍率" : target.key.endsWith("_hit") ? "命中伤害倍率" : "伤害倍率"
      : target.kind === "resource_cap" ? "资源容量上限" : "命座数值";
    return `${target.constellation_id} 命座 · ${detail}`;
  }

  if (target.kind === "resource_cap") {
    const resources = asRecord(draftRecord.core_concept)?.resources;
    const resourceName = (Array.isArray(resources) ? resources : []).flatMap((value) => {
      const resource = asRecord(value);
      const id = asText(resource?.resource_id) ?? asText(resource?.id);
      const name = asText(resource?.name);
      return id === target.resource_id && name ? [name] : [];
    })[0];
    return `${resourceName ?? "共享资源"}容量上限`;
  }

  const fieldSlot = /^skills\.([a-z_]+)\./.exec(target.field_path)?.[1];
  const inferredSlot = target.skill_slot ?? COMBAT_SKILL_SLOTS.find((slot) =>
    target.key.includes(slot.id) || fieldSlot === slot.id,
  )?.id;
  const selectedSlot = COMBAT_SKILL_SLOTS.find((slot) => slot.id === inferredSlot);
  if (selectedSlot) {
    const skillName = skillLabel(selectedSlot.id);
    const fieldLabel = /cooldown_seconds/.test(target.field_path) ? "冷却时间"
      : /charges/.test(target.field_path) ? "使用次数"
        : /action_time_seconds/.test(target.field_path) ? "动作时间"
          : null;
    if (fieldLabel) return `${skillName} · ${fieldLabel}`;
    const actionLabels: Record<string, string> = {
      damage: "伤害倍率",
      damage_bonus: "伤害加成",
      independent_damage: "伤害倍率",
      heal: "治疗量",
      shield: "护盾量",
      resource_gain: "资源获取量",
      resource_spend: "资源消耗量",
    };
    const actionLabel = actionLabels[target.action_kind ?? ""] ?? actionLabels[target.kind];
    if (actionLabel) {
      const purposeDetail = target.trigger_text
        ?? (target.purpose.includes(" · ") ? target.purpose.split(" · ").at(-1) : null);
      return `${skillName} · ${actionLabel}${purposeDetail ? ` · ${purposeDetail}` : ""}`;
    }
  }
  return target.purpose;
}

export function numericTargetReadableLabel(
  target: AuthoringNumericTarget,
  draft: unknown,
): string {
  const purposeParts = target.purpose.split(" · ");
  if (!target.skill_slot && purposeParts.length > 1) {
    const purposeOwner = purposeParts[0].toLowerCase();
    const owner = COMBAT_SKILL_SLOTS.find((slot) =>
      purposeOwner.includes(slot.id.replaceAll("_", " ")) || purposeOwner.includes(slot.id),
    );
    const localizedPurpose = purposeParts.slice(1).join(" · ");
    if (owner && /[\u3400-\u9fff]/.test(localizedPurpose)) {
      const kindLabels: Record<string, string> = {
        damage: "伤害倍率",
        heal: "治疗量",
        shield: "护盾量",
        resource_gain: "资源获取量",
        resource_spend: "资源消耗量",
      };
      const actionLabel = kindLabels[target.action_kind ?? ""] ?? kindLabels[target.kind];
      if (actionLabel) return `${owner.label} · ${actionLabel}`;
    }
  }

  const readable = numericTargetReadablePurpose(target, draft);
  if (readable !== target.purpose) return readable;
  const constellation = /^numeric\.constellations\.(C[1-6])\.effect$/.exec(target.field_path)?.[1];
  if (constellation) {
    const point = target.key.endsWith("_hit")
      ? "命中伤害"
      : target.key.endsWith("_end") ? "结束伤害" : "机制数值";
    return `${constellation} 命座 · ${point}`;
  }
  return target.purpose.replaceAll("_", " ");
}

export {authoringNumericGroupLabel, numericProposalLabel, numericUnitLabel} from "./NumericReviewWorkspace";

export function readableCandidateSlotText(value: string): string {
  return value
    .replaceAll("basic_attack", "普通攻击")
    .replaceAll("passive", "被动")
    .replaceAll("support", "Support");
}

/**
 * Mirror backend `expand_authoring_numeric_curve` (levels 1–15) for instant UI preview
 * when editing base value or 12/15-level anchors. Server remains authoritative on save.
 */
export function expandNumericLevelsPreview(
  baseRaw: string,
  level12Raw: string | null,
  level15Raw: string | null,
): string[] {
  const base = Number(baseRaw);
  const lv12 = level12Raw !== null && level12Raw.trim() !== "" ? Number(level12Raw) : NaN;
  const lv15 = level15Raw !== null && level15Raw.trim() !== "" ? Number(level15Raw) : NaN;
  if (
    !Number.isFinite(base) || base <= 0
    || !Number.isFinite(lv12) || lv12 <= 0
    || !Number.isFinite(lv15) || lv15 <= 0
  ) {
    return [];
  }
  const factor12 = lv12 / base;
  const factor15 = lv15 / base;
  const factor6 = 1 + ((factor12 - 1) * 5) / 11;
  const points: Array<[number, number]> = [[1, 1], [6, factor6], [12, factor12], [15, factor15]];
  return Array.from({length: 15}, (_, index) => {
    const level = index + 1;
    const pair = points
      .slice(0, -1)
      .map((left, pointIndex) => [left, points[pointIndex + 1]] as const)
      .find(([left, right]) => level >= left[0] && level <= right[0]) ?? [points[0], points[1]];
    const [left, right] = pair;
    const ratio = (level - left[0]) / (right[0] - left[0]);
    const factor = left[1] + (right[1] - left[1]) * ratio;
    const rounded = Math.floor(base * factor * 10 + 0.5 + 1e-9) / 10;
    return rounded.toFixed(1);
  });
}
