import type {CanonCharacterSocialConnection, CanonRelationship} from "../../lib/api/types";

export interface RelationshipCharacterSource {
  id: string;
  name: string;
  aliases: string[];
  summary: string;
  occupation: string | null;
  socialConnections: CanonCharacterSocialConnection[];
  canonRelationships: CanonRelationship[];
  provenance: Array<{source_type: string; references: string[]}>;
}

export interface RelationshipOrganizationSource {
  id: string;
  name: string;
  description: string;
  status: string | null;
  canonRelationships: CanonRelationship[];
  provenance: Array<{source_type: string; references: string[]}>;
}

export type RelationshipCategory = "person" | "membership" | "organization";

export interface RelationshipEdge {
  id: string;
  sourceId: string;
  targetId: string;
  category: RelationshipCategory;
  relationType: string;
  status: string | null;
  description: string | null;
  sourceLabel: string;
  sourceReferences: string[];
  direction: "outgoing";
}

export interface UnlinkedRelationship {
  id: string;
  sourceId: string;
  sourceName: string;
  category: RelationshipCategory;
  relationType: string;
  status: string | null;
  description: string | null;
  targetName: string | null;
  targetSpecified: boolean;
}

export type RelationshipNode = {
  id: string;
  name: string;
  x: number;
  y: number;
  kind: "character" | "organization";
  groupId: string | null;
};

