"use client";

import {ProposalNameChoices} from "./ProposalNameChoices";

import {useState} from "react";
import Link from "next/link";

import type {
  CanonCharacterProfile,
  CanonCharacterSocialConnection,
  CanonEntityDetailResponse,
  CanonEntitySummary,
  CharacterWeaponDesign,
  CharacterDraftProposal,
  CharacterDraftProposalValidationResponse,
  ConceptCandidate,
  LiveJobStatusResponse,
  SavedCharacterDraftProposalRecord,
} from "../../../lib/api/types";
import {CharacterGenerationActivity, ConceptDirectionCards} from "./CharacterDraftProposalWorkspace";

export type CharacterProfileSection =
  | "overview"
  | "weapon"
  | "personality"
  | "background"
  | "relationships"
  | "voice"
  | "other"
  | "review";

const sections: Array<{id: CharacterProfileSection; label: string}> = [
  {id: "overview", label: "角色概览"},
  {id: "weapon", label: "武器设定"},
  {id: "personality", label: "人物设定"},
  {id: "background", label: "经历与背景"},
  {id: "relationships", label: "人物关系"},
  {id: "voice", label: "语言与台词"},
  {id: "other", label: "其他设定"},
  {id: "review", label: "审核确认"},
];

interface CharacterProfileCanvasProps {
  mode: "new_character" | "existing_character";
  canonical: CanonEntityDetailResponse | null;
  canonCharacters: CanonEntitySummary[];
  proposal: CharacterDraftProposal | null;
  generation: SavedCharacterDraftProposalRecord["generation"] | null;
  record: SavedCharacterDraftProposalRecord | null;
  validation: CharacterDraftProposalValidationResponse | null;
  sourceStale: boolean;
  saving: boolean;
  saveError: string | null;
  isDirty: boolean;
  editingLocked: boolean;
  section: CharacterProfileSection;
  onSectionChange: (section: CharacterProfileSection) => void;
  onProposalChange: (proposal: CharacterDraftProposal) => void;
  onSelectConceptDirection: (candidate: ConceptCandidate) => void;
  reexpandingConceptId?: string | null;
  reexpandError?: string | null;
  reexpandStatus?: LiveJobStatusResponse["status"] | null;
  reexpandPhase?: string | null;
  reexpandStartedAt?: number | null;
  reexpandSwitching?: boolean;
  cachedConceptIds?: string[];
  onEnsureEditDraft: () => Promise<CharacterDraftProposal | null>;
  onSaveEditDraft: () => Promise<boolean>;
  onSave: () => void;
  onValidate: () => void;
  onPublish: () => void;
  validationError?: string | null;
  validationPending?: boolean;
  onConfirmUpdate: () => void;
  formalUpdatePending: boolean;
  formalUpdateError: string | null;
  onEditModeChange: (editing: boolean) => void;
  isEditing: boolean;
}

function lookup(profile: CanonCharacterProfile, path: string): unknown {
  return path.split(".").reduce<unknown>((value, key) => {
    if (!value || typeof value !== "object") return undefined;
    return (value as Record<string, unknown>)[key];
  }, profile);
}

function asLines(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

function display(value: unknown): string {
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "string") return value.trim() || "未填写";
  if (Array.isArray(value)) {
    const lines = value.map((item) => {
      if (item && typeof item === "object") {
        const connection = item as Partial<CanonCharacterSocialConnection>;
        const target = connection.target_character_id ? `（${connection.target_character_id}）` : "";
        return `${connection.type ?? "关系"}${target}：${connection.description ?? ""}`;
      }
      return String(item);
    }).filter(Boolean);
    return lines.length ? lines.join("\n") : "未填写";
  }
  return "未填写";
}

function getProposalText(proposal: CharacterDraftProposal, field: string): string {
  const value = proposal[field as keyof CharacterDraftProposal];
  if (Array.isArray(value)) return value.join("\n");
  return typeof value === "string" ? value : "";
}

function cloneFieldValue(value: unknown): unknown {
  return value === undefined ? undefined : structuredClone(value);
}

type WeaponDesignFieldKey = Exclude<keyof CharacterWeaponDesign, "design_status">;
type WeaponDesignContent = Pick<CharacterWeaponDesign, WeaponDesignFieldKey>;

const WEAPON_DESIGN_FIELDS: Array<{key: WeaponDesignFieldKey; label: string; multiline: boolean}> = [
  {key: "name", label: "武器名称", multiline: false},
  {key: "category", label: "类别（自由描述）", multiline: false},
  {key: "form", label: "形态", multiline: true},
  {key: "operation", label: "使用方式", multiline: true},
  {key: "combat_expression", label: "战斗表现", multiline: true},
  {key: "special_properties", label: "已确认的异常性质", multiline: true},
  {key: "character_connection", label: "与人物的关联", multiline: true},
  {key: "limitations", label: "限制与边界", multiline: true},
];

function weaponDesignContent(value: unknown): WeaponDesignContent {
  const source = value && typeof value === "object"
    ? value as Partial<CharacterWeaponDesign>
    : {};
  return Object.fromEntries(WEAPON_DESIGN_FIELDS.map(({key}) => [
    key,
    typeof source[key] === "string" ? source[key] as string : "",
  ])) as WeaponDesignContent;
}

function hasWeaponDesignContent(value: WeaponDesignContent): boolean {
  return WEAPON_DESIGN_FIELDS.every(({key}) => value[key].trim().length > 0);
}

