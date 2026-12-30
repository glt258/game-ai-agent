"use client";

import {FormEvent, useEffect, useRef, useState} from "react";
import {useSearchParams} from "next/navigation";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {ReferenceCharacterDetailResponse, ReferenceCharacterListResponse} from "../../lib/api/types";

type RequestState = "loading" | "ready" | "error";
type DetailTab = "overview" | "facts" | "abilities" | "combat" | "sources";

const tabs: Array<{id: DetailTab; label: string}> = [
  {id: "overview", label: "角色概览"},
  {id: "facts", label: "角色资料"},
  {id: "abilities", label: "技能资料"},
  {id: "combat", label: "战斗分析"},
  {id: "sources", label: "参考来源"},
];

const verificationLabels: Record<string, string> = {
  verified: "来源已核实",
  partially_verified: "部分来源已核实",
  unverified: "来源尚未核实",
  conflicted: "来源信息有冲突",
};

const roleLabels: Record<string, string> = {
  on_field_dps: "站场输出",
  off_field_dps: "后台输出",
  burst_dps: "爆发输出",
  support: "辅助",
  sustain: "生存",
  control: "控制",
  hybrid: "复合定位",
  unknown: "未分类",
};

const sourceTypeLabels: Record<string, string> = {
  official: "官方资料",
  wiki: "百科资料",
  database: "资料库",
  media: "媒体资料",
  guide: "攻略资料",
  video: "视频资料",
  other: "其他来源",
};

const sourceReliabilityLabels: Record<string, string> = {
  primary: "一手来源",
  secondary: "二手来源",
  tertiary: "整理资料",
  unknown: "来源级别未确认",
};

const combatValueLabels: Record<string, string> = {
  melee: "近战",
  ranged: "远程",
  hybrid: "近远兼具",
  variable: "视情况而定",
  low: "低",
  medium: "中",
  high: "高",
  unknown: "未分类",
};

function display(value: string | null | undefined, fallback = "未提供") {
  return value?.trim() ? value : fallback;
}

function localizedStatus(value: string | null | undefined, labels: Record<string, string>, fallback = "待确认") {
  return value ? labels[value.toLowerCase()] ?? fallback : fallback;
}

function localizedCombatValue(value: string | null | undefined) {
  if (!value) return "未提供";
  return combatValueLabels[value.toLowerCase()] ?? value;
}

function ErrorPanel({error, onRetry}: {error: ApiClientError; onRetry: () => void}) {
  return (
    <div className="notice" role="alert">
      <strong>暂时无法读取外部参考资料</strong>
      <p>{error.payload.error.message}</p>
      <details><summary>技术详情</summary><p>{error.payload.error.code}</p></details>
      <div className="reference-actions"><button className="button-secondary" onClick={onRetry}>重试</button></div>
    </div>
  );
}

function TagList({items, empty = "未提供"}: {items: string[]; empty?: string}) {
  return items.length ? <div className="tag-row">{items.map((item) => <span className="tag" key={item}>{item}</span>)}</div> : <span className="field-value muted">{empty}</span>;
}

function Field({name, value}: {name: string; value: string | null | undefined}) {
  return <div className="field-card"><p className="field-name">{name}</p><p className={`field-value ${value ? "" : "muted"}`}>{display(value)}</p></div>;
}

