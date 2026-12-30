"use client";

import Link from "next/link";
import {useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent} from "react";

import {
  CharacterArchiveRecord,
  createArchiveRecord,
} from "../character-archive/archive-model";
import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CanonEntityDetailResponse, CanonEntitySummary} from "../../lib/api/types";
import {
  buildRelationshipGraph,
  matchesRelationshipFilter,
  relationFilterOptions,
  statusLabel,
  type RelationshipCharacterSource,
  type RelationshipEdge,
  type RelationshipFilter,
  type RelationshipGraphModel,
  type RelationshipNode,
  type RelationshipOrganizationSource,
  type UnlinkedRelationship,
} from "./relationship-model";
import styles from "./RelationshipGraph.module.css";

const INITIAL_VIEW = {x: 0, y: 0, scale: 1};
const MIN_SCALE = 0.22;
const MAX_SCALE = 2.4;
const PERSON_RELATION_DASHES = ["", "8 5", "2 4", "12 4 2 4", "3 4 10 4", "16 5"];

type ViewTransform = typeof INITIAL_VIEW;
type ViewMode = "global" | "single";
type OrganizationFilter = "" | "__unassigned__" | string;

interface GraphData {
  model: RelationshipGraphModel;
  characters: Map<string, CharacterArchiveRecord>;
  organizations: Map<string, RelationshipOrganizationSource>;
}

interface PointerGesture {
  kind: "pan" | "node";
  pointerId: number;
  startPoint: {x: number; y: number};
  startView: ViewTransform;
  nodeId?: string;
  startNode?: {x: number; y: number};
}

function messageForError(error: unknown): string {
  if (error instanceof ApiClientError) return error.payload.error.message;
  return "暂时无法读取公开人物关系资料，请确认 Studio 服务运行正常。";
}

function toCharacterSource(record: CharacterArchiveRecord): RelationshipCharacterSource {
  return {
    id: record.id,
    name: record.name,
    aliases: record.aliases,
    summary: record.summary,
    occupation: record.occupation,
    socialConnections: record.profile.life?.social_connections ?? [],
    canonRelationships: record.detail.relationships,
    provenance: record.detail.provenance,
  };
}

function toArchiveSummary(detail: CanonEntityDetailResponse): CanonEntitySummary {
  const character = detail.sections.character;
  return {
    entity_id: detail.entity_id,
    entity_type: detail.entity_type,
    name: character?.display_name || detail.name,
    aliases: character?.aliases ?? detail.aliases,
    summary: detail.summary,
    tags: detail.tags,
    relation_count: detail.relationships.length,
    visibility: detail.visibility,
    playable: character?.profile.gameplay?.playable ?? null,
    rarity: character?.profile.gameplay?.rarity ?? null,
  };
}

async function loadGraphData(): Promise<GraphData> {
  // These Canon routes return public entities only; Combat Designer roster reads
  // can add private character-guide context and are intentionally not used here.
  const [characterList, organizationList] = await Promise.all([
    apiClient.listCanonEntities({type: "character"}),
    apiClient.listCanonEntities({type: "faction"}),
  ]);
  const [characterDetails, organizationDetails] = await Promise.all([
    Promise.all(characterList.entities.map((item) => apiClient.getCanonEntity(item.entity_id))),
    Promise.all(organizationList.entities.map((item) => apiClient.getCanonEntity(item.entity_id))),
  ]);

  const characterRecords = new Map<string, CharacterArchiveRecord>();
  const characterSources: RelationshipCharacterSource[] = [];
  for (const detail of characterDetails) {
    if (detail.entity_type !== "character" || !detail.sections.character) continue;
    const record = createArchiveRecord(toArchiveSummary(detail), detail);
    characterRecords.set(record.id, record);
    characterSources.push(toCharacterSource(record));
  }

  const organizations = new Map<string, RelationshipOrganizationSource>();
  const organizationSources: RelationshipOrganizationSource[] = [];
  for (const detail of organizationDetails) {
    const section = detail.sections.faction;
    if (detail.entity_type !== "faction" || !section) continue;
    const source: RelationshipOrganizationSource = {
      id: detail.entity_id,
      name: section.display_name || detail.name,
      description: section.core_function.description || detail.summary,
      status: section.status,
      canonRelationships: detail.relationships,
      provenance: detail.provenance,
    };
    organizations.set(source.id, source);
    organizationSources.push(source);
  }

  return {
    model: buildRelationshipGraph(characterSources, organizationSources),
    characters: characterRecords,
    organizations,
  };
}

function clampScale(scale: number): number {
  return Math.max(MIN_SCALE, Math.min(MAX_SCALE, scale));
}

function fitView(nodes: RelationshipNode[], width: number, height: number): ViewTransform {
  if (nodes.length === 0) return INITIAL_VIEW;
  const padding = 72;
  const minX = Math.min(...nodes.map((node) => node.x - (node.kind === "character" ? 38 : 45)));
  const maxX = Math.max(...nodes.map((node) => node.x + (node.kind === "character" ? 38 : 45)));
  const minY = Math.min(...nodes.map((node) => node.y - 54));
  const maxY = Math.max(...nodes.map((node) => node.y + 54));
  const contentWidth = Math.max(1, maxX - minX);
  const contentHeight = Math.max(1, maxY - minY);
  const scale = clampScale(Math.min((width - padding * 2) / contentWidth, (height - padding * 2) / contentHeight, 1.15));
  return {
    x: (width - contentWidth * scale) / 2 - minX * scale,
    y: (height - contentHeight * scale) / 2 - minY * scale,
    scale,
  };
}

