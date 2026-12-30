"use client";

import {FormEvent, useCallback, useEffect, useRef, useState} from "react";
import {useRouter, useSearchParams} from "next/navigation";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CanonEntityListResponse, CanonEntityType} from "../../lib/api/types";
import {CanonicalEntityLink, canonEntityTypeLabel, isCanonEntityType} from "./CanonicalEntityLink";

type RequestState = "loading" | "ready" | "error";

function errorFor(caught: unknown, fallback: string): ApiClientError {
  return caught instanceof ApiClientError
    ? caught
    : new ApiClientError({error: {code: "CANON_LIST_ERROR", message: fallback, stage: "frontend", retryable: true, details: {}, audit: null}}, 0);
}

export function CanonExplorer() {
  const router = useRouter();
  const [list, setList] = useState<CanonEntityListResponse | null>(null);
  const [state, setState] = useState<RequestState>("loading");
  const [error, setError] = useState<ApiClientError | null>(null);
  const params = useSearchParams();
  const appliedQuery = params.get("q") ?? "";
  const rawType = params.get("type");
  const appliedType = isCanonEntityType(rawType) ? rawType : "";
  const [query, setQuery] = useState(appliedQuery);
  const [type, setType] = useState<CanonEntityType | "">(appliedType);
  const requestId = useRef(0);
  const search = params.size ? "?" + params.toString() : "";

  const load = useCallback(async (filters: {q?: string; type?: CanonEntityType} = {}) => {
    // A slow search must not replace a newer search or the cleared list.
    const id = ++requestId.current;
    setState("loading");
    setError(null);
    try {
      const next = await apiClient.listCanonEntities(filters);
      if (requestId.current !== id) return;
      setList(next);
      setState("ready");
    } catch (caught) {
      if (requestId.current !== id) return;
      setError(errorFor(caught, "世界观资料读取失败。"));
      setState("error");
    }
  }, []);

  useEffect(() => {
    let active = true;
    queueMicrotask(() => {
      if (active) void load({q: appliedQuery || undefined, type: appliedType || undefined});
    });
    return () => {
      active = false;
      requestId.current += 1;
    };
  }, [appliedQuery, appliedType, load]);

  const apply = (q: string, category: CanonEntityType | "") => {
    if (q === appliedQuery && category === appliedType) {
      void load({q: q || undefined, type: category || undefined});
      return;
    }
    const url = new URL(window.location.href);
    if (q) url.searchParams.set("q", q);
    else url.searchParams.delete("q");
    if (category) url.searchParams.set("type", category);
    else url.searchParams.delete("type");
    window.history.replaceState(null, "", url);
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    apply(query.trim(), type);
  };

  const clear = () => {
    setQuery("");
    setType("");
    apply("", "");
  };

  return (
    <main className="canon-shell">
      <header className="canon-header">
        <div>
          <p className="workspace-kicker">世界观资料</p>
          <h1 className="workspace-title">正式世界观资料</h1>
          <p className="workspace-meta">只读浏览正式角色、世界设定与关联资料。这里不是「我的作品」；角色设计草稿保存在本机工作区。</p>
        </div>
      </header>
      <form className="canon-filters" onSubmit={submit}>
        <label className="canon-search"><span className="section-label">搜索世界观资料</span><input aria-label="搜索世界观资料" className="draft-input" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="名称、别名或标签" /></label>
        <label><span className="section-label">资料类型</span><select aria-label="筛选世界观资料类型" className="draft-input" value={type} onChange={(event) => setType(event.target.value as CanonEntityType | "")}><option value="">全部类型</option>{list?.entity_types.map((item) => <option value={item} key={item}>{canonEntityTypeLabel(item)}</option>)}</select></label>
        <div className="reference-filter-actions"><button className="button-primary" type="submit">搜索</button><button className="button-secondary" type="button" onClick={clear}>清除条件</button></div>
      </form>
      {state === "loading" && <div className="reference-loading loading" role="status"><span className="loading-dot" />正在读取世界观资料…</div>}
      {state === "error" && error && <div className="notice" role="alert"><strong>暂时无法读取世界观资料</strong><p>{error.payload.error.message}</p><details><summary>技术详情</summary><p>{error.payload.error.code}</p></details><div className="reference-actions"><button className="button-secondary" onClick={() => apply(query.trim(), type)}>重试</button></div></div>}
      {state === "ready" && list && <section aria-label="世界观资料结果"><div className="reference-results-heading"><div><h2 className="subheading">找到 {list.total} 条资料</h2><p className="workspace-meta">资料来自正式世界观，只读展示。</p></div></div>{list.entities.length ? <div className="canon-grid">{list.entities.map((entity) => <article className="canon-card" key={`${entity.entity_type}:${entity.entity_id}`}><div className="reference-card-top"><span className="reference-game">{canonEntityTypeLabel(entity.entity_type)}</span><span className="status-chip">{entity.relation_count} 条关联</span></div><h2><CanonicalEntityLink entity_id={entity.entity_id} entity_type={entity.entity_type} display_name={entity.name} search={search} /></h2><p className="canon-card-summary">{entity.summary}</p>{entity.tags.length > 0 && <div className="tag-row">{entity.tags.slice(0, 5).map((tag) => <span className="tag" key={tag}>{tag}</span>)}</div>}<details><summary>技术详情</summary><p className="reference-id">记录 ID：{entity.entity_id}</p></details></article>)}</div> : <div className="empty-state"><div><strong>没有符合条件的世界观资料</strong><span>请换一个名称、别名或资料类型再试。</span></div></div>}<details><summary>列表技术详情</summary><p>{list.schema_version}</p></details></section>}
      <button className="button-ghost canon-studio-link" onClick={() => router.push("/studio")}>返回角色设计</button>
    </main>
  );
}