function CanonField({
  profile,
  path,
  label,
  patch,
  canEdit,
  locked,
  onEnsureEditDraft,
  onSaveEditDraft,
  onChange,
}: {
  profile: CanonCharacterProfile;
  path: string;
  label: string;
  patch: Record<string, unknown>;
  canEdit: boolean;
  locked: boolean;
  onEnsureEditDraft: () => Promise<CharacterDraftProposal | null>;
  onSaveEditDraft: () => Promise<boolean>;
  onChange: (path: string, value: unknown | undefined) => void;
}) {
  const base = lookup(profile, path);
  const hasDraftValue = Object.hasOwn(patch, path);
  const draft = hasDraftValue ? patch[path] : base;
  const [editing, setEditing] = useState(false);
  const [editingValue, setEditingValue] = useState<unknown>(draft);
  const [editBaseline, setEditBaseline] = useState<{hasDraftValue: boolean; value: unknown} | null>(null);
  const [fieldSaving, setFieldSaving] = useState(false);
  const kind = path === "gameplay.playable"
    ? "boolean"
    : path === "gameplay.rarity"
      ? "rarity"
      : path === "gameplay.release_status"
        ? "release_status"
        : path === "basic_profile.legal_age_status"
          ? "legal_age_status"
          : path === "ability.status"
            ? "ability_status"
            : [
              "identity.roles",
              "identity.responsibilities",
              "personality.surface_traits",
              "personality.underlying_traits",
              "personality.values",
              "personality.contradictions",
              "personality.dislikes",
              "personality.habits",
              "life.current_concerns",
              "life.routine",
              "life.hobbies",
              "narrative.story_entry_points",
              "ability.everyday_uses",
              "ability.professional_uses",
              "ability.risks",
              "agent_profile.communication_habits",
            ].includes(path) || Array.isArray(base) ? "list" : "text";
  const startEditing = async () => {
    if (locked || editing) return;
    const ensuredProposal = canEdit ? null : await onEnsureEditDraft();
    if (!canEdit && !ensuredProposal) return;
    const currentPatch = ensuredProposal?.edit_context?.accepted_changes ?? patch;
    const hasCurrentDraftValue = Object.hasOwn(currentPatch, path);
    const currentValue = hasCurrentDraftValue ? currentPatch[path] : base;
    setEditBaseline({hasDraftValue: hasCurrentDraftValue, value: cloneFieldValue(currentValue)});
    setEditingValue(cloneFieldValue(currentValue));
    setEditing(true);
  };
  const change = (value: unknown) => {
    setEditingValue(value);
    onChange(path, value);
  };
  const cancelEditing = () => {
    if (editBaseline) {
      onChange(path, editBaseline.hasDraftValue ? cloneFieldValue(editBaseline.value) : undefined);
      setEditingValue(cloneFieldValue(editBaseline.value));
    }
    setEditing(false);
    setEditBaseline(null);
  };
  const saveEditing = async () => {
    if (locked || fieldSaving) return;
    setFieldSaving(true);
    try {
      if (await onSaveEditDraft()) {
        setEditing(false);
        setEditBaseline(null);
      }
    } finally {
      setFieldSaving(false);
    }
  };

  return (
    <div className="profile-field">
      <div className="profile-field-heading">
        <span>{label}</span>
        {!editing && (
          <button className="inline-edit-button" type="button" disabled={locked} onClick={() => void startEditing()}>
            调整
          </button>
        )}
      </div>
      {editing ? (
        <div className="profile-field-editor">
          {kind === "boolean" ? (
            <select
              aria-label={label}
              className="draft-input"
              disabled={locked}
              value={String(editingValue ?? false)}
              onChange={(event) => change(event.target.value === "true")}
            >
              <option value="true">是</option>
              <option value="false">否</option>
            </select>
          ) : kind === "rarity" ? (
            <select
              aria-label={label}
              className="draft-input"
              disabled={locked}
              value={typeof editingValue === "string" ? editingValue : ""}
              onChange={(event) => change(event.target.value || null)}
            >
              <option value="">未确定</option>
              <option value="A">A</option>
              <option value="S">S</option>
            </select>
          ) : kind === "release_status" ? (
            <select
              aria-label={label}
              className="draft-input"
              disabled={locked}
              value={typeof editingValue === "string" ? editingValue : "unreleased"}
              onChange={(event) => change(event.target.value)}
            >
              <option value="launch">已上线</option>
              <option value="planned">已规划</option>
              <option value="unreleased">未上线</option>
              <option value="npc_only">仅 NPC</option>
            </select>
          ) : kind === "legal_age_status" ? (
            <select
              aria-label={label}
              className="draft-input"
              disabled={locked}
              value={typeof editingValue === "string" ? editingValue : "unknown"}
              onChange={(event) => change(event.target.value)}
            >
              <option value="unknown">未知</option>
              <option value="minor">未成年</option>
              <option value="adult">成年</option>
            </select>
          ) : kind === "ability_status" ? (
            <select
              aria-label={label}
              className="draft-input"
              disabled={locked}
              value={typeof editingValue === "string" ? editingValue : "none"}
              onChange={(event) => change(event.target.value)}
            >
              <option value="none">无</option>
              <option value="minor">轻微</option>
              <option value="stable">稳定</option>
              <option value="trained">经过训练</option>
              <option value="high_risk_certified">高风险认证</option>
              <option value="special_case">特殊情况</option>
            </select>
          ) : kind === "list" ? (
            <textarea
              aria-label={label}
              className="draft-input draft-textarea"
              disabled={locked}
              value={asLines(editingValue).join("\n")}
              onChange={(event) => change(event.target.value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean))}
            />
          ) : (
            <textarea
              aria-label={label}
              className="draft-input draft-textarea"
              disabled={locked}
              value={typeof editingValue === "string" ? editingValue : ""}
              onChange={(event) => change(event.target.value)}
            />
          )}
          <div className="profile-field-controls">
            <button className="button-primary" type="button" disabled={locked || fieldSaving} onClick={() => void saveEditing()}>
              {fieldSaving ? "正在保存…" : "保存此项"}
            </button>
            <button className="button-ghost" type="button" disabled={locked || fieldSaving} onClick={cancelEditing}>取消</button>
            <span>保存后只更新关联草稿，不写入正式 Canon。</span>
          </div>
        </div>
      ) : (
        <div className="profile-field-values">
          {canEdit ? (
            <p className="profile-field-draft">
              <span>编辑草稿</span>
              {display(draft)}
            </p>
          ) : (
            <p className="profile-field-formal"><span>正式版本</span>{display(base)}</p>
          )}
          {canEdit && hasDraftValue && JSON.stringify(draft) !== JSON.stringify(base) && (
            <p className="profile-field-formal"><span>正式版本</span>{display(base)}</p>
          )}
        </div>
      )}
    </div>
  );
}

function SocialConnectionsField({
  profile,
  patch,
  canEdit,
  locked,
  onEnsureEditDraft,
  onSaveEditDraft,
  characters,
  onChange,
}: {
  profile: CanonCharacterProfile;
  patch: Record<string, unknown>;
  canEdit: boolean;
  locked: boolean;
  onEnsureEditDraft: () => Promise<CharacterDraftProposal | null>;
  onSaveEditDraft: () => Promise<boolean>;
  characters: CanonEntitySummary[];
  onChange: (path: string, value: unknown | undefined) => void;
}) {
  const path = "life.social_connections";
  const current = profile.life?.social_connections ?? [];
  const hasDraftValue = Object.hasOwn(patch, path);
  const draft = hasDraftValue && Array.isArray(patch[path])
    ? patch[path] as CanonCharacterSocialConnection[]
    : current;
  const [editing, setEditing] = useState(false);
  const [editingValue, setEditingValue] = useState<CanonCharacterSocialConnection[]>(draft);
  const [editBaseline, setEditBaseline] = useState<{hasDraftValue: boolean; value: CanonCharacterSocialConnection[]} | null>(null);
  const [fieldSaving, setFieldSaving] = useState(false);

  const editingConnections = editingValue;

  const updateConnection = (index: number, field: keyof CanonCharacterSocialConnection, value: string) => {
    const next = editingConnections.map((item, itemIndex) => itemIndex === index
      ? {...item, [field]: value || (field === "target_character_id" ? null : "")}
      : item);
    setEditingValue(next);
    onChange(path, next);
  };
  const updateConnections = (next: CanonCharacterSocialConnection[]) => {
    setEditingValue(next);
    onChange(path, next);
  };
  const startEditing = async () => {
    if (locked || editing) return;
    const ensuredProposal = canEdit ? null : await onEnsureEditDraft();
    if (!canEdit && !ensuredProposal) return;
    const currentPatch = ensuredProposal?.edit_context?.accepted_changes ?? patch;
    const hasCurrentDraftValue = Object.hasOwn(currentPatch, path);
    const currentValue = hasCurrentDraftValue && Array.isArray(currentPatch[path])
      ? currentPatch[path] as CanonCharacterSocialConnection[]
      : current;
    const clone = structuredClone(currentValue);
    setEditBaseline({hasDraftValue: hasCurrentDraftValue, value: clone});
    setEditingValue(clone);
    setEditing(true);
  };
  const cancelEditing = () => {
    if (editBaseline) {
      onChange(path, editBaseline.hasDraftValue ? structuredClone(editBaseline.value) : undefined);
      setEditingValue(structuredClone(editBaseline.value));
    }
    setEditing(false);
    setEditBaseline(null);
  };
  const saveEditing = async () => {
    if (locked || fieldSaving) return;
    setFieldSaving(true);
    try {
      if (await onSaveEditDraft()) {
        setEditing(false);
        setEditBaseline(null);
      }
    } finally {
      setFieldSaving(false);
    }
  };

  return (
    <section className="relationship-section">
      <div className="profile-section-heading">
        <div>
          <h3>已确认的人物关系</h3>
          <p>来自当前 Canon。修改只进入本地草稿，关系不会自动确认为正式设定。</p>
        </div>
        {!editing && (
          <button className="button-secondary" type="button" disabled={locked} onClick={() => void startEditing()}>
            编辑关系草稿
          </button>
        )}
      </div>
      {!editing ? (
        <div className="relationship-list">
          {(hasDraftValue ? draft : current).length === 0
            ? <p className="quiet-copy">暂无已记录的人物关系。</p>
            : (hasDraftValue ? draft : current).map((connection, index) => (
              <article className="relationship-row" key={`${connection.target_character_id ?? "unlinked"}:${connection.type}:${index}`}>
                <strong>{connection.type}</strong>
                {connection.target_character_id && <code>{connection.target_character_id}</code>}
                <p>{connection.description}</p>
                {hasDraftValue && <span className="draft-status">修改草稿 · 未写入 Canon</span>}
              </article>
            ))}
        </div>
      ) : (
        <div className="relationship-editor">
          {editingConnections.map((connection, index) => (
            <div className="relationship-editor-row" key={`${connection.target_character_id ?? "unlinked"}:${index}`}>
              <label>
                <span>关系类型</span>
                <input className="draft-input" disabled={locked} value={connection.type} onChange={(event) => updateConnection(index, "type", event.target.value)} />
              </label>
              <label>
                <span>关联角色</span>
                <select className="draft-input" disabled={locked} value={connection.target_character_id ?? ""} onChange={(event) => updateConnection(index, "target_character_id", event.target.value)}>
                  <option value="">暂不关联具体角色</option>
                  {characters.map((character) => (
                    <option key={character.entity_id} value={character.entity_id}>
                      {character.name} · {character.entity_id}
                    </option>
                  ))}
                </select>
              </label>
              <label className="relationship-description">
                <span>关系说明</span>
                <textarea className="draft-input draft-textarea" disabled={locked} value={connection.description} onChange={(event) => updateConnection(index, "description", event.target.value)} />
              </label>
              <button className="button-ghost relationship-remove" type="button" disabled={locked} onClick={() => updateConnections(editingConnections.filter((_item, itemIndex) => itemIndex !== index))}>移除此项</button>
            </div>
          ))}
          <div className="profile-field-controls">
            <button className="button-secondary" type="button" disabled={locked} onClick={() => updateConnections([...editingConnections, {type: "", target_character_id: null, description: ""}])}>
              添加关系
            </button>
            <button className="button-primary" type="button" disabled={locked || fieldSaving} onClick={() => void saveEditing()}>
              {fieldSaving ? "正在保存…" : "保存关系草稿"}
            </button>
            <button className="button-ghost" type="button" disabled={locked || fieldSaving} onClick={cancelEditing}>取消</button>
          </div>
        </div>
      )}
    </section>
  );
}

