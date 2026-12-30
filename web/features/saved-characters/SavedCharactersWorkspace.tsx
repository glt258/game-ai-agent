"use client";

import {useEffect, useMemo, useRef, useState} from "react";
import Link from "next/link";

import {apiClient, ApiClientError} from "../../lib/api/client";
import type {
  CombatAuthoringDraftListItem,
  CombatSkillKitDraftRecord,
  SavedCharacterDraftProposalSummary,
  SavedCharacterSummary,
} from "../../lib/api/types";
import styles from "./SavedCharactersWorkspace.module.css";

type WorkKind = "studio-character" | "studio-proposal" | "combat-skillkit" | "combat-authoring";

const WORK_TYPES = {
  character: {label: "角色方案", action: "继续编辑角色方案"},
  "new-proposal": {label: "新角色草稿", action: "继续编辑新角色"},
  "edit-proposal": {label: "角色修改草稿", action: "继续编辑角色修改"},
  skillkit: {label: "技能包", action: "继续编辑技能包"},
  "combat-authoring": {label: "战斗创作草稿", action: "继续编辑战斗创作"},
} as const;

type WorkType = keyof typeof WORK_TYPES;
const WORK_FILTER_KEY = "studio:my-works:filters";

function savedWorkFilters(): {query: string; type: WorkType | "all"; unavailable: boolean} {
  const defaults = {query: "", type: "all" as const, unavailable: false};
  if (typeof window === "undefined") return defaults;
  try {
    const saved = window.sessionStorage.getItem(WORK_FILTER_KEY);
    if (!saved) return defaults;
    const filters = JSON.parse(saved);
    return {
      query: typeof filters?.query === "string" ? filters.query : "",
      type: typeof filters?.type === "string" && Object.hasOwn(WORK_TYPES, filters.type) ? filters.type : "all",
      unavailable: false,
    };
  } catch {
    return {...defaults, unavailable: true};
  }
}

interface WorkEntry {
  key: string;
  kind: WorkKind;
  type: WorkType;
  groupKey: string;
  groupName: string;
  groupSource: string;
  name: string;
  typeLabel: string;
  status: string;
  updatedAt: string;
  href: string;
  technicalDetails: Array<[string, string]>;
}

interface WorkGroup {
  key: string;
  name: string;
  source: string;
  updatedAt: string;
  entries: WorkEntry[];
}

function safeName(name: string | null | undefined, fallback: string): string {
  return name?.trim() || fallback;
}

function formattedDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "时间不可用" : date.toLocaleString("zh-CN");
}

function proposalStatus(proposal: SavedCharacterDraftProposalSummary): string {
  if (proposal.review_state === "VALIDATED") {
    return proposal.mode === "EXISTING_CHARACTER_EDIT"
      ? "修改草稿检查通过 · 尚未更新正式角色"
      : "角色草稿检查通过 · 尚未定稿或写入世界观";
  }
  if (proposal.review_state === "REJECTED") return "草稿仍可继续编辑 · 曾拒绝一项提案";
  return proposal.mode === "EXISTING_CHARACTER_EDIT"
    ? "修改草稿已保存 · 尚未更新正式角色"
    : "角色草稿已保存 · 尚未定稿或写入世界观";
}

function skillKitStatus(draft: CombatSkillKitDraftRecord): string {
  if (draft.canon_publication_status === "RUNTIME_KIT_WRITTEN") {
    return "Runtime 已验证 · 可执行 SkillKit 已写入正式世界观";
  }
  if (draft.canon_publication_status === "UNAVAILABLE") {
    return "技能草稿已保存 · 当前来源没有可写入的正式角色记录";
  }
  const verification = draft.kit.validation_metadata.mechanism_verification;
  if (verification && typeof verification === "object" && !Array.isArray(verification)) {
    const record = verification as Record<string, unknown>;
    if (record.verified === true) return "Runtime 已验证 · 尚未写入正式世界观";
    if (typeof record.status === "string" && record.status !== "NOT_RUN") {
      return "Runtime 检查发现缺口 · 尚未写入正式世界观";
    }
  }
  if (draft.review_state === "VALIDATED") {
    return "审核记录已保存 · Runtime 尚未验证或写入正式世界观";
  }
  return "技能草稿已保存 · 尚未写入正式世界观";
}