export interface RelationshipGroup {
  id: string;
  label: string;
  kind: "organization" | "unassigned";
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface RelationshipGraphModel {
  nodes: RelationshipNode[];
  groups: RelationshipGroup[];
  edges: RelationshipEdge[];
  unlinked: UnlinkedRelationship[];
  width: number;
  height: number;
}

export type RelationshipFilter =
  | "core"
  | "all"
  | RelationshipCategory
  | `type:${string}`;

const COLUMN_COUNT = 3;
const CELL_WIDTH = 520;
const CELL_HEIGHT = 440;
const MARGIN = 48;

function edgeCategory(
  sourceKind: "character" | "organization",
  relation: CanonRelationship,
): RelationshipCategory | null {
  if (relation.target_entity_type === "character") return "person";
  if (relation.target_entity_type !== "faction") return null;
  if (sourceKind === "character" && relation.relation_type === "member_of") {
    return "membership";
  }
  return "organization";
}

function sourceDescription(
  sourceKind: "character" | "organization",
  source: RelationshipCharacterSource | RelationshipOrganizationSource,
): {label: string; references: string[]} {
  const provenance = source.provenance[0];
  const label = sourceKind === "character" ? "角色 Canon" : "组织 Canon";
  return {
    label,
    references: provenance?.references ?? [],
  };
}

function collectGraphEdges(
  characters: RelationshipCharacterSource[],
  organizations: RelationshipOrganizationSource[],
): {edges: RelationshipEdge[]; unlinked: UnlinkedRelationship[]} {
  const characterById = new Map(characters.map((character) => [character.id, character]));
  const organizationById = new Map(organizations.map((organization) => [organization.id, organization]));
  const edgeCandidates: Omit<RelationshipEdge, "id">[] = [];
  const unlinked: UnlinkedRelationship[] = [];

  const addCanonRelationship = (
    sourceKind: "character" | "organization",
    source: RelationshipCharacterSource | RelationshipOrganizationSource,
    relationship: CanonRelationship,
  ) => {
    const category = edgeCategory(sourceKind, relationship);
    if (!category) return;
    const targetAvailable = relationship.target_entity_type === "character"
      ? characterById.has(relationship.target_entity_id)
      : organizationById.has(relationship.target_entity_id);
    if (!relationship.available || !targetAvailable) {
      unlinked.push({
        id: [source.id, relationship.target_entity_id, relationship.relation_type].join("|"),
        sourceId: source.id,
        sourceName: source.name,
        category,
        relationType: relationship.relation_type,
        status: relationship.status,
        description: relationship.description,
        targetName: null,
        targetSpecified: Boolean(relationship.target_entity_id),
      });
      return;
    }

    const sourceInfo = sourceDescription(sourceKind, source);
    edgeCandidates.push({
      sourceId: relationship.source_entity_id,
      targetId: relationship.target_entity_id,
      category,
      relationType: relationship.relation_type,
      status: relationship.status,
      description: relationship.description,
      sourceLabel: sourceInfo.label,
      sourceReferences: sourceInfo.references,
      direction: relationship.direction,
    });
  };

  for (const character of characters) {
    const sourceInfo = sourceDescription("character", character);
    for (const connection of character.socialConnections) {
      const targetId = connection.target_character_id;
      if (!targetId || !characterById.has(targetId)) {
        unlinked.push({
          id: [character.id, connection.type, connection.description].join("|"),
          sourceId: character.id,
          sourceName: character.name,
          category: "person",
          relationType: connection.type,
          status: null,
          description: connection.description,
          targetName: null,
          targetSpecified: Boolean(targetId),
        });
        continue;
      }
      edgeCandidates.push({
        sourceId: character.id,
        targetId,
        category: "person",
        relationType: connection.type,
        status: null,
        description: connection.description,
        sourceLabel: sourceInfo.label,
        sourceReferences: sourceInfo.references,
        direction: "outgoing",
      });
    }

    for (const relationship of character.canonRelationships) {
      addCanonRelationship("character", character, relationship);
    }
  }

  for (const organization of organizations) {
    for (const relationship of organization.canonRelationships) {
      addCanonRelationship("organization", organization, relationship);
    }
  }

  const seen = new Set<string>();
  const edges: RelationshipEdge[] = [];
  for (const candidate of edgeCandidates) {
    const signature = [
      candidate.sourceId,
      candidate.targetId,
      candidate.category,
      candidate.relationType,
      candidate.status ?? "",
      candidate.description ?? "",
    ].join("\u0000");
    if (seen.has(signature)) continue;
    seen.add(signature);
    edges.push({...candidate, id: "relationship-" + edges.length});
  }
  return {edges, unlinked};
}

export function buildRelationshipGraph(
  characters: RelationshipCharacterSource[],
  organizations: RelationshipOrganizationSource[],
): RelationshipGraphModel {
  const {edges, unlinked} = collectGraphEdges(characters, organizations);
  const membershipByCharacter = new Map<string, string>();
  for (const edge of edges) {
    if (edge.category === "membership" && !membershipByCharacter.has(edge.sourceId)) {
      membershipByCharacter.set(edge.sourceId, edge.targetId);
    }
  }

  const groupX = (index: number) => MARGIN + (index % COLUMN_COUNT) * CELL_WIDTH;
  const groupY = (index: number) => MARGIN + Math.floor(index / COLUMN_COUNT) * CELL_HEIGHT;
  const groups: RelationshipGroup[] = [];
  const nodes: RelationshipNode[] = [];
  const membersByOrganization = new Map<string, RelationshipCharacterSource[]>();
  for (const organization of organizations) membersByOrganization.set(organization.id, []);
  const unassigned: RelationshipCharacterSource[] = [];
  for (const character of characters) {
    const organizationId = membershipByCharacter.get(character.id);
    const members = organizationId ? membersByOrganization.get(organizationId) : null;
    if (members) members.push(character);
    else unassigned.push(character);
  }

  for (const [index, organization] of organizations.entries()) {
    const x = groupX(index);
    const y = groupY(index);
    groups.push({
      id: organization.id,
      label: organization.name,
      kind: "organization",
      x,
      y,
      width: CELL_WIDTH - 22,
      height: CELL_HEIGHT - 20,
    });
    nodes.push({
      id: organization.id,
      name: organization.name,
      kind: "organization",
      groupId: organization.id,
      x: x + (CELL_WIDTH - 22) / 2,
      y: y + 62,
    });
    for (const [memberIndex, character] of (membersByOrganization.get(organization.id) ?? []).entries()) {
      nodes.push({
        id: character.id,
        name: character.name,
        kind: "character",
        groupId: organization.id,
        x: x + 138 + (memberIndex % 2) * 220,
        y: y + 155 + Math.floor(memberIndex / 2) * 62,
      });
    }
  }

  const organizationRows = Math.ceil(organizations.length / COLUMN_COUNT);
  let height = MARGIN * 2 + organizationRows * CELL_HEIGHT;
  if (unassigned.length) {
    const x = MARGIN;
    const y = MARGIN + organizationRows * CELL_HEIGHT;
    groups.push({
      id: "__unassigned_characters__",
      label: "所属组织未登记",
      kind: "unassigned",
      x,
      y,
      width: CELL_WIDTH * COLUMN_COUNT - 22,
      height: 320,
    });
    for (const [index, character] of unassigned.entries()) {
      nodes.push({
        id: character.id,
        name: character.name,
        kind: "character",
        groupId: "__unassigned_characters__",
        x: x + 180 + (index % 4) * 290,
        y: y + 150 + Math.floor(index / 4) * 88,
      });
    }
    height += 340;
  }

  return {
    nodes,
    groups,
    edges,
    unlinked,
    width: MARGIN * 2 + CELL_WIDTH * COLUMN_COUNT,
    height,
  };
}

export function relationFilterOptions(edges: RelationshipEdge[]): Array<{value: RelationshipFilter; label: string}> {
  const options: Array<{value: RelationshipFilter; label: string}> = [
    {value: "core", label: "人物关系与组织归属"},
    {value: "all", label: "全部关系"},
    {value: "person", label: "人物关系"},
    {value: "membership", label: "组织归属"},
    {value: "organization", label: "组织之间"},
  ];
  const exactTypes = [...new Set(edges.map((edge) => edge.relationType))].sort((left, right) => left.localeCompare(right, "zh-CN"));
  for (const relationType of exactTypes) {
    if (relationType === "member_of" || relationType === "relationship") continue;
    const value: RelationshipFilter = `type:${relationType}`;
    options.push({value, label: relationType});
  }
  return options;
}

export function matchesRelationshipFilter(
  edge: RelationshipEdge,
  filter: RelationshipFilter,
): boolean {
  if (filter === "all") return true;
  if (filter === "core") return edge.category === "person" || edge.category === "membership";
  if (filter.startsWith("type:")) return edge.relationType === filter.slice(5);
  return edge.category === filter;
}

export function statusLabel(status: string | null): string {
  if (!status) return "状态未标注";
  const labels: Record<string, string> = {
    cooperative: "合作",
    tense: "存在分歧",
    parent_of: "母子公司关系",
  };
  return labels[status] ?? "状态待确认";
}