function pointInSvg(
  svg: SVGSVGElement,
  clientX: number,
  clientY: number,
): {x: number; y: number} | null {
  const matrix = svg.getScreenCTM();
  if (!matrix) return null;
  const point = svg.createSVGPoint();
  point.x = clientX;
  point.y = clientY;
  const local = point.matrixTransform(matrix.inverse());
  return {x: local.x, y: local.y};
}

function edgeLabel(edge: RelationshipEdge): string {
  if (edge.category === "membership") return "所属组织";
  if (edge.category === "organization") return "组织关系";
  return edge.relationType || "人物关系";
}

function edgeStatus(edge: RelationshipEdge): string {
  if (edge.status) return statusLabel(edge.status);
  return edge.category === "organization" ? "关系状态未标注" : "状态字段未提供";
}

function organizationStatusLabel(status: string | null): string {
  if (!status) return "状态未标注";
  const labels: Record<string, string> = {
    active: "正常运作",
    planned: "规划中",
    inactive: "暂不活动",
  };
  return labels[status.toLowerCase()] ?? "状态待确认";
}

function relationshipPath(
  edge: RelationshipEdge,
  nodes: Map<string, RelationshipNode>,
  offset: number,
): string | null {
  const source = nodes.get(edge.sourceId);
  const target = nodes.get(edge.targetId);
  if (!source || !target) return null;

  const dx = target.x - source.x;
  const dy = target.y - source.y;
  const length = Math.hypot(dx, dy);
  if (length < 1) {
    const radius = source.kind === "character" ? 43 : 52;
    return `M ${source.x - 18} ${source.y - 28} C ${source.x - radius} ${source.y - 86}, ${source.x + radius} ${source.y - 86}, ${source.x + 18} ${source.y - 28}`;
  }

  const ux = dx / length;
  const uy = dy / length;
  const sourceRadius = source.kind === "character" ? 31 : 34;
  const targetRadius = target.kind === "character" ? 31 : 34;
  const startX = source.x + ux * sourceRadius;
  const startY = source.y + uy * sourceRadius;
  const endX = target.x - ux * targetRadius;
  const endY = target.y - uy * targetRadius;
  const controlX = (startX + endX) / 2 - uy * offset;
  const controlY = (startY + endY) / 2 + ux * offset;
  return `M ${startX} ${startY} Q ${controlX} ${controlY} ${endX} ${endY}`;
}

function edgeOffsets(edges: RelationshipEdge[]): Map<string, number> {
  const grouped = new Map<string, RelationshipEdge[]>();
  for (const edge of edges) {
    const pair = [edge.sourceId, edge.targetId].sort().join("|");
    const group = grouped.get(pair) ?? [];
    group.push(edge);
    grouped.set(pair, group);
  }
  const offsets = new Map<string, number>();
  for (const group of grouped.values()) {
    const byDirection = new Map<string, RelationshipEdge[]>();
    for (const edge of group) {
      const direction = edge.sourceId + "→" + edge.targetId;
      const directedGroup = byDirection.get(direction) ?? [];
      directedGroup.push(edge);
      byDirection.set(direction, directedGroup);
    }
    for (const directedGroup of byDirection.values()) {
      directedGroup.forEach((edge, index) => offsets.set(edge.id, 20 + index * 16));
    }
  }
  return offsets;
}

function PortraitPlaceholder({name}: {name: string}) {
  return (
    <>
      <circle className={styles.portraitRing} r="25" />
      <text className={styles.portraitInitial} textAnchor="middle" dominantBaseline="central">
        {name.slice(0, 1) || "?"}
      </text>
    </>
  );
}

function RelationshipDetails({
  edge,
  model,
}: {
  edge: RelationshipEdge;
  model: RelationshipGraphModel;
}) {
  const sourceNode = model.nodes.find((node) => node.id === edge.sourceId);
  const targetNode = model.nodes.find((node) => node.id === edge.targetId);
  if (!sourceNode || !targetNode) return null;
  const references = edge.sourceReferences.filter((reference) => reference.trim());
  return (
    <section className={styles.detailContent} aria-label="关系详情">
      <p className={styles.detailEyebrow}>关系记录</p>
      <h2>{edgeLabel(edge)}</h2>
      <div className={styles.relationParties}>
        <PartyLink node={sourceNode} />
        <span className={styles.directionArrow} aria-label="单向关系">→</span>
        <PartyLink node={targetNode} />
      </div>
      <InfoRow label="关系类型" value={edgeLabel(edge)} />
      <InfoRow label="关系方向" value={`${sourceNode.name} → ${targetNode.name}（单向记录）`} />
      <InfoRow label="资料状态" value={edgeStatus(edge)} />
      <div className={styles.detailBlock}>
        <span>关系描述</span>
        <p>{edge.description || "当前 Canon 未提供关系描述。"}</p>
      </div>
      <div className={styles.detailBlock}>
        <span>来源依据</span>
        <p>{edge.sourceLabel}{references.length ? ` · ${references.join("、")}` : " · Canon 未附具体来源引用"}</p>
      </div>
    </section>
  );
}

function PartyLink({node}: {node: RelationshipNode}) {
  const href = node.kind === "character"
    ? "/archive/" + encodeURIComponent(node.id)
    : "/canon/" + encodeURIComponent(node.id);
  return <Link className={styles.partyLink} href={href}>{node.name}</Link>;
}

function InfoRow({label, value}: {label: string; value: string}) {
  return <div className={styles.infoRow}><span>{label}</span><strong>{value || "尚未登记"}</strong></div>;
}

function UnlinkedRelationshipCard({item}: {item: UnlinkedRelationship}) {
  return (
    <article className={styles.unlinkedCard}>
      <div><strong>{item.relationType || "人物关系"}</strong><span>{item.targetSpecified ? "目标不在当前公开图谱" : "未绑定具体角色"}</span></div>
      <p>{item.description || "Canon 未提供关系描述。"}</p>
      <small>{item.status ? statusLabel(item.status) : "状态字段未提供"}</small>
    </article>
  );
}