function buildWorkEntries(
  savedCharacters: SavedCharacterSummary[],
  proposals: SavedCharacterDraftProposalSummary[],
  skillKitDrafts: CombatSkillKitDraftRecord[],
  authoringDrafts: CombatAuthoringDraftListItem[],
): WorkEntry[] {
  const entries: WorkEntry[] = savedCharacters.map((character) => ({
    key: `studio-character:${character.character_id}`,
    kind: "studio-character",
    type: "character",
    groupKey: `character:${character.character_id}`,
    groupName: safeName(character.display_name, "未命名本机角色作品"),
    groupSource: "Studio 本机角色记录",
    name: safeName(character.display_name, "未命名角色方案"),
    typeLabel: WORK_TYPES.character.label,
    status: character.revision_count > 1
      ? `角色方案已保存 · 共 ${character.revision_count} 个版本；继续编辑会打开最新版本`
      : "角色方案已保存 · 尚未定稿或写入世界观",
    updatedAt: character.updated_at,
    href: `/studio?character=${encodeURIComponent(character.character_id)}`,
    technicalDetails: [
      ["character_id", character.character_id],
      ["current_revision_id", character.current_revision_id],
      ["revision_count", String(character.revision_count)],
      ["revision_kind", character.revision_kind],
      ["associated_skills", String(character.skill_count)],
    ],
  }));

  for (const proposal of proposals) {
    const name = safeName(proposal.name, "未命名角色草稿");
    const type = proposal.mode === "EXISTING_CHARACTER_EDIT" ? "edit-proposal" : "new-proposal";
    const attachedCharacter = type === "edit-proposal" && proposal.target_character_id;
    const groupKey = attachedCharacter
      ? `character:${proposal.target_character_id}`
      : `unbound-proposal:${proposal.proposal_id}`;
    entries.push({
      key: `studio-proposal:${proposal.proposal_id}`,
      kind: "studio-proposal",
      type,
      groupKey,
      groupName: name,
      groupSource: attachedCharacter ? "关联正式世界观角色" : "独立草稿",
      name,
      typeLabel: WORK_TYPES[type].label,
      status: proposalStatus(proposal),
      updatedAt: proposal.updated_at,
      href: `/studio?proposal=${encodeURIComponent(proposal.proposal_id)}`,
      technicalDetails: [
        ["proposal_id", proposal.proposal_id],
        ["revision", String(proposal.revision)],
        ["mode", proposal.mode],
        ["review_state", proposal.review_state],
        ["canon_status", proposal.canon_status],
        ...(proposal.target_character_id ? [["target_character_id", proposal.target_character_id] as [string, string]] : []),
      ],
    });
  }

  for (const draft of skillKitDrafts) {
    const name = safeName(draft.kit.display_name, "未命名技能设计");
    entries.push({
      key: `combat-skillkit:${draft.draft_id}`,
      kind: "combat-skillkit",
      type: "skillkit",
      groupKey: `character:${draft.character_id}`,
      groupName: name,
      groupSource: draft.kit.source_world === "local_canon" ? "正式世界观角色" : "本地或测试角色",
      name,
      typeLabel: draft.canon_publication_status === "RUNTIME_KIT_WRITTEN"
        ? "可执行 SkillKit"
        : "技能包草稿",
      status: skillKitStatus(draft),
      updatedAt: draft.updated_at,
      href: `/skills?character_id=${encodeURIComponent(draft.character_id)}&draft_id=${encodeURIComponent(draft.draft_id)}`,
      technicalDetails: [
        ["character_id", draft.character_id],
        ["draft_id", draft.draft_id],
        ["revision", String(draft.revision)],
        ["source_world", draft.kit.source_world],
        ["review_state", draft.review_state],
        ["canon_publication_status", draft.canon_publication_status ?? "NOT_PUBLISHED"],
      ],
    });
  }

  for (const draft of authoringDrafts) {
    const characterName = safeName(draft.character_name, "未命名角色");
    entries.push({
      key: `combat-authoring:${draft.draft_id}`,
      kind: "combat-authoring",
      type: "combat-authoring",
      groupKey: `character:${draft.character_id}`,
      groupName: characterName,
      groupSource: "Combat 创作草稿",
      name: safeName(draft.display_name, characterName),
      typeLabel: WORK_TYPES["combat-authoring"].label,
      status: draft.creative_status === "FINALIZED"
        ? "Studio 内创作已定稿 · 写入正式世界观状态见关联 SkillKit 作品"
        : "战斗创作草稿已保存 · 尚未定稿",
      updatedAt: draft.updated_at,
      href: `/skills?character_id=${encodeURIComponent(draft.character_id)}&draft_id=${encodeURIComponent(draft.draft_id)}`,
      technicalDetails: [
        ["character_id", draft.character_id],
        ["draft_id", draft.draft_id],
        ["revision", String(draft.revision)],
        ["schema_version", draft.schema_version],
        ["creative_status", draft.creative_status ?? "UNKNOWN"],
        ["run_id", draft.run_id ?? "无关联任务"],
      ],
    });
  }

  return entries.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt) || left.key.localeCompare(right.key));
}