function DetailPanel({detail}: {detail: ReferenceCharacterDetailResponse}) {
  const [activeTab, setActiveTab] = useState<DetailTab>("overview");
  const {identity, facts, abilities, combat_analysis, sources, metadata} = detail;
  const analysis = combat_analysis?.combat;

  return (
    <section className="reference-detail" aria-labelledby="reference-detail-title">
      <div className="reference-detail-header">
        <div>
          <p className="workspace-kicker">外部游戏角色参考</p>
          <h1 id="reference-detail-title" className="workspace-title">{identity.canonical_name || "未命名参考角色"}</h1>
          <p className="workspace-meta">{identity.game_name} · 只读参考资料，不属于我的作品</p>
        </div>
        <div className="reference-localized" aria-label="其他语言名称">
          {Object.entries(identity.localized_names).map(([language, name]) => <span className="tag" key={language}>{language}: {name}</span>)}
        </div>
      </div>
      <div className="tabs" role="tablist" aria-label="参考角色资料标签">
        {tabs.map((tab) => <button key={tab.id} className="tab" role="tab" aria-selected={activeTab === tab.id} onClick={() => setActiveTab(tab.id)}>{tab.label}</button>)}
      </div>

      <div className="tab-panel">
        {activeTab === "overview" && <div className="stack">
          <div className="field-grid">
            <Field name="所属游戏" value={identity.game_name} />
            <Field name="版本" value={identity.release?.version} />
            <Field name="上线日期" value={identity.release?.date} />
            <Field name="原作稀有度" value={identity.rarity?.native_value === null || identity.rarity?.native_value === undefined ? null : String(identity.rarity.native_value)} />
            <Field name="资料核实情况" value={localizedStatus(metadata.verification_status, verificationLabels)} />
          </div>
          <div className="field-card full"><p className="field-name">资料内容</p><p className="field-value">角色信息：可查看 · 技能：{abilities.length ? "有资料" : "暂无结构化资料"} · 战斗分析：{combat_analysis ? "有资料" : "暂无资料"} · 来源：{sources.length ? "有资料" : "暂无资料"}</p></div>
          <details><summary>技术详情</summary><div className="field-grid"><Field name="参考资料 ID" value={detail.reference_id} /><Field name="外部游戏 ID" value={identity.game_id} /><Field name="原作角色 ID" value={identity.native_character_id} /><Field name="资料 Schema" value={`${metadata.facts_schema_version} · ${metadata.analysis_schema_version ?? "无分析 Schema"} · ${metadata.sources_schema_version}`} /></div><pre>{JSON.stringify(detail, null, 2)}</pre></details>
        </div>}

        {activeTab === "facts" && <div className="stack">
          <div className="field-grid">
            <Field name="所属组织" value={facts.narrative.faction} />
            <Field name="职业" value={facts.narrative.occupation} />
            <Field name="公开身份" value={facts.narrative.public_identity} />
            <div className="field-card"><p className="field-name">关联组织</p><TagList items={facts.narrative.affiliations} /></div>
          </div>
          {Object.keys(facts.combat.native_taxonomy).length > 0 && <details><summary>原作战斗分类</summary><div className="stack compact-stack">{Object.entries(facts.combat.native_taxonomy).map(([key, value]) => <div className="audit-row" key={key}><span>{key}</span><strong>{Array.isArray(value) ? value.join(", ") : value}</strong></div>)}</div></details>}
          <div className="field-grid">
            <div className="field-card"><p className="field-name">官方视觉标签</p><TagList items={facts.presentation.official_visual_tags} /></div>
            <div className="field-card"><p className="field-name">角色关键词</p><TagList items={facts.presentation.official_character_keywords} /></div>
          </div>
        </div>}

        {activeTab === "abilities" && <div className="stack">
          {abilities.length ? abilities.map((ability) => <article className="field-card" key={ability.ability_id}><div className="audit-row"><span>{ability.native_name || "未命名技能"}</span><strong>{ability.native_category}</strong></div><p className="field-value muted">{display(ability.description_summary)}</p><details><summary>技术详情</summary><p>技能资料 ID：{ability.ability_id}</p><p>归一分类：{ability.normalized_category ?? "未分类"}</p></details></article>) : <div className="empty-state compact-empty"><div><strong>这条资料没有结构化技能信息</strong><span>当前外部参考库没有提供可展示的技能条目。</span></div></div>}
        </div>}

        {activeTab === "combat" && <div className="stack">
          {!analysis ? <div className="empty-state compact-empty"><div><strong>暂无战斗分析</strong><span>这条资料有基础信息，但没有结构化战斗分析。</span></div></div> : <>
            <div className="field-grid">
              <div className="field-card"><p className="field-name">战斗定位</p><TagList items={analysis.normalized_roles.map((item) => localizedStatus(item, roleLabels))} /></div>
              <div className="field-card"><p className="field-name">原作定位</p><TagList items={analysis.combat_roles} /></div>
              <Field name="攻击距离" value={localizedCombatValue(analysis.attack_range)} />
              <Field name="站场时间" value={localizedCombatValue(analysis.field_time)} />
              <Field name="操作难度" value={localizedCombatValue(analysis.execution_difficulty)} />
              <Field name="队伍依赖" value={localizedCombatValue(analysis.team_dependency)} />
            </div>
            <div className="field-grid">
              <div className="field-card"><p className="field-name">伤害方式</p><TagList items={analysis.damage_patterns} /></div>
              <div className="field-card"><p className="field-name">核心机制</p><TagList items={analysis.core_mechanics} /></div>
            </div>
            <div className="field-card full"><p className="field-name">主要循环</p><p className="field-value">{display(analysis.primary_loop.summary)}</p><ol className="list">{analysis.primary_loop.steps.map((step) => <li key={step}>{step}</li>)}</ol></div>
          </>}
        </div>}

        {activeTab === "sources" && <div className="stack">
          {sources.length ? sources.map((source) => <article className="field-card" key={source.source_id}><div className="audit-row"><span>{localizedStatus(source.source_type, sourceTypeLabels, "其他来源")} · {localizedStatus(source.reliability, sourceReliabilityLabels, "来源级别未确认")}</span><strong>{display(source.title, source.publisher ?? "未命名来源")}</strong></div><div className="audit-row"><span>语言</span><strong>{display(source.language)}</strong></div><div className="audit-row"><span>版本</span><strong>{display(source.version_context)}</strong></div><a className="reference-source-link" href={source.url} target="_blank" rel="noopener noreferrer">打开公开来源 ↗</a><details><summary>技术详情</summary><p>{source.source_id}</p></details></article>) : <div className="empty-state compact-empty"><div><strong>暂无参考来源</strong><span>这条资料没有可公开展示的来源链接。</span></div></div>}
        </div>}
      </div>
      {metadata.warnings.length > 0 && <details><summary>资料说明</summary><p className="context-notice" role="note">{metadata.warnings.join(" · ")}</p></details>}
      <p className="context-notice" role="note">此页资料来自外部游戏角色参考库，只用于查阅和比较；作品请前往「我的作品」。</p>
    </section>
  );
}