function ProfileSectionContent({
  section,
  canonical,
  canonCharacters,
  proposal,
  onProposalChange,
  onEnsureEditDraft,
  onSaveEditDraft,
  editingLocked,
}: {
  section: CharacterProfileSection;
  canonical: CanonEntityDetailResponse;
  canonCharacters: CanonEntitySummary[];
  proposal: CharacterDraftProposal | null;
  onProposalChange: (proposal: CharacterDraftProposal) => void;
  onEnsureEditDraft: () => Promise<CharacterDraftProposal | null>;
  onSaveEditDraft: () => Promise<boolean>;
  editingLocked: boolean;
}) {
  const character = canonical.sections.character;
  if (!character) return <p className="quiet-copy">该实体没有角色档案。</p>;
  const profile = character.profile;
  const acceptedChanges = proposal?.edit_context?.accepted_changes ?? {};
  const proposalOnly = proposal?.edit_context?.proposal_only_changes ?? {};
  const canEdit = proposal?.mode === "EXISTING_CHARACTER_EDIT";

  const updateCanonField = (path: string, value: unknown) => {
    if (!proposal?.edit_context) return;
    const acceptedChanges = {...proposal.edit_context.accepted_changes};
    if (value === undefined) delete acceptedChanges[path];
    else acceptedChanges[path] = value;
    onProposalChange({
      ...proposal,
      edit_context: {
        ...proposal.edit_context,
        accepted_changes: acceptedChanges,
      },
    });
  };

  const updateProposalOnly = (field: string, value: string | string[] | undefined) => {
    if (!proposal?.edit_context) return;
    const proposalOnlyChanges = {...proposal.edit_context.proposal_only_changes};
    if (value === undefined) delete proposalOnlyChanges[field];
    else proposalOnlyChanges[field] = value;
    onProposalChange({
      ...proposal,
      edit_context: {
        ...proposal.edit_context,
        proposal_only_changes: proposalOnlyChanges,
      },
    });
  };

  if (section === "relationships") {
    return (
      <div className="profile-stack">
        <SocialConnectionsField
          profile={profile}
          patch={acceptedChanges}
          canEdit={canEdit}
          locked={editingLocked}
          onEnsureEditDraft={onEnsureEditDraft}
          onSaveEditDraft={onSaveEditDraft}
          characters={canonCharacters}
          onChange={updateCanonField}
        />
        <ProposalOnlyList
          title="关系设计提案"
          description="这些内容尚未成为正式人物关系。接受 AI 建议后仍只保存在修改草稿中。"
          value={proposalOnly.relationship_ideas}
          canEdit={canEdit}
          locked={editingLocked}
          onEnsureEditDraft={onEnsureEditDraft}
          onSaveEditDraft={onSaveEditDraft}
          field="relationship_ideas"
          onChange={(value) => updateProposalOnly("relationship_ideas", value)}
        />
      </div>
    );
  }

  if (section === "review") {
    const formalUpdate = proposal?.edit_context?.formal_update;
    const pendingCount = Object.keys(acceptedChanges).length;
    const proposalOnlyCount = Object.keys(proposalOnly).length;
    return (
      <div className="profile-stack">
        <div className="notice notice-warning">
          <strong>正式角色与修改草稿分开保存</strong>
          <span>只有点击档案顶部的“确认并更新角色”才会写入同一稳定 ID 的 Canon 角色。AI 提案中未接受的字段和未确认提案不会提交。</span>
        </div>
        <div className="review-facts">
          <p><span>角色 ID</span><code>{canonical.entity_id}</code></p>
          <p><span>来源版本</span><code>{canonical.source_fingerprint.slice(0, 16)}…</code></p>
          <p><span>修改草稿修订</span><strong>{proposal?.mode === "EXISTING_CHARACTER_EDIT" ? `#${proposal.edit_context?.revision_history.length ? proposal.edit_context.revision_history.length + 1 : 1}` : "尚未创建"}</strong></p>
          <p><span>待正式更新字段</span><strong>{pendingCount} 个已接受字段</strong></p>
          <p><span>未确认提案</span><strong>{proposalOnlyCount} 项</strong></p>
        </div>
        {formalUpdate?.status === "APPLIED" && (
          <div className="notice notice-success" role="status">
            <strong>正式角色已更新</strong>
            <span>{formalUpdate.updated_fields.length} 个字段已写入并从 Canon 回读；角色 ID 保持不变。</span>
          </div>
        )}
        {formalUpdate?.status === "PENDING" && (
          <div className="notice notice-warning" role="status">
            <strong>正式更新正在恢复</strong>
            <span>再次点击“继续完成正式更新”会先检查 Canon 是否已包含这批草稿字段，再安全完成或报告版本冲突。</span>
          </div>
        )}
        {formalUpdate?.status === "FAILED" && (
          <div className="notice notice-warning" role="status">
            <strong>上次正式更新未完成</strong>
            <span>修改草稿仍然保留。修复显示的错误后可以再次确认。</span>
          </div>
        )}
        <p className="quiet-copy">正式确认会检查当前 Canon 版本并运行 CanonChecker；版本冲突或校验失败时保留草稿，不覆盖正式角色。</p>
        {proposal?.edit_context?.revision_history.length ? (
          <details className="history-details">
            <summary>查看修改历史（{proposal.edit_context.revision_history.length} 个保存版本）</summary>
            <ol>
              {proposal.edit_context.revision_history.slice().reverse().map((revision) => (
                <li key={revision.revision}>
                  <strong>修订 {revision.revision}</strong>
                  <span>{new Date(revision.saved_at).toLocaleString()}</span>
                  <span>{Object.keys(revision.accepted_changes).length} 个字段修改</span>
                </li>
              ))}
            </ol>
          </details>
        ) : null}
        {canonical.provenance.length > 0 && (
          <details className="history-details">
            <summary>Canon 来源信息</summary>
            <p>{canonical.provenance.map((item) => item.source_type).join("、")}</p>
          </details>
        )}
      </div>
    );
  }

  if (section === "weapon") {
    return (
      <ExistingWeaponDesignSection
        profile={profile}
        patch={acceptedChanges}
        canEdit={canEdit}
        locked={editingLocked}
        onEnsureEditDraft={onEnsureEditDraft}
        onSaveEditDraft={onSaveEditDraft}
        onChange={updateCanonField}
      />
    );
  }

  const fields: Array<{path: string; label: string}> = section === "overview"
    ? [
      {path: "name.display_name", label: "姓名"},
      {path: "basic_profile.gender", label: "性别"},
      {path: "basic_profile.legal_age_status", label: "成年状态"},
      {path: "basic_profile.occupation", label: "职业或身份"},
      {path: "basic_profile.workplace_or_school", label: "所属单位"},
      {path: "identity.faction_id", label: "所属组织 ID"},
      {path: "identity.roles", label: "角色用途与组织身份"},
      {path: "gameplay.playable", label: "可玩角色"},
      {path: "gameplay.rarity", label: "稀有度（可选）"},
      {path: "gameplay.release_status", label: "角色状态"},
      {path: "character_hook.first_impression", label: "一句话人物定位"},
      {path: "social_identity.public_reputation", label: "公众印象"},
    ]
    : section === "personality"
      ? [
        {path: "personality.surface_traits", label: "外在性格"},
        {path: "personality.underlying_traits", label: "内在特质"},
        {path: "personality.values", label: "价值观"},
        {path: "personality.contradictions", label: "内在矛盾"},
        {path: "personality.habits", label: "行为习惯"},
        {path: "personality.dislikes", label: "不喜欢的事物"},
      ]
      : section === "background"
        ? [
          {path: "narrative.core_theme", label: "人物主题"},
          {path: "narrative.background", label: "经历与背景"},
          {path: "narrative.personal_conflict", label: "个人冲突"},
          {path: "narrative.story_entry_points", label: "故事入口"},
          {path: "narrative.growth_direction", label: "成长方向"},
          {path: "life.current_concerns", label: "当前关注"},
          {path: "life.routine", label: "日常经历"},
          {path: "life.hobbies", label: "兴趣爱好"},
        ]
        : section === "voice"
          ? [
            {path: "agent_profile.knowledge_style", label: "知识表达方式"},
            {path: "agent_profile.speech_style", label: "说话风格"},
            {path: "agent_profile.communication_habits", label: "沟通习惯"},
            {path: "agent_profile.default_information_behavior", label: "默认信息行为"},
          ]
          : section === "other"
            ? [
              {path: "character_hook.memorable_contrast", label: "人物反差"},
              {path: "ability.status", label: "能力状态"},
              {path: "ability.rule", label: "能力规则"},
              {path: "ability.trigger", label: "能力触发"},
              {path: "ability.limitation", label: "能力限制"},
              {path: "ability.everyday_uses", label: "日常用途"},
              {path: "ability.professional_uses", label: "专业用途"},
              {path: "ability.risks", label: "相关风险"},
              {path: "social_identity.professional_reputation", label: "职业声誉"},
            ]
            : [];

  return (
    <div className="profile-field-list">
      {fields.map((field) => (
        <CanonField
          key={field.path}
          profile={profile}
          path={field.path}
          label={field.label}
          patch={acceptedChanges}
          canEdit={canEdit}
          locked={editingLocked}
          onEnsureEditDraft={onEnsureEditDraft}
          onSaveEditDraft={onSaveEditDraft}
          onChange={updateCanonField}
        />
      ))}
      {section === "background" && (
        <ProposalOnlyText
          title="背景补充提案"
          description="当前 Canon 没有单一的‘背景’字段；这段内容保留为设计提案，不会覆盖多个正式字段。"
          value={proposalOnly.background}
          canEdit={canEdit}
          locked={editingLocked}
          onEnsureEditDraft={onEnsureEditDraft}
          onSaveEditDraft={onSaveEditDraft}
          field="background"
          onChange={(value) => updateProposalOnly("background", value)}
        />
      )}
      {section === "overview" && profile.gameplay?.playable === false && (
        <p className="quiet-copy">NPC 的稀有度为可选信息；未填写不会影响档案完整度。</p>
      )}
    </div>
  );
}

