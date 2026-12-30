"use client";

import {useCallback, useEffect, useState} from "react";
import Link from "next/link";
import {useSearchParams} from "next/navigation";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CanonEntityDetailResponse} from "../../lib/api/types";
import {CanonicalEntityLink, isCanonEntityType} from "./CanonicalEntityLink";

function display(value: string | null | undefined, fallback = "未提供") {
  return value?.trim() ? value : fallback;
}

function statusLabel(value: string | null | undefined) {
  const labels: Record<string, string> = {
    public: "公开资料",
    active: "有效",
    inactive: "已停用",
    linked: "已关联",
  };
  return value ? labels[value.toLowerCase()] ?? "已标注" : "未标注";
}

function relationLabel(value: string) {
  const labels: Record<string, string> = {
    member_of: "所属组织",
    located_in: "所在地点",
    related_to: "相关资料",
    supports: "支持",
    opposes: "对立",
    part_of: "组成部分",
    leads: "负责",
    created_by: "创作者",
  };
  return labels[value.toLowerCase()] ?? "关联资料";
}

function sourceTypeLabel(value: string) {
  const labels: Record<string, string> = {
    official: "官方资料",
    wiki: "世界观条目",
    document: "项目文档",
    record: "正式记录",
  };
  return labels[value.toLowerCase()] ?? "参考来源";
}

function TagList({items}: {items: string[]}) {
  return items.length ? <div className="tag-row">{items.map((item) => <span className="tag" key={item}>{item}</span>)}</div> : <span className="field-value muted">未提供</span>;
}

function Field({name, value}: {name: string; value: string | null | undefined}) {
  return <div className="field-card"><p className="field-name">{name}</p><p className={`field-value ${value ? "" : "muted"}`}>{display(value)}</p></div>;
}

function ErrorPanel({error, onRetry}: {error: ApiClientError; onRetry: () => void}) {
  return <div className="notice" role="alert"><strong>暂时无法读取这条世界观资料</strong><p>{error.payload.error.message}</p><details><summary>技术详情</summary><p>{error.payload.error.code}</p></details><div className="reference-actions"><button className="button-secondary" onClick={onRetry}>重试</button></div></div>;
}