export function ReferenceCharactersBrowser() {
  const params = useSearchParams();
  const q = params.get("q") ?? "";
  const ip = params.get("ip") ?? "";
  const role = params.get("combat_role") ?? "";
  // A fresh collection owns each committed search, so a slow response cannot replace newer results.
  return <ReferenceCollection key={JSON.stringify([q, ip, role])} initialQuery={q} initialIp={ip}
    initialRole={role} selectedId={params.get("reference")} />;
}

function ReferenceCollection({initialQuery, initialIp, initialRole, selectedId}: {
  initialQuery: string; initialIp: string; initialRole: string; selectedId: string | null;
}) {
  const [list, setList] = useState<ReferenceCharacterListResponse | null>(null);
  const [listState, setListState] = useState<RequestState>("loading");
  const [listError, setListError] = useState<ApiClientError | null>(null);
  const [listAttempt, setListAttempt] = useState(0);
  const [query, setQuery] = useState(initialQuery);
  const [ip, setIp] = useState(initialIp);
  const [role, setRole] = useState(initialRole);
  const previousSelection = useRef(selectedId);

  useEffect(() => {
    let active = true;
    const load = async () => {
      if (!active) return;
      try {
        const response = await apiClient.listReferenceCharacters({q: initialQuery, ip: initialIp, combat_role: initialRole});
        if (!active) return;
        setList(response);
        setListState("ready");
      } catch (caught) {
        if (!active) return;
        setListError(caught instanceof ApiClientError ? caught : new ApiClientError({error: {code: "REFERENCE_LIST_ERROR", message: "参考角色资料读取失败。", stage: "frontend", retryable: true, details: {}, audit: null}}, 0));
        setListState("error");
      }
    };
    queueMicrotask(load);
    return () => { active = false; };
  }, [initialQuery, initialIp, initialRole, listAttempt]);

  useEffect(() => {
    if (selectedId) {
      previousSelection.current = selectedId;
      return;
    }
    if (!previousSelection.current || !list) return;
    const card = document.querySelector<HTMLButtonElement>(`[data-reference-id="${CSS.escape(previousSelection.current)}"]`);
    previousSelection.current = null;
    card?.focus({preventScroll: true});
    card?.scrollIntoView({block: "nearest"});
  }, [selectedId, list]);

  function updateFilters(q: string, game: string, combatRole: string) {
    const url = new URL(window.location.href);
    for (const [key, value] of [["q", q], ["ip", game], ["combat_role", combatRole]]) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    window.history.replaceState(null, "", url);
    if (q === initialQuery && game === initialIp && combatRole === initialRole && listState === "error") {
      retryList();
    }
  }

  function retryList() {
    setListState("loading");
    setListAttempt((n) => n + 1);
  }

  const submitFilters = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    updateFilters(query.trim(), ip.trim(), role);
  };

  function openDetail(referenceId: string) {
    const url = new URL(window.location.href);
    url.searchParams.set("reference", referenceId);
    window.history.pushState({fromReferenceList: true}, "", url);
  }

  function resetFilters() {
    setQuery("");
    setIp("");
    setRole("");
    updateFilters("", "", "");
  }

  return (
    <main className="reference-shell">
      <header className="reference-header"><div><p className="workspace-kicker">参考角色库</p><h1 className="workspace-title">外部游戏角色参考</h1><p className="workspace-meta">只读查阅其他游戏的角色资料，用于比较和创作参考。这里不是你的作品，浏览不会创建或修改作品。</p></div></header>
      {selectedId ? <ReferenceDetail key={selectedId} id={selectedId} /> : <>
        <form className="reference-filters" onSubmit={submitFilters}>
          <label className="reference-search"><span className="section-label">搜索角色</span><input aria-label="搜索角色" className="draft-input" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="名称、游戏或所属组织" /></label>
          <label><span className="section-label">游戏</span><input aria-label="按游戏筛选" className="draft-input" value={ip} onChange={(event) => setIp(event.target.value)} placeholder="输入游戏名称" /></label>
          <label><span className="section-label">战斗定位</span><select aria-label="按战斗定位筛选" className="draft-input" value={role} onChange={(event) => setRole(event.target.value)}><option value="">全部定位</option><option value="on_field_dps">站场输出</option><option value="off_field_dps">后台输出</option><option value="burst_dps">爆发输出</option><option value="support">辅助</option><option value="sustain">生存</option><option value="control">控制</option><option value="hybrid">复合定位</option></select></label>
          <div className="reference-filter-actions"><button className="button-primary" type="submit">搜索</button><button className="button-secondary" type="button" onClick={resetFilters}>清除条件</button></div>
        </form>
        {listState === "loading" && <div className="reference-loading loading" role="status"><span className="loading-dot" />正在读取参考角色…</div>}
        {listState === "error" && listError && <ErrorPanel error={listError} onRetry={retryList} />}
        {listState === "ready" && list && <section aria-label="参考角色结果"><div className="reference-results-heading"><div><h2 className="subheading">找到 {list.total} 条外部参考资料</h2><p className="workspace-meta">点击条目查看已收录的角色信息、分析和来源。</p></div></div>{list.characters.length ? <div className="reference-grid">{list.characters.map((character) => <button className="reference-card" key={character.reference_id} data-reference-id={character.reference_id} onClick={() => openDetail(character.reference_id)}><div className="reference-card-top"><span className="reference-game">{character.game_name}</span><span className="status-chip">{localizedStatus(character.verification_status, verificationLabels)}</span></div><h2>{character.display_name || "未命名参考角色"}</h2><p className="reference-faction">{display(character.faction, "未提供所属组织")}</p><div className="tag-row"><TagList items={character.combat_roles.map((item) => localizedStatus(item, roleLabels))} empty="未分类" /></div></button>)}</div> : <div className="empty-state"><div><strong>没有符合条件的外部角色资料</strong><span>请换一个名称、游戏或战斗定位。</span></div></div>}<details><summary>列表技术详情</summary><p>{list.schema_version}</p><pre>{JSON.stringify(list, null, 2)}</pre></details></section>}
      </>}
    </main>
  );
}

