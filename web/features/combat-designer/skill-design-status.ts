import type {CanonSkillDesignStatus, CombatAuthoringDraftListItem, CombatAuthoringDraftRecord} from "../../lib/api/types";

export const skillDesignLabels = {
  CANON_FINALIZED: "正式策划已定稿",
  REDESIGN_IN_PROGRESS: "重新设计中 · 新版未发布",
  REDESIGN_REQUIRED: "旧版已定稿 · 当前待重设计",
  LOCAL_FINALIZED: "本机已定稿 · 待写入正式库",
  IN_PROGRESS: "已有设计 · 可继续",
  EMPTY_DRAFT: "已有空白草稿",
  NOT_STARTED: "待设计",
  UNKNOWN: "状态待同步",
} as const;

export type SkillDesignStatus = keyof typeof skillDesignLabels;
type SourceCompatibility = NonNullable<CombatAuthoringDraftRecord["source_compatibility"]>;
type SavedDesign = Pick<CombatAuthoringDraftRecord, "creative_status" | "source_compatibility"> & {
  draft: Pick<CombatAuthoringDraftRecord["draft"], "skills" | "design_first_plan" | "core_concept" | "mechanism_notes">;
};

export function skillDesignStatus(
  canon: CanonSkillDesignStatus | undefined,
  authoring: readonly CombatAuthoringDraftListItem[],
  hasSkillKitDraft: boolean,
  draftsLoaded: boolean,
  sourceFingerprint?: string,
): SkillDesignStatus {
  if (canon === "CANON_FINALIZED") return canon;
  if (canon === "REDESIGN_REQUIRED") {
    // Group each role using its own saved summaries, even before it is opened.
    const hasCurrentWork = draftsLoaded && sourceFingerprint && authoring.some((draft) =>
      draft.source_fingerprint === sourceFingerprint
      && (draft.design_content_status === "STRUCTURED" || draft.design_content_status === "PLAN_SAVED"),
    );
    return hasCurrentWork ? "REDESIGN_IN_PROGRESS" : "REDESIGN_REQUIRED";
  }
  if (!draftsLoaded || canon !== "NOT_FINALIZED") return "UNKNOWN";
  if (authoring.some((draft) => draft.creative_status === "FINALIZED")) return "LOCAL_FINALIZED";
  if (hasSkillKitDraft || authoring.some((draft) => draft.design_content_status === "STRUCTURED"
    || draft.design_content_status === "PLAN_SAVED" || Object.keys(draft.skill_names).length > 0)) return "IN_PROGRESS";
  return authoring.length > 0 ? "EMPTY_DRAFT" : "NOT_STARTED";
}

/** Keep the header and the locally refreshed draft list aligned with design_content_status. */
export function savedDesignContentStatus({draft, creative_status}: SavedDesign): NonNullable<CombatAuthoringDraftListItem["design_content_status"]> {
  if (Object.keys(draft.skills).length > 0 || creative_status === "FINALIZED") return "STRUCTURED";
  if (draft.design_first_plan) return "PLAN_SAVED";
  const hasConcept = Object.keys(draft.core_concept ?? {}).length > 0;
  return hasConcept || draft.mechanism_notes.length > 0 ? "STRUCTURED" : "EMPTY";
}

/** Distinguish the open draft from any other redesign listed for the role. */
export function hasSavedRedesign(status: SkillDesignStatus | undefined, record: SavedDesign | null): boolean {
  return (status === "REDESIGN_REQUIRED" || status === "REDESIGN_IN_PROGRESS")
    && record?.source_compatibility?.status === "MATCH"
    && savedDesignContentStatus(record) !== "EMPTY";
}

export function currentSkillDesignLabel(status: SkillDesignStatus, record: SavedDesign | null): string {
  const source = record?.source_compatibility;
  if (hasSavedRedesign(status, record)) {
    return record?.creative_status === "FINALIZED" ? "新方案本机已定稿 · 待写入正式库" : "重新设计中 · 方案已保存";
  }
  if (status === "CANON_FINALIZED" && source?.formal_design_association === "OTHER_REVISION") {
    return "角色已有正式定稿 · 当前修订未发布";
  }
  if (status === "CANON_FINALIZED" && source?.formal_design_association === "ANOTHER_DRAFT") {
    return "角色已有正式定稿 · 当前草稿未发布";
  }
  return skillDesignLabels[status];
}

const sourceNotices = {
  MATCH: null,
  PROFILE_EXTENDED: "角色档案新增了字段，草稿可继续编辑。",
  SOURCE_VERSION_CHANGED: "角色来源版本已更新，已保存的角色信息未发现差异。",
  PROFILE_CONFLICT: "角色档案的既有字段已变化，草稿仍沿用原来的角色信息。",
  UNVERIFIABLE: "角色来源无法完整比对，草稿可继续编辑，原有来源保留。",
} as const;

export function draftSourceNotices(source: SourceCompatibility) {
  let associationNotice: string | null = null;
  if (source.formal_design_association === "OTHER_REVISION") {
    associationNotice = "正式库使用这份草稿的另一修订，当前修改不会自动写入正式库。";
  } else if (source.formal_design_association === "ANOTHER_DRAFT") {
    associationNotice = "正式定稿来自另一份草稿，当前修改不会自动写入正式库。";
  }
  // Publication can advance the character version without changing its profile.
  const samePublishedProfile = source.formal_design_association === "THIS_DRAFT"
    && source.status === "SOURCE_VERSION_CHANGED"
    && source.changed_fields.length === 0
    && source.unverified_current_fields.length === 0;
  return {profileNotice: samePublishedProfile ? null : sourceNotices[source.status], associationNotice};
}
