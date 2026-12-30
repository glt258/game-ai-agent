import type {
  CanonCharacterProfile,
  CanonCharacterSection,
  CanonEntityDetailResponse,
  CanonEntitySummary,
} from "../../lib/api/types";

export const UNASSIGNED_FILTER = "__unassigned__";

export interface CharacterArchiveRecord {
  id: string;
  name: string;
  aliases: string[];
  summary: string;
  rarity: string | null;
  playable: boolean | null;
  releaseStatus: string | null;
  factionId: string | null;
  factionName: string | null;
  occupation: string | null;
  combatRole: string | null;
  attribute: string | null;
  profile: CanonCharacterProfile;
  character: CanonCharacterSection;
  detail: CanonEntityDetailResponse;
}

export interface CharacterArchiveFilters {
  query: string;
  faction: string;
  rarity: string;
  attribute: string;
  occupation: string;
  combatRole: string;
}

export function createArchiveRecord(
  summary: CanonEntitySummary,
  detail: CanonEntityDetailResponse,
): CharacterArchiveRecord {
  const character = detail.sections.character;
  if (detail.entity_type !== "character" || !character) {
    throw new Error("Canon character detail did not contain a character profile.");
  }

  const profile = character.profile;
  const factionRelationship = detail.relationships.find(
    (relationship) =>
      relationship.target_entity_type === "faction" &&
      relationship.relation_type === "member_of",
  );
  const profileAliases = profile.name?.aliases ?? [];

  return {
    id: summary.entity_id,
    name: character.display_name || summary.name,
    aliases: [...new Set([...summary.aliases, ...profileAliases])],
    summary: detail.summary || summary.summary,
    rarity: profile.gameplay?.rarity ?? summary.rarity ?? null,
    playable: profile.gameplay?.playable ?? summary.playable ?? null,
    releaseStatus: profile.gameplay?.release_status ?? null,
    factionId: character.faction_id,
    factionName: factionRelationship?.available ? factionRelationship.target_name : null,
    occupation: profile.basic_profile?.occupation ?? character.occupation,
    combatRole: profile.combat?.tentative_role ?? character.combat_role,
    // The public Canon character projection has no element assignment field.
    attribute: null,
    profile,
    character,
    detail,
  };
}

export function characterMatchesFilters(
  record: Pick<
    CharacterArchiveRecord,
    | "name"
    | "aliases"
    | "summary"
    | "factionName"
    | "rarity"
    | "attribute"
    | "occupation"
    | "combatRole"
  >,
  filters: CharacterArchiveFilters,
): boolean {
  const query = filters.query.trim().toLocaleLowerCase();
  const searchableText = [
    record.name,
    ...record.aliases,
    record.summary,
    record.factionName ?? "",
    record.occupation ?? "",
    record.combatRole ? combatRoleLabel(record.combatRole) : "",
  ].join(" ").toLocaleLowerCase();

  if (query && !searchableText.includes(query)) return false;
  if (!matchesOptionalFilter(record.factionName, filters.faction)) return false;
  if (!matchesOptionalFilter(record.rarity, filters.rarity)) return false;
  if (!matchesOptionalFilter(record.attribute, filters.attribute)) return false;
  if (!matchesOptionalFilter(record.occupation, filters.occupation)) return false;
  if (!matchesOptionalFilter(record.combatRole, filters.combatRole)) return false;
  return true;
}

function matchesOptionalFilter(value: string | null, selected: string): boolean {
  if (!selected) return true;
  if (selected === UNASSIGNED_FILTER) return !value;
  return value === selected;
}

export function combatRoleLabel(value: string): string {
  const labels: Record<string, string> = {
    support: "辅助",
    control: "控制",
    defense: "防护",
    burst: "爆发输出",
    sustain: "持续作战",
    flex: "灵活定位",
    none: "暂无预设定位",
  };
  return labels[value.toLowerCase()] ?? "待确认";
}

export function rarityLabel(value: string | null): string {
  if (value === "S" || value === "A") return value + " 级";
  return "待确认";
}

export function developmentStatusLabel(value: string | null): string {
  const labels: Record<string, string> = {
    launch: "首发名单",
    planned: "已列入计划",
    unreleased: "尚未发布",
    npc_only: "剧情角色",
  };
  return value ? labels[value] ?? "状态待确认" : "状态待确认";
}

export function weaponStatusLabel(value: string | undefined): string {
  if (value === "CONFIRMED") return "正式确认";
  if (value === "UNREVIEWED") return "待审设计";
  return "尚未设计";
}
