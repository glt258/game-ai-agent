"use client";

import Link from "next/link";
import {useEffect, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CanonEntityDetailResponse, CanonEntityListResponse, CanonEntitySummary, CanonEntityType} from "../../lib/api/types";
import {canonicalEntityHref, canonEntityTypeLabel} from "../canon/CanonicalEntityLink";
import styles from "./ReferencePanel.module.css";

const MAX_REFERENCES = 60;

type Filters = {query: string; type: CanonEntityType | ""};
type PanelProps = {ids: string[]; onChange: (ids: string[]) => void; disabled: boolean};

function Field({label, value}: {label: string; value?: string | string[] | null}) {
  if (!value?.length) return null;
  return (
    <div>
      <dt>{label}</dt>
      <dd>{Array.isArray(value) ? value.join("、") : value}</dd>
    </div>
  );
}

function ReferenceDetail({detail}: {detail: CanonEntityDetailResponse}) {
  const {character, faction, lore, story, ...records} = detail.sections;
  const registry = records.case ?? records.incident ?? records.project;
  const profile = character?.profile;
  const connections = profile?.life?.social_connections ?? [];
  const membership = detail.relationships.find((relation) =>
    relation.available && relation.relation_type === "member_of" && relation.target_entity_type === "faction",
  );

  return (
    <div className={styles.detail}>
      <dl>
        <Field label="别名" value={detail.aliases} />
        {character && <>
          <Field label="职业" value={character.occupation} />
          <Field label="所属组织" value={membership?.target_name} />
          <Field label="身份" value={profile?.identity?.roles} />
          <Field label="职责" value={profile?.identity?.responsibilities} />
          <Field label="第一印象" value={character.first_impression} />
          <Field label="有限偏置" value={profile?.ability?.rule || (profile?.ability?.status === "none"
            ? "角色档案未登记超自然能力" : "公开资料未提供偏置规则")} />
          <Field label="触发条件" value={profile?.ability?.trigger} />
          <Field label="偏置边界" value={profile?.ability?.limitation} />
          <Field label="风险" value={profile?.ability?.risks} />
          <Field label="说话方式" value={profile?.agent_profile?.speech_style} />
          <Field label="个人矛盾" value={profile?.narrative?.personal_conflict} />
          {connections.length > 0 && <div>
            <dt>人物关系</dt>
            <dd><ul>{connections.map((connection, index) => <li key={index}>
              <strong>{connection.type}</strong>　{connection.description}
            </li>)}</ul></dd>
          </div>}
        </>}
        {faction && <>
          <Field label="公开身份" value={faction.public_identity.description} />
          <Field label="主要职能" value={faction.core_function.description} />
          <Field label="公众认知" value={faction.public_reputation.description} />
          <Field label="组织文化" value={faction.member_profile.culture} />
        </>}
        <Field label="设定内容" value={lore?.statement} />
        <Field label="说明" value={registry?.description} />
        <Field label="地点" value={story?.district_name} />
        <Field label="故事前提" value={story?.premise} />
        {story && story.objective_facts.length > 0 && <div>
          <dt>已确认事实</dt>
          <dd><ol>{story.objective_facts.map((fact, index) => <li key={index}>{fact}</li>)}</ol></dd>
        </div>}
      </dl>
      <Link href={canonicalEntityHref(detail.entity_id)} target="_blank" rel="noopener noreferrer">
        新标签页查看完整资料 ↗
      </Link>
    </div>
  );
}

type RowProps = {
  id: string;
  summary?: CanonEntitySummary;
  resolveMissing?: boolean;
  bound: boolean;
  disabled: boolean;
  onToggle: () => void;
};