function CharacterDetails({
  node,
  record,
  model,
  onSelectEdge,
}: {
  node: RelationshipNode;
  record: CharacterArchiveRecord;
  model: RelationshipGraphModel;
  onSelectEdge: (edgeId: string) => void;
}) {
  const directEdges = model.edges.filter((edge) => edge.sourceId === node.id || edge.targetId === node.id);
  const unlinked = model.unlinked.filter((item) => item.sourceId === node.id);
  const roleLabels = record.profile.identity?.roles ?? [];
  return (
    <section className={styles.detailContent} aria-label="人物详情">
      <div className={styles.detailHero}>
        <div className={styles.detailAvatar} role="img" aria-label="暂无公开头像，使用占位图">{record.name.slice(0, 1) || "?"}</div>
        <div><p className={styles.detailEyebrow}>角色档案</p><h2>{record.name}</h2></div>
      </div>
      <InfoRow label="身份" value={record.occupation ?? "身份资料未登记"} />
      {roleLabels.length > 0 && <InfoRow label="角色职责" value={roleLabels.join("、")} />}
      <InfoRow label="所属组织" value={record.factionName ?? "Canon 未登记所属组织"} />
      {record.summary && <div className={styles.detailBlock}><span>人物介绍</span><p>{record.summary}</p></div>}
      <div className={styles.detailActions}>
        <Link className={styles.primaryLink} href={"/archive/" + encodeURIComponent(record.id)}>打开角色图鉴</Link>
        <Link className={styles.secondaryLink} href={"/relationships?character_id=" + encodeURIComponent(record.id)}>查看单角色关系图</Link>
      </div>

      <div className={styles.relationshipListHeading}><h3>已登记的直接关系</h3><span>{directEdges.length}</span></div>
      {directEdges.length ? (
        <div className={styles.directRelationList}>
          {directEdges.map((edge) => {
            const otherId = edge.sourceId === node.id ? edge.targetId : edge.sourceId;
            const other = model.nodes.find((item) => item.id === otherId);
            const outgoing = edge.sourceId === node.id;
            return (
              <button type="button" className={styles.directRelation} key={edge.id} onClick={() => onSelectEdge(edge.id)}>
                <span className={styles.relationDirection}>{outgoing ? "指向" : "指向当前角色"}</span>
                <strong>{edgeLabel(edge)} · {other?.name ?? "关系对象"}</strong>
                <small>{edgeStatus(edge)}</small>
                {edge.description && <p>{edge.description}</p>}
              </button>
            );
          })}
        </div>
      ) : <p className={styles.emptyDetail}>暂无指向当前公开角色或组织的关系记录。</p>}

      {unlinked.length > 0 && (
        <>
          <div className={styles.relationshipListHeading}><h3>未绑定具体图谱对象的关系记录</h3><span>{unlinked.length}</span></div>
          <div className={styles.directRelationList}>{unlinked.map((item) => <UnlinkedRelationshipCard key={item.id} item={item} />)}</div>
        </>
      )}
    </section>
  );
}

function OrganizationDetails({
  node,
  organization,
  model,
  data,
  onSelectEdge,
}: {
  node: RelationshipNode;
  organization: RelationshipOrganizationSource;
  model: RelationshipGraphModel;
  data: GraphData;
  onSelectEdge: (edgeId: string) => void;
}) {
  const members = model.edges.filter((edge) => edge.category === "membership" && edge.targetId === node.id);
  const related = model.edges.filter((edge) => edge.category === "organization" && (edge.sourceId === node.id || edge.targetId === node.id));
  return (
    <section className={styles.detailContent} aria-label="组织详情">
      <p className={styles.detailEyebrow}>组织档案</p>
      <h2>{organization.name}</h2>
      {organization.status && <InfoRow label="组织状态" value={organizationStatusLabel(organization.status)} />}
      <div className={styles.detailBlock}><span>组织简介</span><p>{organization.description || "Canon 未提供组织简介。"}</p></div>
      <Link className={styles.primaryLink} href={"/canon/" + encodeURIComponent(organization.id)}>打开组织 Canon</Link>
      <div className={styles.relationshipListHeading}><h3>Canon 明确登记的成员</h3><span>{members.length}</span></div>
      {members.length ? (
        <div className={styles.memberList}>
          {members.map((edge) => {
            const character = data.characters.get(edge.sourceId);
            if (!character) return null;
            return <Link href={"/archive/" + encodeURIComponent(character.id)} key={edge.id}>{character.name}</Link>;
          })}
        </div>
      ) : <p className={styles.emptyDetail}>当前公开 Canon 未登记成员。</p>}
      {related.length > 0 && (
        <>
          <div className={styles.relationshipListHeading}><h3>组织间关系</h3><span>{related.length}</span></div>
          <div className={styles.directRelationList}>{related.map((edge) => <button className={styles.directRelation} type="button" key={edge.id} onClick={() => onSelectEdge(edge.id)}><strong>{edgeLabel(edge)}</strong><small>{edgeStatus(edge)}</small>{edge.description && <p>{edge.description}</p>}</button>)}</div>
        </>
      )}
    </section>
  );
}