function ExistingWeaponDesignSection({
  profile,
  patch,
  canEdit,
  locked,
  onEnsureEditDraft,
  onSaveEditDraft,
  onChange,
}: {
  profile: CanonCharacterProfile;
  patch: Record<string, unknown>;
  canEdit: boolean;
  locked: boolean;
  onEnsureEditDraft: () => Promise<CharacterDraftProposal | null>;
  onSaveEditDraft: () => Promise<boolean>;
  onChange: (path: string, value: unknown | undefined) => void;
}) {
  const formalWeapon = profile.weapon_design ?? null;
  const hasDraftValue = Object.hasOwn(patch, "weapon_design");
  const draftValue = hasDraftValue ? patch.weapon_design : formalWeapon;
  const draftContent = weaponDesignContent(draftValue);
  const formalContent = weaponDesignContent(formalWeapon);
  const [editing, setEditing] = useState(false);
  const [editingValue, setEditingValue] = useState<WeaponDesignContent>(draftContent);
  const [baseline, setBaseline] = useState<{hasDraftValue: boolean; value: unknown} | null>(null);
  const [fieldSaving, setFieldSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const differsFromFormal = hasDraftValue
    && JSON.stringify(draftContent) !== JSON.stringify(formalContent);

  const startEditing = async () => {
    if (locked || editing) return;
    const ensuredProposal = canEdit ? null : await onEnsureEditDraft();
    if (!canEdit && !ensuredProposal) return;
    const currentPatch = ensuredProposal?.edit_context?.accepted_changes ?? patch;
    const hasCurrentDraftValue = Object.hasOwn(currentPatch, "weapon_design");
    const currentValue = hasCurrentDraftValue ? currentPatch.weapon_design : formalWeapon;
    setBaseline({hasDraftValue: hasCurrentDraftValue, value: cloneFieldValue(currentValue)});
    setEditingValue(weaponDesignContent(currentValue));
    setError(null);
    setEditing(true);
  };

  const changeField = (field: WeaponDesignFieldKey, value: string) => {
    const next = {...editingValue, [field]: value};
    setEditingValue(next);
    onChange("weapon_design", next);
    setError(null);
  };

  const cancelEditing = () => {
    if (baseline) onChange("weapon_design", baseline.hasDraftValue ? baseline.value : undefined);
    setEditing(false);
    setBaseline(null);
    setEditingValue(draftContent);
    setError(null);
  };

  const saveEditing = async () => {
    if (locked || fieldSaving) return;
    if (!hasWeaponDesignContent(editingValue)) {
      setError("请完整填写名称、形态、类别、使用方式、战斗表现、性质、人物关联和限制。");
      return;
    }
    setFieldSaving(true);
    try {
      if (await onSaveEditDraft()) {
        setEditing(false);
        setBaseline(null);
        setError(null);
      }
    } finally {
      setFieldSaving(false);
    }
  };

  const statusLabel = hasDraftValue
    ? "编辑草稿 · 尚未正式确认"
    : formalWeapon?.design_status === "CONFIRMED" ? "正式确认" : "未设定";
  const combatNote = profile.combat?.notes;
  const hasSkillConflict = typeof combatNote === "string" && combatNote.includes("冲突");

  return (
    <div className="profile-stack weapon-design-section">
      <section className="profile-field">
        <div className="profile-field-heading">
          <div>
            <h3>角色签名武器</h3>
            <p className="quiet-copy">类别为自由描述，可使用异常生命、异象物品、植物、结界媒介等原创形式。</p>
          </div>
          {!editing && <button className="inline-edit-button" type="button" disabled={locked} onClick={() => void startEditing()}>调整</button>}
        </div>
        <p className={hasDraftValue ? "profile-field-draft" : "profile-field-formal"}>
          <span>{statusLabel}</span>
          {draftContent.name || "未填写武器设定"}
        </p>
        {editing ? (
          <div className="weapon-design-editor">
            {WEAPON_DESIGN_FIELDS.map(({key, label, multiline}) => (
              <label className={`weapon-design-input ${multiline ? "weapon-design-input-multiline" : ""}`} key={key}>
                <span>{label}</span>
                {multiline ? (
                  <textarea
                    className="draft-input draft-textarea"
                    aria-label={label}
                    maxLength={4000}
                    disabled={locked || fieldSaving}
                    value={editingValue[key]}
                    onChange={(event) => changeField(key, event.target.value)}
                  />
                ) : (
                  <input
                    className="draft-input"
                    aria-label={label}
                    maxLength={2000}
                    disabled={locked || fieldSaving}
                    value={editingValue[key]}
                    onChange={(event) => changeField(key, event.target.value)}
                  />
                )}
              </label>
            ))}
            {error && <p className="notice" role="alert">{error}</p>}
            <div className="profile-field-controls">
              <button className="button-primary" type="button" disabled={locked || fieldSaving} onClick={() => void saveEditing()}>
                {fieldSaving ? "正在保存…" : "保存武器草稿"}
              </button>
              <button className="button-ghost" type="button" disabled={locked || fieldSaving} onClick={cancelEditing}>取消</button>
              <span>保存后只更新关联角色草稿；正式版本需在顶部确认更新。</span>
            </div>
          </div>
        ) : (
          <div className="weapon-design-readout">
            {WEAPON_DESIGN_FIELDS.map(({key, label}) => (
              <div className="weapon-design-readout-row" key={key}>
                <strong>{label}</strong>
                <p>{draftContent[key] || "未填写"}</p>
              </div>
            ))}
            {differsFromFormal && (
              <details className="history-details">
                <summary>查看正式版本对照</summary>
                {WEAPON_DESIGN_FIELDS.map(({key, label}) => (
                  <div className="weapon-design-readout-row" key={`formal:${key}`}>
                    <strong>正式版 · {label}</strong>
                    <p>{formalContent[key] || "未填写"}</p>
                  </div>
                ))}
              </details>
            )}
          </div>
        )}
      </section>
      {hasSkillConflict && (
        <div className="notice notice-warning" role="status">
          <strong>武器与现有技能动作需复核</strong>
          <span>{combatNote}</span>
          <span>本次仅确认武器资料；现有技能、数值与命座没有自动改写。</span>
        </div>
      )}
      {!formalWeapon && !hasDraftValue && (
        <p className="quiet-copy">NPC 可以不填写武器。该字段不会要求稀有度，也不会自动创建战斗技能。</p>
      )}
    </div>
  );
}

function ProposalOnlyText({
  title,
  description,
  field,
  value,
  canEdit,
  locked,
  onEnsureEditDraft,
  onSaveEditDraft,
  onChange,
}: {
  title: string;
  description: string;
  field: string;
  value: unknown;
  canEdit: boolean;
  locked: boolean;
  onEnsureEditDraft: () => Promise<CharacterDraftProposal | null>;
  onSaveEditDraft: () => Promise<boolean>;
  onChange: (value: string | undefined) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [editingValue, setEditingValue] = useState(typeof value === "string" ? value : "");
  const [editBaseline, setEditBaseline] = useState<{hasDraftValue: boolean; value: string} | null>(null);
  const [fieldSaving, setFieldSaving] = useState(false);
  const text = typeof value === "string" ? value : "";
  const startEditing = async () => {
    if (locked || editing) return;
    const ensuredProposal = canEdit ? null : await onEnsureEditDraft();
    if (!canEdit && !ensuredProposal) return;
    const changes = ensuredProposal?.edit_context?.proposal_only_changes;
    const hasDraftValue = changes ? Object.hasOwn(changes, field) : value !== undefined;
    const currentValue = typeof changes?.[field] === "string" ? changes[field] as string : text;
    setEditBaseline({hasDraftValue, value: currentValue});
    setEditingValue(currentValue);
    setEditing(true);
  };
  const change = (next: string) => {
    setEditingValue(next);
    onChange(next);
  };
  const cancelEditing = () => {
    if (editBaseline) {
      onChange(editBaseline.hasDraftValue ? editBaseline.value : undefined);
      setEditingValue(editBaseline.value);
    }
    setEditing(false);
    setEditBaseline(null);
  };
  const saveEditing = async () => {
    if (locked || fieldSaving) return;
    setFieldSaving(true);
    try {
      if (await onSaveEditDraft()) {
        setEditing(false);
        setEditBaseline(null);
      }
    } finally {
      setFieldSaving(false);
    }
  };
  return (
    <section className="proposal-only-block">
      <div className="profile-section-heading">
        <div><h3>{title}</h3><p>{description}</p></div>
        {!editing && <button className="inline-edit-button" type="button" disabled={locked} onClick={() => void startEditing()}>调整</button>}
      </div>
      {editing ? (
        <div className="profile-field-editor">
          <textarea className="draft-input draft-textarea" disabled={locked} value={editingValue} aria-label={title} onChange={(event) => change(event.target.value)} />
          <div className="profile-field-controls">
            <button className="button-primary" type="button" disabled={locked || fieldSaving} onClick={() => void saveEditing()}>
              {fieldSaving ? "正在保存…" : "保存此项"}
            </button>
            <button className="button-ghost" type="button" disabled={locked || fieldSaving} onClick={cancelEditing}>取消</button>
            <span>保存后只更新关联草稿，不写入正式 Canon。</span>
          </div>
        </div>
      ) : canEdit ? (
        <p className="profile-field-draft"><span>编辑草稿提案</span>{text || "暂无提案"}</p>
      ) : <p className="profile-field-value">{text || "暂无提案"}</p>}
    </section>
  );
}

function ProposalOnlyList({
  title,
  description,
  field,
  value,
  canEdit,
  locked,
  onEnsureEditDraft,
  onSaveEditDraft,
  onChange,
}: {
  title: string;
  description: string;
  field: string;
  value: unknown;
  canEdit: boolean;
  locked: boolean;
  onEnsureEditDraft: () => Promise<CharacterDraftProposal | null>;
  onSaveEditDraft: () => Promise<boolean>;
  onChange: (value: string[] | undefined) => void;
}) {
  const [editing, setEditing] = useState(false);
  const lines = asLines(value);
  const [editingLines, setEditingLines] = useState(lines);
  const [editBaseline, setEditBaseline] = useState<{hasDraftValue: boolean; value: string[]} | null>(null);
  const [fieldSaving, setFieldSaving] = useState(false);
  const startEditing = async () => {
    if (locked || editing) return;
    const ensuredProposal = canEdit ? null : await onEnsureEditDraft();
    if (!canEdit && !ensuredProposal) return;
    const changes = ensuredProposal?.edit_context?.proposal_only_changes;
    const hasDraftValue = changes ? Object.hasOwn(changes, field) : value !== undefined;
    const nextLines = asLines(changes?.[field] ?? value);
    setEditBaseline({hasDraftValue, value: nextLines});
    setEditingLines(nextLines);
    setEditing(true);
  };
  const change = (next: string[]) => {
    setEditingLines(next);
    onChange(next);
  };
  const cancelEditing = () => {
    if (editBaseline) {
      onChange(editBaseline.hasDraftValue ? editBaseline.value : undefined);
      setEditingLines(editBaseline.value);
    }
    setEditing(false);
    setEditBaseline(null);
  };
  const saveEditing = async () => {
    if (locked || fieldSaving) return;
    setFieldSaving(true);
    try {
      if (await onSaveEditDraft()) {
        setEditing(false);
        setEditBaseline(null);
      }
    } finally {
      setFieldSaving(false);
    }
  };
  return (
    <section className="proposal-only-block">
      <div className="profile-section-heading">
        <div><h3>{title}</h3><p>{description}</p></div>
        {!editing && <button className="inline-edit-button" type="button" disabled={locked} onClick={() => void startEditing()}>调整</button>}
      </div>
      {editing ? (
        <div className="profile-field-editor">
          <textarea className="draft-input draft-textarea" disabled={locked} value={editingLines.join("\n")} aria-label={title} onChange={(event) => change(event.target.value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean))} />
          <div className="profile-field-controls">
            <button className="button-primary" type="button" disabled={locked || fieldSaving} onClick={() => void saveEditing()}>
              {fieldSaving ? "正在保存…" : "保存此项"}
            </button>
            <button className="button-ghost" type="button" disabled={locked || fieldSaving} onClick={cancelEditing}>取消</button>
            <span>保存后只更新关联草稿，不写入正式 Canon。</span>
          </div>
        </div>
      ) : canEdit ? (
        lines.length > 0
          ? <ul className="profile-bullets">{lines.map((item, index) => <li key={`${item}:${index}`}>{item}</li>)}</ul>
          : <p className="profile-field-draft"><span>编辑草稿提案</span>暂无提案</p>
      ) : lines.length > 0 ? <ul className="profile-bullets">{lines.map((item, index) => <li key={`${item}:${index}`}>{item}</li>)}</ul> : <p className="profile-field-value">暂无提案</p>}
    </section>
  );
}

function ProposalField({
  label,
  field,
  proposal,
  isEditing,
  onChange,
  multiline = false,
  list = false,
}: {
  label: string;
  field: string;
  proposal: CharacterDraftProposal;
  isEditing: boolean;
  onChange: (proposal: CharacterDraftProposal) => void;
  multiline?: boolean;
  list?: boolean;
}) {
  const text = getProposalText(proposal, field);
  const change = (value: string) => {
    const next: unknown = list
      ? value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean)
      : value || null;
    onChange({...proposal, [field]: next});
  };
  return (
    <div className="profile-field">
      <div className="profile-field-heading"><span>{label}</span></div>
      {isEditing ? (
        multiline || list
          ? <textarea className="draft-input draft-textarea" aria-label={label} value={text} onChange={(event) => change(event.target.value)} />
          : <input className="draft-input" aria-label={label} value={text} onChange={(event) => change(event.target.value)} />
      ) : (
        list ? <ul className="profile-bullets">{text.split(/\r?\n/).filter(Boolean).map((item, index) => <li key={`${item}:${index}`}>{item}</li>)}</ul>
          : <p className="profile-field-value">{text || "未填写"}</p>
      )}
    </div>
  );
}