function ReferenceDetail({id}: {id: string}) {
  const [attempt, setAttempt] = useState(0);
  const [detail, setDetail] = useState<ReferenceCharacterDetailResponse | null>(null);
  const [error, setError] = useState<ApiClientError | null>(null);
  const back = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    back.current?.focus({preventScroll: true});
    back.current?.scrollIntoView({block: "start"});
    let active = true;
    queueMicrotask(async () => {
      if (!active) return;
      try {
        const result = await apiClient.getReferenceCharacter(id);
        if (active) setDetail(result);
      } catch (caught) {
        if (!active) return;
        setError(caught instanceof ApiClientError ? caught : new ApiClientError({error: {code: "REFERENCE_DETAIL_ERROR", message: "参考角色资料读取失败。", stage: "frontend", retryable: true, details: {}, audit: null}}, 0));
      }
    });
    return () => { active = false; };
  }, [id, attempt]);

  function returnToList() {
    if (window.history.state?.fromReferenceList) {
      window.history.back();
      return;
    }
    const url = new URL(window.location.href);
    url.searchParams.delete("reference");
    window.history.replaceState(null, "", url);
  }

  return <>
    <button type="button" ref={back} className="button-ghost reference-back" onClick={returnToList}>← 返回参考角色列表</button>
    {detail && <DetailPanel detail={detail} />}
    {!detail && !error && <div className="reference-detail-loading loading" role="status"><span className="loading-dot" />正在读取参考资料…</div>}
    {error && <ErrorPanel error={error} onRetry={() => {
      setError(null);
      setAttempt((n) => n + 1);
    }} />}
  </>;
}