function DetailBody({detail}: {detail: CanonEntityDetailResponse}) {
  const faction = detail.sections.faction;
  const lore = detail.sections.lore;
  const character = detail.sections.character;
  const story = detail.sections.story;
  const registry = detail.sections.project ?? detail.sections.case ?? detail.sections.incident;
  return <div className="stack">
    <div className="field-card full"><p className="field-name">资料摘要</p><p className="field-value">{detail.summary}</p></div>
    {faction && <><div className="detail-section-heading"><h2>组织资料</h2></div><div className="field-grid"><Field name="组织类型" value={faction.faction_type} /><Field name="状态" value={statusLabel(faction.status)} /><Field name="主要职能" value={faction.core_function.description} /><Field name="公开身份" value={faction.public_identity.description} /><Field name="公众认知" value={faction.public_reputation.description} /><div className="field-card"><p className="field-name">成员角色</p><TagList items={faction.member_profile.typical_roles} /></div><Field name="招募背景" value={faction.member_profile.recruitment_description} /><Field name="组织文化" value={faction.member_profile.culture} /></div></>}
    {lore && <><div className="detail-section-heading"><h2>世界设定</h2></div><div className="field-grid"><Field name="标题" value={lore.title} /><Field name="资料层级" value={lore.canon_level} /><Field name="类别" value={lore.category} /><Field name="敏感度" value={lore.sensitivity} /><Field name="设定内容" value={lore.statement} /></div></>}
    {character && <><div className="detail-section-heading"><h2>正式角色资料</h2></div><div className="field-grid"><Field name="职业" value={character.occupation} /><Field name="战斗定位" value={character.combat_role} /><Field name="第一印象" value={character.first_impression} /><Field name="公众认知" value={character.public_reputation} />{character.faction_id && <div className="field-card"><p className="field-name">所属组织</p><CanonicalEntityLink entity_id={character.faction_id} entity_type="faction" display_name={character.faction_id} /></div>}</div></>}
    {registry && <><div className="detail-section-heading"><h2>登记资料</h2></div><div className="field-grid"><Field name="名称" value={registry.name} /><Field name="状态" value={statusLabel(registry.status)} /><Field name="说明" value={registry.description} /></div></>}
    {story && <><div className="detail-section-heading"><h2>故事设定</h2></div><div className="field-grid"><Field name="Canon 状态" value={statusLabel(story.canon_status)} /><Field name="地点" value={[story.city_id, story.district_name].filter(Boolean).join(" · ")} /><Field name="故事前提" value={story.premise} /></div><div className="field-card full"><p className="field-name">已确认事实</p><ol className="list">{story.objective_facts.map((item) => <li key={item}>{item}</li>)}</ol></div></>}
    <div className="field-card full"><p className="field-name">标签</p><TagList items={detail.tags} /></div>
    <div className="detail-section-heading"><h2>关联资料</h2><span className="workspace-meta">关系方向按世界观来源保留。</span></div>
    {detail.relationships.length ? <div className="relationship-list">{detail.relationships.map((relation) => <article className="field-card relationship-card" key={`${relation.relation_type}:${relation.target_entity_id}`}><div className="audit-row"><span>{relation.direction === "outgoing" ? "关联" : "被关联"} · {relationLabel(relation.relation_type)}</span><strong>{statusLabel(relation.status)}</strong></div>{relation.available && isCanonEntityType(relation.target_entity_type) ? <CanonicalEntityLink entity_id={relation.target_entity_id} entity_type={relation.target_entity_type} display_name={relation.target_name} /> : <p className="field-value">{relation.target_name || "未命名世界观记录"}</p>}{relation.description && <p className="field-value muted">{relation.description}</p>}<details><summary>技术详情</summary><p>关系类型：{relation.relation_type}</p><p>目标记录 ID：{relation.target_entity_id}</p></details></article>)}</div> : <div className="empty-state compact-empty"><div><strong>暂无关联资料</strong><span>这条世界观资料没有可浏览的关联记录。</span></div></div>}
    <div className="detail-section-heading"><h2>资料来源</h2></div>
    {detail.provenance.length ? <div className="stack">{detail.provenance.map((source, index) => <article className="field-card" key={`${source.source_type}:${index}`}><div className="audit-row"><span>来源类型</span><strong>{sourceTypeLabel(source.source_type)}</strong></div>{source.references.length > 0 && <details><summary>技术详情 · 来源引用</summary><p>{source.references.join(", ")}</p></details>}</article>)}</div> : <div className="field-value muted">没有公开的来源记录。</div>}
    <details><summary>技术详情</summary><div className="field-grid"><Field name="资料类型" value={detail.entity_type} /><Field name="可见范围" value={detail.visibility} /><Field name="Canon 记录 ID" value={detail.entity_id} /><Field name="API Schema" value={detail.schema_version} /><Field name="别名" value={detail.aliases.join(", ")} /></div><pre>{JSON.stringify(detail, null, 2)}</pre></details>
  </div>;
}

export function CanonEntityDetail({entityId}: {entityId: string}) {
  const params = useSearchParams();
  const [detail, setDetail] = useState<CanonEntityDetailResponse | null>(null);
  const [error, setError] = useState<ApiClientError | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    void apiClient.getCanonEntity(entityId).then(setDetail).catch((caught: unknown) => {
      setError(caught instanceof ApiClientError ? caught : new ApiClientError({error: {code: "CANON_DETAIL_ERROR", message: "The Canon entity could not be loaded.", stage: "frontend", retryable: true, details: {}, audit: null}}, 0));
    }).finally(() => setLoading(false));
  }, [entityId]);

  useEffect(() => { void Promise.resolve().then(() => load()); }, [load]);

  return <main className="canon-shell canon-detail-shell"><Link className="button-ghost reference-back" href={params.size ? "/canon?" + params.toString() : "/canon"}>← 返回世界观资料</Link>{loading && <div className="reference-loading loading" role="status"><span className="loading-dot" />正在读取资料…</div>}{error && <ErrorPanel error={error} onRetry={load} />}{detail && !loading && !error && <><header className="reference-detail-header"><div><p className="workspace-kicker">正式世界观资料</p><h1 className="workspace-title">{detail.name || "未命名世界观记录"}</h1></div></header><DetailBody detail={detail} /></>}</main>;
}