function NewProposalContent({
  section,
  proposal,
  onChange,
  isEditing,
}: {
  section: CharacterProfileSection;
  proposal: CharacterDraftProposal;
  onChange: (proposal: CharacterDraftProposal) => void;
  isEditing: boolean;
}) {
  if (section === "weapon") {
    return <NewWeaponProposalSection proposal={proposal} onChange={onChange} isEditing={isEditing} />;
  }

  const fields: Array<{name: string; field: string; multiline?: boolean; list?: boolean}> = section === "overview"
    ? [
      {name: "姓名", field: "name"},
      {name: "职业", field: "occupation"},
      {name: "社会身份", field: "social_role"},
      {name: "一句话人物定位", field: "design_pitch", multiline: true},
    ]
    : section === "personality"
      ? [{name: "性格与行为特点", field: "personality", multiline: true, list: true}]
      : section === "background"
        ? [
          {name: "背景经历", field: "background", multiline: true},
          {name: "故事入口", field: "story_hook", multiline: true},
        ]
        : section === "relationships"
          ? [{name: "关系设计提案（尚未建立正式关系）", field: "relationship_ideas", multiline: true, list: true}]
          : section === "voice"
            ? [{name: "知识范围提案", field: "knowledge_scope", multiline: true}]
            : section === "other"
              ? [{name: "能力构想", field: "ability_concept", multiline: true}]
              : [];

  if (section === "review") {
    return (
      <div className="profile-stack">
        <p className="quiet-copy">请先保存提案，再运行严格草案校验。校验通过仍不会写入正式 Canon。</p>
        <div className="notice notice-warning">
          <strong>角色用途与稀有度的验证范围</strong>
          <span>当前 Web 提案会保存可玩角色/NPC 与可选稀有度；严格 CharacterDraft 合同尚未包含这两个字段，因此当前校验不会验证或写入它们。</span>
        </div>
      </div>
    );
  }
  if (fields.length === 0) return <p className="quiet-copy">当前提案没有可显示的内容。</p>;
  return (
    <div className="profile-field-list">
      {fields.map((field) => (
        <ProposalField
          key={field.field}
          label={field.name}
          field={field.field}
          proposal={proposal}
          isEditing={isEditing}
          onChange={onChange}
          multiline={field.multiline}
          list={field.list}
        />
      ))}
      {section === "overview" && (
        <>
          <div className="profile-field">
            <div className="profile-field-heading"><span>角色用途</span></div>
            {isEditing ? (
              <select
                className="draft-input"
                aria-label="角色用途"
                value={proposal.playable === null ? "" : String(proposal.playable)}
                onChange={(event) => onChange({...proposal, playable: event.target.value === "" ? null : event.target.value === "true"})}
              >
                <option value="">未指定</option>
                <option value="true">可玩角色</option>
                <option value="false">NPC</option>
              </select>
            ) : (
              <p className="profile-field-value">{proposal.playable === null ? "未指定" : proposal.playable ? "可玩角色" : "NPC"}</p>
            )}
            <p className="quiet-copy">角色用途是本提案的可选字段；切换用途不会删除其他设定。</p>
          </div>
          <div className="profile-field">
            <div className="profile-field-heading"><span>稀有度（可选）</span></div>
            {isEditing ? (
              <select
                className="draft-input"
                aria-label="稀有度（可选）"
                value={proposal.rarity ?? ""}
                onChange={(event) => onChange({...proposal, rarity: event.target.value === "" ? null : event.target.value as "A" | "S"})}
              >
                <option value="">未确定</option>
                <option value="A">A</option>
                <option value="S">S</option>
              </select>
            ) : (
              <p className="profile-field-value">{proposal.rarity ?? "未确定"}</p>
            )}
            <p className="quiet-copy">NPC 可不填写；未确定不影响设计草稿保存。</p>
          </div>
          <div className="profile-field">
            <div className="profile-field-heading"><span>战斗定位</span></div>
            <p className="profile-field-value">{proposal.combat_role_profile.primary_role ?? "未指定"}{proposal.combat_role_profile.secondary_roles.length ? ` · ${proposal.combat_role_profile.secondary_roles.join("、")}` : ""}</p>
            <p className="quiet-copy">技能与战斗机制请在独立 Combat Designer 中设计。</p>
          </div>
        </>
      )}
    </div>
  );
}

