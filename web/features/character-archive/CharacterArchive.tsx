"use client";

import Link from "next/link";
import {useSearchParams} from "next/navigation";
import {useCallback, useEffect, useMemo, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CanonEntitySummary} from "../../lib/api/types";
import {
  CharacterArchiveFilters,
  CharacterArchiveRecord,
  UNASSIGNED_FILTER,
  characterMatchesFilters,
  combatRoleLabel,
  createArchiveRecord,
  developmentStatusLabel,
  rarityLabel,
} from "./archive-model";
import styles from "./CharacterArchive.module.css";

const EMPTY_FILTERS: CharacterArchiveFilters = {
  query: "",
  faction: "",
  rarity: "",
  attribute: "",
  occupation: "",
  combatRole: "",
};

function errorMessage(error: unknown): string {
  if (error instanceof ApiClientError) return error.payload.error.message;
  return "角色图鉴暂时无法读取正式角色资料，请检查 Studio 服务后重试。";
}

function uniqueValues(values: Array<string | null>): string[] {
  return [...new Set(values.filter((value): value is string => Boolean(value?.trim())))].sort(
    (left, right) => left.localeCompare(right, "zh-CN"),
  );
}

function PortraitPlaceholder({name}: {name: string}) {
  return (
    <div className={styles.portraitPlaceholder} role="img" aria-label="暂缺角色立绘">
      <svg className={styles.portraitEmblem} viewBox="0 0 96 96" aria-hidden="true">
        <path d="M48 8 80 27v42L48 88 16 69V27L48 8Z" />
        <path d="m48 23 18 11v28L48 73 30 62V34l18-11Z" />
        <path d="M48 37v22M37 48h22" />
      </svg>
      <span className={styles.portraitCaption}>立绘待补</span>
      <span className={styles.portraitInitial} aria-hidden="true">{name.slice(0, 1)}</span>
    </div>
  );
}

function FilterField({
  label,
  value,
  onChange,
  options,
  unknownOption,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<{value: string; label: string}>;
  unknownOption?: boolean;
}) {
  return (
    <label className={styles.filterField}>
      <span>{label}</span>
      <select aria-label={"按" + label + "筛选"} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">全部</option>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        {unknownOption && <option value={UNASSIGNED_FILTER}>待确认</option>}
      </select>
    </label>
  );
}

function CharacterCard({record, search}: {record: CharacterArchiveRecord; search: string}) {
  const title = record.name || "未命名角色";
  const role = record.combatRole ? combatRoleLabel(record.combatRole) : null;
  return (
    <Link
      className={styles.characterCard}
      href={"/archive/" + encodeURIComponent(record.id) + search}
      aria-label={"查看角色详情：" + title}
    >
      <PortraitPlaceholder name={title} />
      <div className={styles.cardBody}>
        <div className={styles.cardHeading}>
          <h2>{title}</h2>
          <span className={styles.rarity}>{rarityLabel(record.rarity)}</span>
        </div>
        <p className={styles.cardSummary}>{record.summary || "人物介绍待补充。"}</p>
        <div className={styles.cardFacts}>
          <span>{record.occupation || "职业待确认"}</span>
          <span>{record.factionName || "所属组织待确认"}</span>
        </div>
        <div className={styles.cardFooter}>
          <span className={styles.developmentStatus}>{developmentStatusLabel(record.releaseStatus)}</span>
          {role && <span className={styles.pendingRole}>定位待审 · {role}</span>}
        </div>
      </div>
    </Link>
  );
}

