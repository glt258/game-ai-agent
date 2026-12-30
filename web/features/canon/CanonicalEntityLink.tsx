import Link from "next/link";

import type {CanonEntityType} from "../../lib/api/types";

const CANON_ENTITY_TYPES: readonly CanonEntityType[] = ["faction", "lore", "character", "project", "case", "incident", "story"];

export function canonEntityTypeLabel(type: CanonEntityType): string {
  const labels: Record<CanonEntityType, string> = {
    faction: "组织", lore: "世界设定", character: "正式角色", project: "项目",
    case: "案件", incident: "事件", story: "故事",
  };
  return labels[type];
}

export function isCanonEntityType(value: string | null | undefined): value is CanonEntityType {
  return value !== undefined && value !== null && CANON_ENTITY_TYPES.includes(value as CanonEntityType);
}
export function canonicalEntityHref(entityId: string): string {
  return `/canon/${encodeURIComponent(entityId)}`;
}

export function CanonicalEntityLink({
  entity_id,
  entity_type,
  display_name,
  search = "",
}: {
  entity_id: string;
  entity_type: CanonEntityType;
  display_name?: string;
  search?: string;
}) {
  return (
    <Link className="canonical-link" href={canonicalEntityHref(entity_id) + search}>
      <span>{display_name || "未命名世界观记录"}</span>
      <small>{canonEntityTypeLabel(entity_type)}</small>
    </Link>
  );
}