function NewWeaponProposalSection({
  proposal,
  onChange,
  isEditing,
}: {
  proposal: CharacterDraftProposal;
  onChange: (proposal: CharacterDraftProposal) => void;
  isEditing: boolean;
}) {
  const content = weaponDesignContent(proposal.weapon_design);
  const hasAnyContent = WEAPON_DESIGN_FIELDS.some(({key}) => Boolean(content[key].trim()));

  const changeField = (field: WeaponDesignFieldKey, value: string) => {
    const next = {...content, [field]: value};
    const hasContent = WEAPON_DESIGN_FIELDS.some(({key}) => Boolean(next[key].trim()));
    onChange({
      ...proposal,
      weapon_design: hasContent
        ? {...next, design_status: "UNREVIEWED"}
        : null,
    });
  };

  return (
    <div className="profile-stack weapon-design-section">
      <section className="profile-field">
        <div className="profile-field-heading">
          <div>
            <h3>武器设定提案</h3>
            <p className="quiet-copy">AI 提案始终未确认；保存提案不会写入 Canon。类别自由填写，不限传统武器类型。</p>
          </div>
          <span className="status-pill status-draft">{proposal.weapon_design ? "待审核" : "未提供"}</span>
        </div>
        {isEditing ? (
          <div className="weapon-design-editor">
            {WEAPON_DESIGN_FIELDS.map(({key, label, multiline}) => (
              <label className={`weapon-design-input ${multiline ? "weapon-design-input-multiline" : ""}`} key={key}>
                <span>{label}</span>
                {multiline ? (
                  <textarea
                    className="draft-input draft-textarea"
                    aria-label={label}
                    maxLength={4000}
                    value={content[key]}
                    onChange={(event) => changeField(key, event.target.value)}
                  />
                ) : (
                  <input
                    className="draft-input"
                    aria-label={label}
                    maxLength={2000}
                    value={content[key]}
                    onChange={(event) => changeField(key, event.target.value)}
                  />
                )}
              </label>
            ))}
          </div>
        ) : hasAnyContent ? (
          <div className="weapon-design-readout">
            {WEAPON_DESIGN_FIELDS.map(({key, label}) => (
              <div className="weapon-design-readout-row" key={key}>
                <strong>{label}</strong>
                <p>{content[key] || "未填写"}</p>
              </div>
            ))}
          </div>
        ) : (
          <p className="profile-field-value">AI 尚未提供武器设定。可在“编辑草稿”中补充；NPC 可以留空。</p>
        )}
      </section>
    </div>
  );
}