export function RelationshipGraph({initialCharacterId = null}: {initialCharacterId?: string | null}) {
  const [data, setData] = useState<GraphData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchNotice, setSearchNotice] = useState<string | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(initialCharacterId);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [organizationFilter, setOrganizationFilter] = useState<OrganizationFilter>("");
  const [relationshipFilter, setRelationshipFilter] = useState<RelationshipFilter>("core");
  const [viewMode, setViewMode] = useState<ViewMode>(initialCharacterId ? "single" : "global");
  const [positions, setPositions] = useState<Record<string, {x: number; y: number}>>({});
  const [view, setView] = useState<ViewTransform>(INITIAL_VIEW);
  const gesture = useRef<PointerGesture | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const detailRef = useRef<HTMLElement | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setSearchNotice(null);
    try {
      const loaded = await loadGraphData();
      setData(loaded);
      setPositions({});
      let nodesToFit = loaded.model.nodes;
      if (initialCharacterId && loaded.characters.has(initialCharacterId)) {
        setSelectedNodeId(initialCharacterId);
        setViewMode("single");
        const connected = new Set([initialCharacterId]);
        for (const edge of loaded.model.edges) {
          if (edge.sourceId === initialCharacterId) connected.add(edge.targetId);
          if (edge.targetId === initialCharacterId) connected.add(edge.sourceId);
        }
        nodesToFit = loaded.model.nodes.filter((node) => connected.has(node.id));
      } else if (initialCharacterId) {
        setSelectedNodeId(null);
        setViewMode("global");
        setSearchNotice("链接中的角色未出现在当前公开 Canon，已打开全局关系图。");
      }
      window.requestAnimationFrame(() => setView(fitView(nodesToFit, loaded.model.width, loaded.model.height)));
    } catch (caught) {
      setError(messageForError(caught));
    } finally {
      setLoading(false);
    }
  }, [initialCharacterId]);

  useEffect(() => {
    let active = true;
    queueMicrotask(() => { if (active) void load(); });
    return () => { active = false; };
  }, [load]);

  const nodeById = useMemo(() => new Map(data?.model.nodes.map((node) => [node.id, node]) ?? []), [data]);
  const organizationForCharacter = useMemo(() => {
    const result = new Map<string, string>();
    for (const edge of data?.model.edges ?? []) {
      if (edge.category === "membership" && !result.has(edge.sourceId)) result.set(edge.sourceId, edge.targetId);
    }
    return result;
  }, [data]);

  const baseNodes = useMemo(() => {
    const nodes = data?.model.nodes ?? [];
    if (!organizationFilter) return nodes;
    if (organizationFilter === "__unassigned__") {
      return nodes.filter((node) => node.kind === "character" && !organizationForCharacter.has(node.id));
    }
    return nodes.filter((node) => node.id === organizationFilter || organizationForCharacter.get(node.id) === organizationFilter);
  }, [data, organizationFilter, organizationForCharacter]);

  const baseNodeIds = useMemo(() => new Set(baseNodes.map((node) => node.id)), [baseNodes]);
  const baseEdges = useMemo(
    () => (data?.model.edges ?? []).filter((edge) =>
      baseNodeIds.has(edge.sourceId)
      && baseNodeIds.has(edge.targetId)
      && matchesRelationshipFilter(edge, relationshipFilter),
    ),
    [data, baseNodeIds, relationshipFilter],
  );

  const visibleNodeIds = useMemo(() => {
    if (viewMode !== "single" || !selectedNodeId) return baseNodeIds;
    const visible = new Set([selectedNodeId]);
    for (const edge of baseEdges) {
      if (edge.sourceId === selectedNodeId) visible.add(edge.targetId);
      if (edge.targetId === selectedNodeId) visible.add(edge.sourceId);
    }
    return visible;
  }, [baseNodeIds, baseEdges, viewMode, selectedNodeId]);

  const visibleNodes = useMemo(() => baseNodes.filter((node) => visibleNodeIds.has(node.id)), [baseNodes, visibleNodeIds]);
  const visibleEdges = useMemo(
    () => baseEdges.filter((edge) => visibleNodeIds.has(edge.sourceId) && visibleNodeIds.has(edge.targetId)),
    [baseEdges, visibleNodeIds],
  );
  const visibleGroups = useMemo(
    () => (data?.model.groups ?? []).filter((group) => visibleNodes.some((node) => node.groupId === group.id)),
    [data, visibleNodes],
  );
  const currentViewNodes = useMemo(
    () => visibleNodes.map((node) => ({...node, ...(positions[node.id] ?? {})})),
    [visibleNodes, positions],
  );
  const viewNodesById = useMemo(() => new Map(currentViewNodes.map((node) => [node.id, node])), [currentViewNodes]);
  const filterOptions = useMemo(() => relationFilterOptions(data?.model.edges ?? []), [data]);
  const personRelationTypes = useMemo(
    () => [...new Set((data?.model.edges ?? []).filter((edge) => edge.category === "person").map((edge) => edge.relationType))]
      .sort((left, right) => left.localeCompare(right, "zh-CN")),
    [data],
  );
  const personRelationStyleIndex = useMemo(
    () => new Map(personRelationTypes.map((relationType, index) => [relationType, index % PERSON_RELATION_DASHES.length])),
    [personRelationTypes],
  );
  const offsets = useMemo(() => edgeOffsets(visibleEdges), [visibleEdges]);
  const selectedEdge = data?.model.edges.find((edge) => edge.id === selectedEdgeId) ?? null;
  const selectedNode = selectedNodeId ? nodeById.get(selectedNodeId) ?? null : null;
  const selectedCharacter = selectedNode?.kind === "character" ? data?.characters.get(selectedNode.id) ?? null : null;
  const selectedOrganization = selectedNode?.kind === "organization" ? data?.organizations.get(selectedNode.id) ?? null : null;
  const allCharacterCount = data?.characters.size ?? 0;
  const allOrganizationCount = data?.organizations.size ?? 0;

  const centerOnNodes = useCallback((nodes: RelationshipNode[]) => {
    if (!data) return;
    setView(fitView(
      nodes.map((node) => ({...node, ...(positions[node.id] ?? {})})),
      data.model.width,
      data.model.height,
    ));
  }, [data, positions]);

  const selectNode = useCallback((nodeId: string) => {
    setSelectedNodeId(nodeId);
    setSelectedEdgeId(null);
    if (viewMode === "single" && data) {
      const connected = new Set([nodeId]);
      for (const edge of baseEdges) {
        if (edge.sourceId === nodeId) connected.add(edge.targetId);
        if (edge.targetId === nodeId) connected.add(edge.sourceId);
      }
      centerOnNodes(data.model.nodes.filter((node) => connected.has(node.id)));
    }
  }, [viewMode, data, baseEdges, centerOnNodes]);

  const locateCharacter = useCallback(() => {
    if (!data) return;
    const query = searchQuery.trim().toLocaleLowerCase();
    if (!query) {
      setSearchNotice(null);
      return;
    }
    const records = [...data.characters.values()];
    const matchText = (record: CharacterArchiveRecord, value: string) =>
      [record.id, record.name, ...record.aliases].some(
        (candidate) => typeof candidate === "string" && candidate.toLocaleLowerCase().includes(value),
      );
    const exactMatch = records.find((record) =>
      [record.id, record.name, ...record.aliases].some(
        (value) => typeof value === "string" && value.toLocaleLowerCase() === query,
      ),
    );
    const partialMatches = records.filter((record) => matchText(record, query));
    const match = exactMatch ?? (partialMatches.length === 1 ? partialMatches[0] : null);
    if (!match) {
      setSearchNotice(partialMatches.length > 1
        ? "匹配到多个角色，请输入更完整的名称、别名或角色 ID。"
        : "当前公开角色 Canon 中没有匹配的角色。");
      return;
    }
    setSearchNotice(null);
    setOrganizationFilter("");
    setSelectedNodeId(match.id);
    setSelectedEdgeId(null);
    const direct = new Set([match.id]);
    for (const edge of data.model.edges.filter((candidate) => matchesRelationshipFilter(candidate, relationshipFilter))) {
      if (edge.sourceId === match.id) direct.add(edge.targetId);
      if (edge.targetId === match.id) direct.add(edge.sourceId);
    }
    centerOnNodes(data.model.nodes.filter((node) => direct.has(node.id)));
  }, [data, searchQuery, relationshipFilter, centerOnNodes]);

  const onOrganizationFilterChange = (value: string) => {
    setOrganizationFilter(value);
    setSelectedEdgeId(null);
    if (selectedNodeId && value) {
      const selected = data?.model.nodes.find((node) => node.id === selectedNodeId);
      const selectionMatches = selected?.kind === "character"
        ? value === "__unassigned__"
          ? !organizationForCharacter.has(selectedNodeId)
          : organizationForCharacter.get(selectedNodeId) === value
        : selected?.id === value;
      if (!selectionMatches) {
        setSelectedNodeId(null);
        setViewMode("global");
      }
    }
    if (!data) return;
    const nextNodes = data.model.nodes.filter((node) => {
      if (!value) return true;
      if (value === "__unassigned__") return node.kind === "character" && !organizationForCharacter.has(node.id);
      return node.id === value || organizationForCharacter.get(node.id) === value;
    });
    centerOnNodes(nextNodes);
  };

  const onRelationshipFilterChange = (value: RelationshipFilter) => {
    setRelationshipFilter(value);
    setSelectedEdgeId(null);
    if (!data) return;
    const nextEdges = data.model.edges.filter((edge) =>
      matchesRelationshipFilter(edge, value)
      && baseNodeIds.has(edge.sourceId)
      && baseNodeIds.has(edge.targetId),
    );
    if (viewMode === "single" && selectedNodeId) {
      const connected = new Set([selectedNodeId]);
      for (const edge of nextEdges) {
        if (edge.sourceId === selectedNodeId) connected.add(edge.targetId);
        if (edge.targetId === selectedNodeId) connected.add(edge.sourceId);
      }
      centerOnNodes(data.model.nodes.filter((node) => connected.has(node.id)));
    }
  };

  const toggleViewMode = (mode: ViewMode) => {
    if (!data) return;
    if (mode === "single" && !selectedNodeId) return;
    setViewMode(mode);
    if (mode === "global") {
      const nodes = data.model.nodes.filter((node) => {
        if (!organizationFilter) return true;
        if (organizationFilter === "__unassigned__") return node.kind === "character" && !organizationForCharacter.has(node.id);
        return node.id === organizationFilter || organizationForCharacter.get(node.id) === organizationFilter;
      });
      centerOnNodes(nodes);
    } else if (selectedNodeId) {
      const connected = new Set([selectedNodeId]);
      for (const edge of baseEdges) {
        if (edge.sourceId === selectedNodeId) connected.add(edge.targetId);
        if (edge.targetId === selectedNodeId) connected.add(edge.sourceId);
      }
      centerOnNodes(data.model.nodes.filter((node) => connected.has(node.id)));
    }
  };

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const zoom = (event: WheelEvent) => {
      if (event.ctrlKey || event.metaKey) return;
      const local = pointInSvg(svg, event.clientX, event.clientY);
      if (!local) return;
      event.preventDefault();
      setView((current) => {
        const scale = clampScale(current.scale * Math.exp(-event.deltaY * 0.001));
        const ratio = scale / current.scale;
        return {
          scale,
          x: local.x - (local.x - current.x) * ratio,
          y: local.y - (local.y - current.y) * ratio,
        };
      });
    };
    // React's passive wheel handler also scrolls the page. Limit cancellation to the mounted canvas.
    svg.addEventListener("wheel", zoom, {passive: false});
    return () => svg.removeEventListener("wheel", zoom);
  }, [data, loading, error]);

  const startCanvasPan = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (event.button !== 0) return;
    const target = event.target as Element;
    if (target.closest("[data-graph-interactive='true']")) return;
    const point = pointInSvg(event.currentTarget, event.clientX, event.clientY);
    if (!point) return;
    gesture.current = {kind: "pan", pointerId: event.pointerId, startPoint: point, startView: view};
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const startNodeDrag = (event: ReactPointerEvent<SVGGElement>, node: RelationshipNode) => {
    event.stopPropagation();
    if (event.button !== 0) return;
    const svg = event.currentTarget.ownerSVGElement;
    if (!svg) return;
    const point = pointInSvg(svg, event.clientX, event.clientY);
    if (!point) return;
    const position = positions[node.id] ?? {x: node.x, y: node.y};
    gesture.current = {
      kind: "node",
      pointerId: event.pointerId,
      startPoint: point,
      startView: view,
      nodeId: node.id,
      startNode: position,
    };
    svg.setPointerCapture(event.pointerId);
    setSelectedNodeId(node.id);
    setSelectedEdgeId(null);
  };

  const moveGesture = (event: ReactPointerEvent<SVGSVGElement>) => {
    const active = gesture.current;
    if (!active || active.pointerId !== event.pointerId) return;
    const point = pointInSvg(event.currentTarget, event.clientX, event.clientY);
    if (!point) return;
    if (active.kind === "pan") {
      setView({
        ...active.startView,
        x: active.startView.x + point.x - active.startPoint.x,
        y: active.startView.y + point.y - active.startPoint.y,
      });
      return;
    }
    if (active.nodeId && active.startNode) {
      const dx = (point.x - active.startPoint.x) / active.startView.scale;
      const dy = (point.y - active.startPoint.y) / active.startView.scale;
      setPositions((current) => ({
        ...current,
        [active.nodeId as string]: {x: active.startNode!.x + dx, y: active.startNode!.y + dy},
      }));
    }
  };

  const endGesture = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (gesture.current?.pointerId === event.pointerId) gesture.current = null;
  };

  const zoomBy = (factor: number) => {
    if (!data) return;
    const nextScale = clampScale(view.scale * factor);
    const centerX = data.model.width / 2;
    const centerY = data.model.height / 2;
    const worldX = (centerX - view.x) / view.scale;
    const worldY = (centerY - view.y) / view.scale;
    setView({scale: nextScale, x: centerX - worldX * nextScale, y: centerY - worldY * nextScale});
  };

  const resetLayout = () => {
    if (!data) return;
    setPositions({});
    setSelectedEdgeId(null);
    setView(fitView(visibleNodes, data.model.width, data.model.height));
  };

  const personCount = data?.model.edges.filter((edge) => edge.category === "person").length ?? 0;
  const membershipCount = data?.model.edges.filter((edge) => edge.category === "membership").length ?? 0;
  const organizationRelationCount = data?.model.edges.filter((edge) => edge.category === "organization").length ?? 0;

  return (
    <main className={styles.relationshipShell}>
      <header className={styles.pageHeader}>
        <div>
          <p className={styles.kicker}>人物档案 · RELATIONSHIP ATLAS</p>
          <h1>角色关系图谱</h1>
          <p>仅呈现公开 Canon 已登记的人物与组织关系。箭头保留原始记录方向，未绑定具体角色的描述不会被补成连线。</p>
        </div>
        <div className={styles.headerActions}>
          <Link href="/archive">返回角色图鉴</Link>
          <button type="button" onClick={() => void load()} disabled={loading}>重新读取</button>
        </div>
      </header>

      {loading && <div className={styles.statePanel} role="status">正在读取公开角色与组织 Canon…</div>}
      {error && (
        <div className={styles.errorPanel} role="alert">
          <div><strong>关系图谱暂时无法打开</strong><p>{error}</p></div>
          <button type="button" onClick={() => void load()}>重试</button>
        </div>
      )}

      {!loading && !error && data && (
        <>
          <section className={styles.filterBar} aria-label="图谱搜索与筛选">
            <label className={styles.searchField}>
              <span>搜索角色并定位</span>
              <input
                aria-label="搜索角色"
                list="relationship-character-options"
                value={searchQuery}
                onChange={(event) => {
                  setSearchQuery(event.target.value);
                  setSearchNotice(null);
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.nativeEvent.isComposing) locateCharacter();
                }}
                placeholder="输入角色名称、别名或 ID"
              />
              <datalist id="relationship-character-options">
                {[...data.characters.values()].map((record) => <option key={record.id} value={record.name}>{record.id}</option>)}
              </datalist>
            </label>
            <button className={styles.locateButton} type="button" onClick={locateCharacter}>定位</button>
            <label className={styles.filterField}>
              <span>所属组织</span>
              <select aria-label="按组织筛选" value={organizationFilter} onChange={(event) => onOrganizationFilterChange(event.target.value)}>
                <option value="">全部组织</option>
                <option value="__unassigned__">所属组织未登记</option>
                {[...data.organizations.values()].map((organization) => <option value={organization.id} key={organization.id}>{organization.name}</option>)}
              </select>
            </label>
            <label className={styles.filterField}>
              <span>关系类型</span>
              <select aria-label="按关系类型筛选" value={relationshipFilter} onChange={(event) => onRelationshipFilterChange(event.target.value as RelationshipFilter)}>
                {filterOptions.map((option) => <option value={option.value} key={option.value}>{option.label}</option>)}
              </select>
            </label>
            <div className={styles.viewToggle} role="group" aria-label="图谱视图">
              <button type="button" aria-pressed={viewMode === "global"} onClick={() => toggleViewMode("global")}>全局关系图</button>
              <button type="button" aria-pressed={viewMode === "single"} disabled={!selectedNodeId || !data.characters.has(selectedNodeId)} onClick={() => toggleViewMode("single")}>单角色视图</button>
            </div>
          </section>
          {searchNotice && <p className={styles.searchNotice} role="status">{searchNotice}</p>}
          {(selectedNode || selectedEdge) && (
            <button className={styles.detailJump} type="button" onClick={() => {
              detailRef.current?.focus({preventScroll: true});
              detailRef.current?.scrollIntoView({block: "start"});
            }}>
              查看{selectedEdge ? "所选关系" : selectedNode?.name}详情 ↓
            </button>
          )}

          <div className={styles.workspace}>
            <section className={styles.graphPanel} aria-label="关系图画布">
              <div className={styles.graphToolbar}>
                <span>{allCharacterCount} 位角色 · {allOrganizationCount} 个组织 · {data.model.edges.length} 条已登记连线</span>
                <div>
                  <button type="button" aria-label="缩小图谱" onClick={() => zoomBy(0.82)}>−</button>
                  <output aria-label="当前缩放比例">{Math.round(view.scale * 100)}%</output>
                  <button type="button" aria-label="放大图谱" onClick={() => zoomBy(1.22)}>+</button>
                  <button type="button" onClick={() => centerOnNodes(visibleNodes)}>适配画布</button>
                  <button type="button" onClick={resetLayout}>重置布局</button>
                </div>
              </div>
              <div className={styles.canvasWrap}>
                <svg
                  ref={svgRef}
                  className={styles.graphCanvas}
                  data-testid="relationship-graph-canvas"
                  viewBox={`0 0 ${data.model.width} ${data.model.height}`}
                  data-zoom={view.scale.toFixed(2)}
                  aria-label="角色与组织关系图；拖动节点可调整布局，拖动空白区域可平移，滚轮可缩放。"
                  onPointerDown={startCanvasPan}
                  onPointerMove={moveGesture}
                  onPointerUp={endGesture}
                  onPointerCancel={endGesture}
                >
                  <defs>
                    <marker id="arrow-person" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" className={styles.arrowPerson} /></marker>
                    <marker id="arrow-membership" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" className={styles.arrowMembership} /></marker>
                    <marker id="arrow-organization" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" className={styles.arrowOrganization} /></marker>
                  </defs>
                  <rect className={styles.canvasBackground} x="0" y="0" width={data.model.width} height={data.model.height} />
                  <g data-testid="relationship-graph-transform" transform={`translate(${view.x} ${view.y}) scale(${view.scale})`}>
                    {visibleGroups.map((group) => (
                      <g key={group.id} aria-label={group.label}>
                        <rect className={group.kind === "organization" ? styles.organizationGroup : styles.unassignedGroup} x={group.x} y={group.y} width={group.width} height={group.height} rx="18" />
                        <text className={styles.groupLabel} x={group.x + 18} y={group.y + 28}>{group.label}</text>
                      </g>
                    ))}
                    {visibleEdges.map((edge) => {
                      const relatedToNode = selectedNodeId && (edge.sourceId === selectedNodeId || edge.targetId === selectedNodeId);
                      const faded = selectedEdgeId ? edge.id !== selectedEdgeId : Boolean(selectedNodeId && !relatedToNode);
                      const path = relationshipPath(edge, viewNodesById, offsets.get(edge.id) ?? 0);
                      if (!path) return null;
                      return (
                        <path
                          key={edge.id}
                          className={[styles.edge, edgeClass(edge.category), faded ? styles.faded : "", selectedEdgeId === edge.id ? styles.selectedEdge : ""].filter(Boolean).join(" ")}
                          d={path}
                          strokeDasharray={edge.category === "person" ? PERSON_RELATION_DASHES[personRelationStyleIndex.get(edge.relationType) ?? 0] || undefined : undefined}
                          markerEnd={`url(#arrow-${edge.category})`}
                          aria-label={`${edgeLabel(edge)}：${nodeById.get(edge.sourceId)?.name ?? "未知"} → ${nodeById.get(edge.targetId)?.name ?? "未知"}`}
                          data-testid={`relationship-edge-${edge.id}`}
                          data-edge-source={edge.sourceId}
                          data-edge-target={edge.targetId}
                          tabIndex={0}
                          role="button"
                          onClick={(event) => {event.stopPropagation(); setSelectedEdgeId(edge.id);}}
                          onKeyDown={(event) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault();
                              setSelectedEdgeId(edge.id);
                            }
                          }}
                        >
                          <title>{edgeLabel(edge)} · {edgeStatus(edge)} · {edge.description ?? "Canon 未提供描述"}</title>
                        </path>
                      );
                    })}
                    {visibleEdges.map((edge) => {
                      const path = relationshipPath(edge, viewNodesById, offsets.get(edge.id) ?? 0);
                      if (!path) return null;
                      return (
                        <path
                          key={`hit-${edge.id}`}
                          className={styles.edgeHitTarget}
                          d={path}
                          data-graph-interactive="true"
                          data-edge-source={edge.sourceId}
                          data-edge-target={edge.targetId}
                          data-testid={`relationship-edge-hit-${edge.id}`}
                          onPointerDown={(event) => event.stopPropagation()}
                          onClick={(event) => {event.stopPropagation(); setSelectedEdgeId(edge.id);}}
                        />
                      );
                    })}
                    {visibleEdges.filter((edge) => edge.id === selectedEdgeId).map((edge) => {
                      const path = relationshipPath(edge, viewNodesById, offsets.get(edge.id) ?? 0);
                      if (!path) return null;
                      return <text className={styles.edgeLabel} key={`label-${edge.id}`}><textPath href={`#edge-path-${edge.id}`} startOffset="50%">{edgeLabel(edge)}</textPath></text>;
                    })}
                    {visibleEdges.map((edge) => {
                      const path = relationshipPath(edge, viewNodesById, offsets.get(edge.id) ?? 0);
                      if (!path) return null;
                      const relatedToNode = selectedNodeId && (edge.sourceId === selectedNodeId || edge.targetId === selectedNodeId);
                      const faded = selectedEdgeId ? edge.id !== selectedEdgeId : Boolean(selectedNodeId && !relatedToNode);
                      return <path id={`edge-path-${edge.id}`} key={`label-path-${edge.id}`} d={path} className={[styles.edgeLabelPath, faded ? styles.faded : ""].filter(Boolean).join(" ")} />;
                    })}
                    {visibleNodes.map((node) => {
                      const position = viewNodesById.get(node.id) ?? node;
                      const selected = selectedNodeId === node.id;
                      const edgeSelected = selectedEdge && (selectedEdge.sourceId === node.id || selectedEdge.targetId === node.id);
                      const faded = Boolean(selectedEdgeId && !edgeSelected) || Boolean(selectedNodeId && !selected && !visibleEdges.some((edge) => (edge.sourceId === selectedNodeId || edge.targetId === selectedNodeId) && (edge.sourceId === node.id || edge.targetId === node.id)));
                      return (
                        <g
                          key={node.id}
                          className={[styles.node, node.kind === "organization" ? styles.organizationNode : styles.characterNode, selected ? styles.selectedNode : "", faded ? styles.faded : ""].filter(Boolean).join(" ")}
                          data-graph-interactive="true"
                          data-testid={`relationship-node-${node.id}`}
                          data-node-id={node.id}
                          transform={`translate(${position.x} ${position.y})`}
                          role="button"
                          tabIndex={0}
                          aria-label={`查看${node.kind === "character" ? "角色" : "组织"}：${node.name}`}
                          onPointerDown={(event) => startNodeDrag(event, node)}
                          onClick={() => selectNode(node.id)}
                          onKeyDown={(event) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault();
                              selectNode(node.id);
                            }
                          }}
                        >
                          {node.kind === "character" ? (
                            <>
                              <circle className={styles.characterHalo} r="34" />
                              <PortraitPlaceholder name={node.name} />
                              <text className={styles.nodeLabel} textAnchor="middle" y="54">{node.name}</text>
                            </>
                          ) : (
                            <>
                              <path className={styles.organizationShape} d="M 0 -34 L 30 -17 L 30 17 L 0 34 L -30 17 L -30 -17 Z" />
                              <text className={styles.organizationInitial} textAnchor="middle" dominantBaseline="central">{node.name.slice(0, 1)}</text>
                              <text className={styles.nodeLabel} textAnchor="middle" y="54">{node.name}</text>
                            </>
                          )}
                        </g>
                      );
                    })}
                  </g>
                </svg>
                <div className={styles.canvasHint}>拖动节点调整位置 · 拖动空白区域平移 · 滚轮缩放</div>
              </div>
              <div className={styles.legend} aria-label="关系图例">
                <span><i className={styles.personLegend} />人物关系</span>
                <span><i className={styles.membershipLegend} />组织归属</span>
                <span><i className={styles.organizationLegend} />组织间关系</span>
                {personRelationTypes.map((relationType) => {
                  const dash = PERSON_RELATION_DASHES[personRelationStyleIndex.get(relationType) ?? 0];
                  return <span className={styles.typeLegend} key={relationType}><svg viewBox="0 0 30 6" aria-hidden="true"><line x1="0" y1="3" x2="30" y2="3" stroke="var(--accent-strong)" strokeWidth="2" strokeDasharray={dash || undefined} /></svg>{relationType}</span>;
                })}
                <span className={styles.directionLegend}>箭头表示记录方向</span>
              </div>
            </section>

            <aside className={styles.detailPanel} ref={detailRef} tabIndex={-1} aria-label="节点与关系详情">
              <div className={styles.detailPanelHeading}><span>档案详情</span><small>{selectedEdge ? "关系" : selectedNode?.kind === "organization" ? "组织" : selectedNode ? "角色" : "待选择"}</small></div>
              {selectedEdge && data.model.edges.some((edge) => edge.id === selectedEdge.id) ? (
                <RelationshipDetails edge={selectedEdge} model={data.model} />
              ) : selectedCharacter && selectedNode ? (
                <CharacterDetails node={selectedNode} record={selectedCharacter} model={data.model} onSelectEdge={setSelectedEdgeId} />
              ) : selectedOrganization && selectedNode ? (
                <OrganizationDetails node={selectedNode} organization={selectedOrganization} model={data.model} data={data} onSelectEdge={setSelectedEdgeId} />
              ) : (
                <div className={styles.emptyDetailPanel}>
                  <div className={styles.emptyMark} aria-hidden="true">关系</div>
                  <strong>选择一个角色或关系</strong>
                  <p>人物之间的箭头只保留 Canon 已记录的方向。未绑定角色 ID 的关系描述会列在角色档案中，不会被画成连线。</p>
                  <div className={styles.dataSummary}>
                    <span>{allCharacterCount} 位角色</span>
                    <span>{allOrganizationCount} 个组织</span>
                    <span>{personCount} 条人物关系</span>
                    <span>{membershipCount} 条组织归属</span>
                    <span>{organizationRelationCount} 条组织关系</span>
                  </div>
                  <p className={styles.portraitNote}>当前公开资源未提供角色立绘，节点使用统一占位图。</p>
                </div>
              )}
            </aside>
          </div>
        </>
      )}
    </main>
  );
}

function edgeClass(category: RelationshipEdge["category"]): string {
  if (category === "membership") return styles.edgeMembership;
  if (category === "organization") return styles.edgeOrganization;
  return styles.edgePerson;
}