function groupWorkEntries(entries: WorkEntry[]): WorkGroup[] {
  const groups = new Map<string, WorkGroup>();
  for (const entry of entries) {
    const group = groups.get(entry.groupKey);
    if (group) {
      group.entries.push(entry);
      if (entry.updatedAt > group.updatedAt) group.updatedAt = entry.updatedAt;
      continue;
    }
    groups.set(entry.groupKey, {
      key: entry.groupKey,
      name: entry.groupName,
      source: entry.groupSource,
      updatedAt: entry.updatedAt,
      entries: [entry],
    });
  }
  return [...groups.values()]
    .map((group) => ({
      ...group,
      entries: group.entries.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt) || left.key.localeCompare(right.key)),
    }))
    .sort((left, right) => right.updatedAt.localeCompare(left.updatedAt) || left.key.localeCompare(right.key));
}

export function SavedCharactersWorkspace() {
  const [savedCharacters, setSavedCharacters] = useState<SavedCharacterSummary[]>([]);
  const [proposals, setProposals] = useState<SavedCharacterDraftProposalSummary[]>([]);
  const [skillKitDrafts, setSkillKitDrafts] = useState<CombatSkillKitDraftRecord[]>([]);
  const [authoringDrafts, setAuthoringDrafts] = useState<CombatAuthoringDraftListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [errors, setErrors] = useState<string[]>([]);
  const [filters, setFilters] = useState(savedWorkFilters);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const {query, type: workType, unavailable: filterStorageError} = filters;
  const searchInput = useRef<HTMLInputElement>(null);

  function changeFilters(nextQuery: string, nextType: WorkType | "all") {
    const next = {query: nextQuery, type: nextType};
    try {
      if (!nextQuery && nextType === "all") window.sessionStorage.removeItem(WORK_FILTER_KEY);
      else window.sessionStorage.setItem(WORK_FILTER_KEY, JSON.stringify(next));
      setFilters({...next, unavailable: false});
    } catch {
      setFilters({...next, unavailable: true});
    }
  }

  useEffect(() => {
    let active = true;
    // The three libraries are independent. A failed request must not hide the other works.
    void Promise.allSettled([
      apiClient.listSavedCharacters(),
      apiClient.listSavedCharacterProposals(),
      apiClient.listCombatSkillKitDrafts(),
    ]).then((results) => {
      if (!active) return;
      const [characters, drafts, combat] = results;
      setSavedCharacters(characters.status === "fulfilled" ? characters.value.characters : []);
      setProposals(drafts.status === "fulfilled" ? drafts.value.proposals : []);
      setSkillKitDrafts(combat.status === "fulfilled" ? combat.value.drafts : []);
      setAuthoringDrafts(combat.status === "fulfilled" ? combat.value.authoring_drafts ?? [] : []);
      const libraries = ["角色方案", "角色草稿", "战斗设计"];
      setErrors(results.flatMap((result, index) => {
        if (result.status === "fulfilled") return [];
        const reason = result.reason instanceof ApiClientError ? result.reason.message : "请检查连接后重试。";
        return [`${libraries[index]}：${reason}`];
      }));
      setLoading(false);
    });
    return () => { active = false; };
  }, [loadAttempt]);

  function retryLoad() {
    setLoading(true);
    setErrors([]);
    setLoadAttempt((attempt) => attempt + 1);
  }

  const entries = useMemo(
    () => buildWorkEntries(savedCharacters, proposals, skillKitDrafts, authoringDrafts),
    [authoringDrafts, proposals, savedCharacters, skillKitDrafts],
  );
  const groups = useMemo(() => groupWorkEntries(entries), [entries]);
  const searchTerms = query.trim().toLocaleLowerCase().split(/\s+/u).filter(Boolean);
  const filtersActive = searchTerms.length > 0 || workType !== "all";
  const visibleGroups = filtersActive ? groups.flatMap((group) => {
    const matchingEntries = group.entries.filter((entry) => {
      if (workType !== "all" && entry.type !== workType) return false;
      const names = `${group.name} ${entry.name}`.toLocaleLowerCase();
      return searchTerms.every((term) => names.includes(term));
    });
    return matchingEntries.length ? [{...group, entries: matchingEntries}] : [];
  }) : groups;
  const visibleCount = visibleGroups.reduce((count, group) => count + group.entries.length, 0);

  function clearFilters() {
    changeFilters("", "all");
    searchInput.current?.focus();
  }

  return (
    <main className={`reference-shell ${styles.workspace}`} data-testid="my-works-page">
      <header className={styles.header}>
        <h1 className="workspace-title">我的作品</h1>
        <p className="column-subtitle">查找已保存的角色草稿与战斗设计，继续上次的工作。</p>
      </header>
      {loading && <div className="loading" role="status">正在读取已保存作品…</div>}
      {errors.length > 0 && (
        <div className="notice" role="alert">
          <strong>{groups.length ? "部分作品列表读取失败，当前仅显示已读取的作品" : "作品列表读取失败"}</strong>
          {errors.map((message) => <p key={message}>{message}</p>)}
          <button className="button-secondary" type="button" onClick={retryLoad}>重试</button>
        </div>
      )}
      {!loading && !errors.length && groups.length === 0 && (
        <div className={styles.emptyState}>
          <h2>还没有已保存的作品</h2>
          <p>保存第一份角色草稿或战斗设计后，就能在这里继续编辑。</p>
          <div className={styles.emptyActions}>
            <Link className="button-primary" href="/studio">去角色设计</Link>
            <Link className="button-secondary" href="/skills">去技能设计</Link>
          </div>
        </div>
      )}
      {groups.length > 0 && <>
        {filterStorageError && <p role="status">本机筛选记录暂不可用，刷新后可能需要重新筛选。</p>}
        <div className={styles.filters} role="search" aria-label="查找作品">
          <label className={styles.searchField}>
            <span>角色名或作品名</span>
            <input ref={searchInput} type="search" value={query} onChange={(event) => changeFilters(event.target.value, workType)} autoComplete="off" />
          </label>
          <label className={styles.typeField}>
            <span>作品类型</span>
            <select value={workType} onChange={(event) => changeFilters(query, event.target.value as WorkType | "all")}>
              <option value="all">全部类型</option>
              {Object.entries(WORK_TYPES).map(([value, {label}]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <button className={`button-secondary ${styles.reset}`} type="button" onClick={clearFilters} disabled={!query && workType === "all"}>清除筛选</button>
        </div>
        <p className={styles.resultCount} role="status" aria-atomic="true">
          {filtersActive ? `找到 ${visibleCount} 件，共 ${entries.length} 件作品` : `共 ${entries.length} 件作品`}
        </p>
        {visibleGroups.length === 0 && (
          <div className={styles.emptyState}>
            <h2>没有匹配的作品</h2>
            <p>试试缩短关键词，或切换作品类型。</p>
          </div>
        )}
        <div className={styles.groups}>
          {visibleGroups.map((group) => (
            <section className={styles.group} aria-label={`${group.name}的作品`} data-testid="my-work-group" key={group.key}>
              <header className={styles.groupHeader}>
                <h2>{group.name}</h2>
                <p>{group.source}</p>
              </header>
              {group.entries.map((entry) => (
                <article className={styles.work} data-testid="my-work-entry" data-kind={entry.kind} key={entry.key}>
                  <div className={styles.workInfo}>
                    <h3>{entry.name === group.name ? entry.typeLabel : `${entry.name} · ${entry.typeLabel}`}</h3>
                    <p>{entry.status}</p>
                    <p className={styles.modified}>最近修改 <time dateTime={entry.updatedAt}>{formattedDate(entry.updatedAt)}</time></p>
                  </div>
                  <Link className={`button-secondary ${styles.continueLink}`} href={entry.href} aria-label={`${WORK_TYPES[entry.type].action} · ${entry.name}`}>
                    {WORK_TYPES[entry.type].action}
                  </Link>
                  <details className={styles.technicalDetails}>
                    <summary>技术详情</summary>
                    <dl>
                      {entry.technicalDetails.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
                    </dl>
                  </details>
                </article>
              ))}
            </section>
          ))}
        </div>
      </>}
    </main>
  );
}