export function CharacterProfileCanvas(props: CharacterProfileCanvasProps) {
  const {
    mode,
    canonical,
    canonCharacters,
    proposal,
    generation,
    record,
    validation,
    sourceStale,
    saving,
    saveError,
    isDirty,
    editingLocked,
    section,
    onSectionChange,
    onProposalChange,
    onSelectConceptDirection,
    reexpandingConceptId,
    reexpandError,
    reexpandStatus,
    reexpandPhase,
    reexpandStartedAt,
    reexpandSwitching = false,
    cachedConceptIds,
    onEnsureEditDraft,
    onSaveEditDraft,
    onSave,
    onValidate,
    onPublish,
    validationError,
    validationPending,
    onConfirmUpdate,
    formalUpdatePending,
    formalUpdateError,
    onEditModeChange,
    isEditing,
  } = props;

  const title = mode === "existing_character"
    ? canonical?.sections.character?.display_name ?? canonical?.name ?? "已有角色"
    : proposal?.name ?? "新角色设计";
  const existingEdit = proposal?.mode === "EXISTING_CHARACTER_EDIT";
  const pendingCanonicalFields = Object.keys(proposal?.edit_context?.accepted_changes ?? {}).length;
  const proposalOnlyCount = Object.keys(proposal?.edit_context?.proposal_only_changes ?? {}).length;
  const hasPendingAiDecision = proposal?.edit_context?.ai_history.some((item) =>
    Object.values(item.field_decisions).some((decision) => decision === "PENDING"),
  ) ?? false;
  const hasUnconfirmedChanges = existingEdit
    && (pendingCanonicalFields > 0 || proposalOnlyCount > 0 || hasPendingAiDecision);
  const formalUpdate = proposal?.edit_context?.formal_update;
  const needsSave = proposal !== null && (record === null || isDirty);
  const canSave = needsSave && !saving && !editingLocked;
  const canConfirmUpdate = existingEdit
    && record !== null
    && pendingCanonicalFields > 0
    && !sourceStale
    && !saving
    && !editingLocked;

  return (
    <main className="workbench-main" aria-label="人物档案工作区">
      <header className="workbench-profile-header">
        <div className="workbench-heading-copy">
          <p className="workspace-kicker">{mode === "existing_character" ? "Canon 人物档案" : "新角色提案"}</p>
          <h1 tabIndex={-1}>{title}</h1>
          <div className="workbench-meta-row">
            <span className={`status-pill ${mode === "existing_character" ? "status-canon" : "status-draft"}`}>
              {mode === "existing_character" ? "正式版本" : "新角色设计"}
            </span>
            {existingEdit && <span className="status-pill status-draft">编辑草稿</span>}
            {hasUnconfirmedChanges && <span className="status-pill status-warning">存在未确认修改</span>}
            {(proposal || record) && (
              <span role="status" className={needsSave && !saving ? "dirty-indicator" : undefined}>
                {saving ? "正在保存…" : needsSave ? (record ? "有未保存修改" : "草稿尚未保存") : "已保存到本机"}
              </span>
            )}
            {record && !needsSave && !saving && (
              <>
                <Link href="/saved-characters">在我的作品中查看</Link>
                {isEditing && <span>修改内容后可保存</span>}
              </>
            )}
          </div>
          {(canonical || record) && (
            <details className="profile-technical-details">
              <summary>技术详情</summary>
              {canonical && <p>角色 ID：{canonical.entity_id}</p>}
              {record && <p>提案 ID：{record.proposal_id} · 草稿修订 {record.revision}</p>}
            </details>
          )}
        </div>
        <div className="workbench-profile-actions">
          {mode === "new_character" && proposal && !isEditing && (
            <button className="button-secondary" type="button" disabled={editingLocked} onClick={() => onEditModeChange(true)}>
              编辑草稿
            </button>
          )}
          {mode === "new_character" && proposal && isEditing && (
            <button className="button-secondary" type="button" disabled={editingLocked} onClick={() => onEditModeChange(false)}>
              完成编辑
            </button>
          )}
          {(needsSave || saving) && (
            <button className="button-primary" type="button" disabled={!canSave} onClick={onSave}>
              {saving ? "正在保存…" : saveError ? "重试保存" : record ? "保存修改" : "保存角色草稿"}
            </button>
          )}
          {existingEdit && (
            <button
              className="button-primary"
              type="button"
              disabled={!canConfirmUpdate || formalUpdatePending}
              onClick={onConfirmUpdate}
            >
              {formalUpdatePending
                ? "正在审核并更新…"
                : formalUpdate?.status === "PENDING"
                  ? "继续完成正式更新"
                  : "确认并更新角色"}
            </button>
          )}
          {mode === "new_character" && proposal && (
            record?.published_character_id ? (
              <Link className="button-secondary" href={"/canon/" + encodeURIComponent(record.published_character_id)}>
                查看正式角色
              </Link>
            ) : (
              <button className="button-primary" type="button" disabled={saving || editingLocked} onClick={onPublish}>
                {validationPending ? "正在校验角色…" : "加入正式世界观"}
              </button>
            )
          )}
        </div>
      </header>

      {sourceStale && (
        <div className="notice notice-warning" role="alert">
          <strong>Canon 来源已变化</strong>
          <span>此草稿基于旧版本角色资料。为避免覆盖新内容，请重新载入角色并创建一份新草稿。</span>
        </div>
      )}
      {saveError && <div className="notice" role="alert"><strong>草稿未保存</strong><span>{saveError}</span></div>}
      {validationError && <div className="notice" role="alert"><span>{validationError}</span></div>}
      {formalUpdateError && (
        <div className="notice" role="alert">
          <strong>正式更新未完成</strong>
          <span>{formalUpdateError}</span>
        </div>
      )}

      {mode === "existing_character" && proposal?.mode === "EXISTING_CHARACTER_EDIT" && (
        <div className="notice notice-warning" role="status">
          <strong>当前编辑的是关联草稿</strong>
          <span>保存和接受 AI 建议都只更新关联草稿；只有点击“确认并更新角色”才会审核并写入同一稳定 ID 的正式 Canon。</span>
        </div>
      )}

        {mode === "new_character" && proposal && generation && (
          <ConceptDirectionCards
            candidates={generation.concept_candidates ?? []}
            selection={generation.concept_selection}
            disabled={editingLocked}
            onSelect={onSelectConceptDirection}
            reexpandingConceptId={reexpandingConceptId}
            reexpandError={reexpandError}
            reexpandStatus={reexpandStatus}
            reexpandPhase={reexpandPhase}
            cachedConceptIds={cachedConceptIds}
          />
        )}

      {mode === "new_character" && proposal && generation && (
        <ProposalNameChoices
          design={generation.audit?.naming_design}
          proposal={proposal}
          disabled={editingLocked || saving || Boolean(reexpandingConceptId)}
          onChange={onProposalChange}
        />
      )}

      {(canonical || proposal) && <nav className="profile-section-tabs" aria-label="人物档案分类">
        {sections.map((item) => (
          <button
            key={item.id}
            type="button"
            className="profile-section-tab"
            aria-current={section === item.id ? "page" : undefined}
            onClick={() => onSectionChange(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>}

      <section className="profile-canvas-section" aria-label={sections.find((item) => item.id === section)?.label}>
        {mode === "existing_character" && canonical ? (
          <>
            <div className="profile-section-heading">
              <div>
                <h2>{sections.find((item) => item.id === section)?.label}</h2>
                <p>{existingEdit
                  ? "当前显示编辑草稿；有变化的字段下方保留正式版本对照。"
                  : "当前显示正式版本；点击字段旁的“调整”即可开始编辑。"}</p>
              </div>
              <span className={`status-pill ${existingEdit ? "status-draft" : "status-canon"}`}>
                {existingEdit ? "编辑草稿" : "正式版本"}
              </span>
            </div>
            {proposal?.mode === "EXISTING_CHARACTER_EDIT" ? (
              <ProfileSectionContent
                section={section}
                canonical={canonical}
                canonCharacters={canonCharacters}
                proposal={proposal}
                onProposalChange={onProposalChange}
                onEnsureEditDraft={onEnsureEditDraft}
                onSaveEditDraft={onSaveEditDraft}
                editingLocked={editingLocked}
              />
            ) : section === "relationships" ? (
              <ProfileSectionContent
                section={section}
                canonical={canonical}
                canonCharacters={canonCharacters}
                proposal={null}
                onProposalChange={onProposalChange}
                onEnsureEditDraft={onEnsureEditDraft}
                onSaveEditDraft={onSaveEditDraft}
                editingLocked={editingLocked}
              />
            ) : (
              <ProfileSectionContent
                section={section}
                canonical={canonical}
                canonCharacters={canonCharacters}
                proposal={null}
                onProposalChange={onProposalChange}
                onEnsureEditDraft={onEnsureEditDraft}
                onSaveEditDraft={onSaveEditDraft}
                editingLocked={editingLocked}
              />
            )}
          </>
        ) : mode === "new_character" && proposal?.mode !== "EXISTING_CHARACTER_EDIT" && proposal ? (
          <>
            <div className="profile-section-heading">
              <div>
                <h2>{sections.find((item) => item.id === section)?.label}</h2>
                <p>{proposal.review_status === "VALIDATED" ? "严格草案校验通过" : "提案可继续编辑和保存"}</p>
              </div>
              <span className="status-pill status-draft">{proposal.review_status === "VALIDATED" ? "已校验" : "待审核"}</span>
            </div>
            <NewProposalContent
              section={section}
              proposal={proposal}
              onChange={onProposalChange}
              isEditing={isEditing}
            />
            {section === "review" && validation && (
              <div className="validation-summary">
                <h3>{validation.status === "VALIDATED" ? "校验通过" : "仍需处理"}</h3>
                {validation.validation?.validators.map((item, index) => (
                  <p key={`${item.name}:${index}`}><strong>{item.status}</strong> · {item.name} · {item.message}</p>
                ))}
                {validation.missing_fields.length > 0 && (
                  <p>待补充字段：{validation.missing_fields.map((field) => ({
                    name: "姓名", occupation: "职业", social_role: "社会身份", design_pitch: "人物定位",
                    personality: "人物设定", background: "经历与背景", story_hook: "剧情钩子",
                    ability_concept: "能力设定", knowledge_scope: "知识范围", weapon_design: "武器设定",
                    visual_direction: "视觉设计",
                  })[field] ?? field).join("、")}</p>
                )}
              </div>
            )}
            {section === "review" && generation && (
              <details className="history-details">
                <summary>生成调用信息</summary>
                <p>{generation.model_invocations.length} 次模型调用 · {generation.usage_summary.known_total_tokens ?? "未知"} tokens</p>
              </details>
            )}
            {section === "review" && !record?.published_character_id && (
              <button className="button-secondary" type="button" disabled={editingLocked} onClick={onValidate}>
                仅校验草稿
              </button>
            )}
          </>
        ) : mode === "new_character" && (reexpandStatus === "PENDING" || reexpandStatus === "RUNNING") ? (
          <CharacterGenerationActivity
            status={reexpandStatus}
            phase={reexpandPhase}
            startedAt={reexpandStartedAt}
            switching={reexpandSwitching}
          />
        ) : (
          <div className="canvas-empty-state">
            <strong>{mode === "new_character" ? "开始设计新角色" : "从左侧选择一位角色"}</strong>
            <span>{mode === "new_character" ? "在右侧 AI 助手填写自然语言需求。" : "选择角色后会读取其当前 Canon 档案。"}</span>
          </div>
        )}
      </section>
    </main>
  );
}
