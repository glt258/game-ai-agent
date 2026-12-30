"use client";

import {useRef} from "react";
import type {
  CanonEntitySummary,
  SavedCharacterDraftProposalSummary,
} from "../../../lib/api/types";

export type CharacterSidebarView = "ALL" | "PLAYABLE" | "NPC" | "DRAFTS" | "RECENT";

interface CharacterRoleSidebarProps {
  characters: CanonEntitySummary[];
  proposals: SavedCharacterDraftProposalSummary[];
  currentCharacterId: string | null;
  currentProposalId: string | null;
  view: CharacterSidebarView;
  query: string;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onViewChange: (view: CharacterSidebarView) => void;
  onQueryChange: (query: string) => void;
  onCreateNew: () => void;
  onSelectCharacter: (characterId: string) => void;
  onSelectProposal: (proposalId: string) => void;
}

const views: Array<{id: CharacterSidebarView; label: string}> = [
  {id: "ALL", label: "全部角色"},
  {id: "PLAYABLE", label: "可玩角色"},
  {id: "NPC", label: "NPC"},
  {id: "DRAFTS", label: "已保存草稿"},
  {id: "RECENT", label: "最近编辑"},
];

const emptyViewCopy: Record<CharacterSidebarView, string> = {
  ALL: "角色库里还没有正式角色。",
  PLAYABLE: "还没有可玩角色。",
  NPC: "还没有 NPC。",
  DRAFTS: "保存角色设计后，草稿会出现在这里。",
  RECENT: "还没有角色修改记录。",
};

function roleStatus(character: CanonEntitySummary): string {
  if (character.playable === true) return "可玩角色";
  if (character.playable === false) return "NPC";
  return "正式角色";
}

export function CharacterRoleSidebar({
  characters,
  proposals,
  currentCharacterId,
  currentProposalId,
  view,
  query,
  loading,
  error,
  onRetry,
  onViewChange,
  onQueryChange,
  onCreateNew,
  onSelectCharacter,
  onSelectProposal,
}: CharacterRoleSidebarProps) {
  const searchInputRef = useRef<HTMLInputElement>(null);
  const normalizedQuery = query.trim().toLocaleLowerCase();
  const isProposalView = view === "DRAFTS" || view === "RECENT";
  const recentProposals = proposals.filter((proposal) => proposal.mode === "EXISTING_CHARACTER_EDIT");
  const filteredCharacters = characters.filter((character) => {
    if (normalizedQuery && !`${character.name} ${character.entity_id} ${character.summary}`.toLocaleLowerCase().includes(normalizedQuery)) {
      return false;
    }
    if (view === "PLAYABLE") return character.playable === true;
    if (view === "NPC") return character.playable === false;
    return view === "ALL";
  });
  const proposalsInView = view === "RECENT" ? recentProposals : proposals;
  const filteredProposals = proposalsInView.filter((proposal) => (
    !normalizedQuery || `${proposal.name ?? ""} ${proposal.target_character_id ?? ""}`.toLocaleLowerCase().includes(normalizedQuery)
  ));
  if (view === "RECENT") {
    filteredProposals.sort((left, right) => right.updated_at.localeCompare(left.updated_at) || right.revision - left.revision);
  }
  const resultCount = isProposalView ? filteredProposals.length : filteredCharacters.length;
  const listAvailable = !loading && !error;
  const listLabel = isProposalView ? "草稿" : "角色";
  const filterCounts: Record<CharacterSidebarView, number> = {
    ALL: characters.length,
    PLAYABLE: characters.filter((character) => character.playable === true).length,
    NPC: characters.filter((character) => character.playable === false).length,
    DRAFTS: proposals.length,
    RECENT: recentProposals.length,
  };

  return (
    <aside className="workbench-sidebar" aria-label="角色导航">
      <div className="role-nav-heading">
        <h2>角色库</h2>
      </div>
      <button className="button-primary role-create-button" type="button" onClick={onCreateNew}>
        <span aria-hidden="true">＋</span> 创建新角色
      </button>
      <label className="role-search-label" htmlFor="character-role-search">{isProposalView ? "搜索草稿" : "搜索人物"}</label>
      <input
        id="character-role-search"
        ref={searchInputRef}
        className="draft-input role-search"
        type="search"
        value={query}
        onChange={(event) => onQueryChange(event.target.value)}
        placeholder="姓名或角色 ID"
      />
      <nav className="role-filter-list" aria-label="角色筛选">
        {views.map((item) => (
          <button
            key={item.id}
            type="button"
            className="role-filter"
            aria-current={view === item.id ? "page" : undefined}
            onClick={() => onViewChange(item.id)}
          >
            <span>{item.label}</span>
            <span>{filterCounts[item.id]}</span>
          </button>
        ))}
      </nav>

      <div className="role-list-heading">
        <span>{view === "DRAFTS" ? "保存的草稿" : view === "RECENT" ? "最近编辑" : "正式角色 Canon"}</span>
      </div>
      <div className="role-list">
        {loading && <p className="quiet-copy role-list-state" role="status">正在读取{listLabel}…</p>}
        {!loading && error && (
          <div className="role-list-state">
            <p className="role-list-error" role="alert">{error}</p>
            <button className="button-secondary" type="button" onClick={onRetry}>重试读取{listLabel}</button>
          </div>
        )}
        {listAvailable && isProposalView && filteredProposals.map((proposal) => {
          const draftType = proposal.mode === "EXISTING_CHARACTER_EDIT" ? "角色修改草稿" : "新角色草稿";
          const description = view === "RECENT" ? `修改于 ${proposal.updated_at.slice(0, 10)}` : draftType;
          return (
            <button
              key={proposal.proposal_id}
              type="button"
              className="role-list-item"
              aria-current={currentProposalId === proposal.proposal_id ? "page" : undefined}
              onClick={() => onSelectProposal(proposal.proposal_id)}
            >
              <span className="role-avatar" aria-hidden="true">{(proposal.name ?? "新").slice(0, 1)}</span>
              <span className="role-item-copy">
                <strong>{proposal.name ?? "待命名角色"}</strong>
                <small>{description}</small>
              </span>
              <span className="role-item-status">修订 {proposal.revision}</span>
            </button>
          );
        })}
        {listAvailable && !isProposalView && filteredCharacters.map((character) => (
          <button
            key={character.entity_id}
            type="button"
            className="role-list-item"
            aria-current={currentCharacterId === character.entity_id ? "page" : undefined}
            onClick={() => onSelectCharacter(character.entity_id)}
          >
            <span className="role-avatar" aria-hidden="true">{character.name.slice(0, 1)}</span>
            <span className="role-item-copy">
              <strong>{character.name}</strong>
              <small>{roleStatus(character)}{character.rarity ? ` · ${character.rarity}` : ""}</small>
            </span>
            <span className="role-item-status">Canon</span>
          </button>
        ))}
        {listAvailable && resultCount === 0 && (
          <div className="role-list-state">
            <p className="quiet-copy" role="status">{normalizedQuery ? `未找到匹配的${listLabel}。` : emptyViewCopy[view]}</p>
            {normalizedQuery && (
              <button className="button-secondary" type="button" onClick={() => {
                onQueryChange("");
                searchInputRef.current?.focus();
              }}>清除搜索</button>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