function ReferenceRow({id, summary, resolveMissing, bound, disabled, onToggle}: RowProps) {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<CanonEntityDetailResponse | null>(null);
  const [error, setError] = useState("");
  // The search endpoint returns at most 100 summaries. Absence there does not invalidate a saved ID.
  const needsDetail = !detail && !error && (open || (resolveMissing && !summary));
  useEffect(() => {
    if (!needsDetail) return;
    let active = true;
    void apiClient.getCanonEntity(id).then((response) => {
      if (!active) return;
      if (response.entity_id !== id || response.visibility !== "public") {
        setError("无法核对公开资料，请重试。");
        return;
      }
      setDetail(response);
    }).catch((caught: unknown) => {
      if (!active) return;
      setError(caught instanceof ApiClientError && caught.statusCode === 404
        ? "未找到这条公开资料。"
        : "资料详情读取失败。");
    });
    return () => { active = false; };
  }, [id, needsDetail]);

  const entry = detail ?? summary;
  const name = entry?.name || id;
  return (
    <li className={styles.row}>
      <div className={styles.line}>
        <button
          type="button"
          className={styles.name}
          aria-expanded={open}
          aria-label={`查看 ${name}`}
          onClick={() => setOpen(!open)}
        >
          <span>{name}</span>
          {entry && <small>{canonEntityTypeLabel(entry.entity_type)}</small>}
        </button>
        <button
          type="button"
          className={bound ? styles.remove : styles.add}
          aria-label={`${bound ? "解除绑定" : "绑定"} ${name}`}
          disabled={disabled || (!bound && !!error)}
          onClick={onToggle}
        >
          {bound ? "解除" : "绑定"}
        </button>
      </div>
      {!bound && !open && <p className={styles.snippet}>{summary?.summary}</p>}
      {error && <p role="alert" className={styles.error}>
        {error}<button type="button" onClick={() => { setOpen(true); setError(""); }}>重试</button>
      </p>}
      {needsDetail && <p role="status" className={styles.hint}>正在读取资料…</p>}
      {open && detail && <ReferenceDetail detail={detail} />}
    </li>
  );
}

export function ReferencePanel({ids, onChange, disabled}: PanelProps) {
  const [filters, setFilters] = useState<Filters>({query: "", type: ""});
  const [list, setList] = useState<CanonEntityListResponse | null>(null);
  const [known, setKnown] = useState(new Map<string, CanonEntitySummary>());
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const full = ids.length >= MAX_REFERENCES;

  useEffect(() => {
    let active = true;
    const query = filters.query.trim();
    const timer = window.setTimeout(() => {
      void apiClient.listCanonEntities({q: query, type: filters.type || undefined}).then((result) => {
        if (!active) return;
        setList(result);
        setKnown((previous) => {
          const next = new Map(previous);
          for (const item of result.entities) next.set(item.entity_id, item);
          return next;
        });
        setState("ready");
      }).catch(() => {
        if (active) setState("error");
      });
    }, query ? 200 : 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [filters]);

  function search(next: Filters) {
    setState("loading");
    setFilters(next);
  }

  const available = list?.entities.filter((entry) => !ids.includes(entry.entity_id));
  return (
    <div className={styles.panel}>
      <section aria-label="已绑定资料">
        <div className={styles.heading}>
          <h3>已绑定</h3>
          <span aria-live="polite">{ids.length} / {MAX_REFERENCES}</span>
        </div>
        {!ids.length && <p className={styles.hint}>绑定的资料会随草稿一起保存。</p>}
        {full && <p className={styles.hint}>已达上限，解除绑定后可添加新资料。</p>}
        <ul className={styles.bound}>
          {ids.map((id) => (
            <ReferenceRow
              key={id}
              id={id}
              summary={known.get(id)}
              resolveMissing={!!list || state === "error"}
              bound
              disabled={disabled}
              onToggle={() => onChange(ids.filter((item) => item !== id))}
            />
          ))}
        </ul>
      </section>
      <section aria-label="公开设定">
        <div className={styles.heading}>
          <h3>公开设定</h3>
          <span>只读</span>
        </div>
        <div className={styles.filters}>
          <input
            type="search"
            maxLength={300}
            aria-label="搜索设定资料"
            placeholder="名称、别名或标签"
            value={filters.query}
            onChange={(event) => search({...filters, query: event.target.value})}
          />
          <select
            aria-label="设定类型"
            value={filters.type}
            onChange={(event) => search({...filters, type: event.target.value as Filters["type"]})}
          >
            <option value="">全部类型</option>
            {list?.entity_types.map((type) => <option key={type} value={type}>{canonEntityTypeLabel(type)}</option>)}
          </select>
        </div>
        {state === "loading" && <p role="status" className={styles.hint}>正在查找资料…</p>}
        {state === "error" && <p role="alert" className={styles.error}>
          公开设定读取失败。<button type="button" onClick={() => search({...filters})}>重试</button>
        </p>}
        {state === "ready" && <>
          {!available?.length && <p role="status" className={styles.hint}>
            {list?.entities.length ? "匹配的资料已全部绑定。" : "没有匹配的资料，试试其他名称或类型。"}
          </p>}
          <ul>
            {available?.map((entry) => (
              <ReferenceRow
                key={entry.entity_id}
                id={entry.entity_id}
                summary={entry}
                bound={false}
                disabled={disabled || full}
                onToggle={() => onChange([...ids, entry.entity_id])}
              />
            ))}
          </ul>
        </>}
      </section>
    </div>
  );
}