export function CharacterArchive() {
  const params = useSearchParams();
  const [records, setRecords] = useState<CharacterArchiveRecord[]>([]);
  const [filters, setFilters] = useState<CharacterArchiveFilters>(() => ({
    query: params.get("query") ?? "",
    faction: params.get("faction") ?? "",
    rarity: params.get("rarity") ?? "",
    attribute: params.get("attribute") ?? "",
    occupation: params.get("occupation") ?? "",
    combatRole: params.get("combatRole") ?? "",
  }));
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [missingCount, setMissingCount] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setMissingCount(0);
    try {
      const list = await apiClient.listCanonEntities({type: "character"});
      const summaries: CanonEntitySummary[] = list.entities;
      // Each profile is independent. One unavailable detail must not hide the rest of the roster.
      const results = await Promise.allSettled(
        summaries.map(async (summary) =>
          createArchiveRecord(summary, await apiClient.getCanonEntity(summary.entity_id)),
        ),
      );
      const loaded = results.flatMap((result) => result.status === "fulfilled" ? [result.value] : []);
      const failure = results.find((result) => result.status === "rejected");
      if (failure) {
        if (!loaded.length) throw failure.reason;
        setMissingCount(results.length - loaded.length);
        setError(errorMessage(failure.reason));
      }
      setRecords(loaded);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    queueMicrotask(() => { if (active) void load(); });
    return () => { active = false; };
  }, [load]);

  const options = useMemo(() => ({
    factions: uniqueValues(records.map((record) => record.factionName)),
    rarities: uniqueValues(records.map((record) => record.rarity)),
    occupations: uniqueValues(records.map((record) => record.occupation)),
    combatRoles: uniqueValues(records.map((record) => record.combatRole)),
    attributes: uniqueValues(records.map((record) => record.attribute)),
  }), [records]);

  const visibleRecords = useMemo(
    () => records.filter((record) => characterMatchesFilters(record, filters)),
    [records, filters],
  );

  const applyFilters = (next: CharacterArchiveFilters) => {
    setFilters(next);
    const url = new URL(window.location.href);
    for (const [key, value] of Object.entries(next)) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    // Replace the current entry so returning from a profile restores the search without undoing each keystroke.
    window.history.replaceState(null, "", url);
  };
  const updateFilter = (key: keyof CharacterArchiveFilters, value: string) => {
    applyFilters({...filters, [key]: value});
  };
  const search = params.size ? "?" + params.toString() : "";

  return (
    <main className={styles.archiveShell}>
      <header className={styles.archiveHeader}>
        <div>
          <p className={styles.kicker}>角色档案 · CHARACTER ARCHIVE</p>
          <h1>角色图鉴</h1>
          <p className={styles.intro}>
            从正式角色资料出发，浏览人物背景与已确认的战斗设定。未登记内容会保留待确认或待设计状态。
          </p>
        </div>
        <span className={styles.archiveMark} aria-hidden="true">档案</span>
      </header>

      <section className={styles.filterPanel} aria-label="角色筛选">
        <label className={styles.searchField}>
          <span>搜索角色</span>
          <input
            aria-label="按名称搜索角色"
            value={filters.query}
            onChange={(event) => updateFilter("query", event.target.value)}
            placeholder="输入角色名称或别名"
          />
        </label>
        <FilterField
          label="组织"
          value={filters.faction}
          onChange={(value) => updateFilter("faction", value)}
          options={options.factions.map((value) => ({value, label: value}))}
          unknownOption
        />
        <FilterField
          label="稀有度"
          value={filters.rarity}
          onChange={(value) => updateFilter("rarity", value)}
          options={options.rarities.map((value) => ({value, label: rarityLabel(value)}))}
          unknownOption
        />
        <FilterField
          label="属性"
          value={filters.attribute}
          onChange={(value) => updateFilter("attribute", value)}
          options={options.attributes.map((value) => ({value, label: value}))}
          unknownOption
        />
        <FilterField
          label="职业"
          value={filters.occupation}
          onChange={(value) => updateFilter("occupation", value)}
          options={options.occupations.map((value) => ({value, label: value}))}
          unknownOption
        />
        <FilterField
          label="战斗定位"
          value={filters.combatRole}
          onChange={(value) => updateFilter("combatRole", value)}
          options={options.combatRoles.map((value) => ({
            value,
            label: "待审 · " + combatRoleLabel(value),
          }))}
          unknownOption
        />
        <button className={styles.clearButton} type="button" onClick={() => applyFilters(EMPTY_FILTERS)}>
          清除筛选
        </button>
      </section>
      <p className={styles.filterNote}>
        当前正式档案没有角色属性分配；战斗定位来自暂定字段，会按待审设计展示。
      </p>

      {loading && <div className={styles.statePanel} role="status">正在读取角色档案…</div>}
      {!loading && error && (
        <div className={styles.errorPanel} role="alert">
          <div><strong>{missingCount ? `有 ${missingCount} 份档案读取失败，其余角色仍可浏览。` : "角色图鉴暂时无法打开"}</strong><p>{error}</p></div>
          <button className={styles.secondaryButton} onClick={() => void load()}>重试</button>
        </div>
      )}
      {!loading && (!error || missingCount > 0) && (
        <section className={styles.rosterSection} aria-label="角色图鉴列表">
          <div className={styles.resultsHeading}>
            <h2>角色档案</h2>
            <span>{visibleRecords.length} 位</span>
          </div>
          {visibleRecords.length ? (
            <div className={styles.rosterGrid}>
              {visibleRecords.map((record) => <CharacterCard key={record.id} record={record} search={search} />)}
            </div>
          ) : (
            <div className={styles.emptyState}>
              <strong>{records.length ? "没有符合条件的角色" : "还没有角色档案"}</strong>
              <span>{records.length ? "调整筛选条件，或清除筛选后继续浏览。" : "正式角色资料将在此显示。"}</span>
            </div>
          )}
        </section>
      )}
    </main>
  );
}
