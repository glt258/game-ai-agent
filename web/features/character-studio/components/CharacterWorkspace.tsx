import type {CharacterDraft, CharacterGenerationResponse, CharacterSkillAssociation, CharacterValidationResponse, ValidatorResult} from "../../../lib/api/types";
import Link from "next/link";
import type {DraftEdit, EditableDraftField} from "../studio-state";
import {CanonBasisView} from "./views/CanonBasisView";
import {CharacterView} from "./views/CharacterView";
import {CombatView} from "./views/CombatView";
import {PlanView} from "./views/PlanView";
import {CharacterEditForm} from "./CharacterEditForm";
import {DesignChecksView} from "./views/DesignChecksView";
import {TechnicalDetailsView} from "./views/TechnicalDetailsView";
import {projectCharacterPlanner, projectSavedCharacterDraft} from "../character-planner-view";

export type StudioTab = "character" | "plan" | "combat" | "skills" | "canon" | "evaluation" | "raw";
export type SaveState = "idle" | "saving" | "saved" | "error";

const tabs: Array<{id: StudioTab; label: string}> = [
  {id: "character", label: "角色方案"},
  {id: "plan", label: "设计规划"},
  {id: "combat", label: "战斗设计"},
  {id: "skills", label: "技能设计"},
  {id: "canon", label: "世界观依据"},
  {id: "evaluation", label: "设计检查"},
  {id: "raw", label: "技术详情"},
];

interface CharacterWorkspaceProps {
  result: CharacterGenerationResponse | null;
  draft: CharacterDraft | null;
  affiliationName: string | null;
  activeTab: StudioTab;
  isEditing: boolean;
  isDirty: boolean;
  validationState: "idle" | "validating" | "passed" | "failed" | "error" | "stale";
  validationErrorMessage: string | null;
  validationResult: CharacterValidationResponse | null;
  validationStale: boolean;
  fieldErrors: Map<EditableDraftField, ValidatorResult[]>;
  sectionErrors: Set<string>;
  regenerateConfirm: boolean;
  exitConfirm: boolean;
  onTabChange: (tab: StudioTab) => void;
  onEdit: () => void;
  onDraftChange: (edit: DraftEdit) => void;
  onDiscard: () => void;
  onValidate: () => void;
  onExitEdit: () => void;
  onConfirmExit: () => void;
  onCancelExit: () => void;
  onRegenerate: () => void;
  onConfirmRegenerate: () => void;
  onCancelRegenerate: () => void;
  characterId?: string | null;
  saveState: SaveState;
  saveError: string | null;
  onSave: () => void;
}

export function CharacterWorkspace({
  result,
  draft,
  affiliationName,
  activeTab,
  isEditing,
  isDirty,
  validationState,
  validationErrorMessage,
  validationResult,
  validationStale,
  fieldErrors,
  sectionErrors,
  regenerateConfirm,
  exitConfirm,
  onTabChange,
  onEdit,
  onDraftChange,
  onDiscard,
  onValidate,
  onExitEdit,
  onConfirmExit,
  onCancelExit,
  onRegenerate,
  onConfirmRegenerate,
  onCancelRegenerate,
  characterId,
  saveState,
  saveError,
  onSave,
}: CharacterWorkspaceProps) {
  const activeLabel = tabs.find((tab) => tab.id === activeTab)?.label ?? "角色方案";
  const openValidationField = (field: EditableDraftField) => {
    onTabChange("character");
    if (!isEditing) onEdit();
    const inputId = field === "legal_age_status" ? "draft-legal-age-status" : `draft-${field}`;
    window.requestAnimationFrame(() => {
      const input = document.getElementById(inputId);
      if (!(input instanceof HTMLInputElement || input instanceof HTMLTextAreaElement || input instanceof HTMLSelectElement)) return;
      input.scrollIntoView({behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center"});
      input.focus();
    });
  };
  const affiliationId = draft?.faction_id ?? null;
  const planner = draft
    ? result
      ? projectCharacterPlanner(result, affiliationName)
      : projectSavedCharacterDraft(draft, affiliationName)
    : null;
  return (
    <section className="column column-center" aria-labelledby="workspace-title">
      {!draft ? (
        <div className="empty-state">
          <div>
            <strong>尚未生成角色方案</strong>
            <span>填写左侧角色设计需求后，点击“生成角色”查看角色方案与设计检查结果。</span>
          </div>
        </div>
      ) : (
        <>
          <div className="workspace-header">
            <div>
              <p className="workspace-kicker">{isEditing ? "编辑角色方案" : "角色方案"}</p>
              <h2 id="workspace-title" className="workspace-title">{draft.name}</h2>
              <span className="workspace-meta">角色方案已生成</span>
            </div>
            <div className="workspace-actions">
              {isEditing && isDirty && <span className="dirty-indicator" role="status">有未保存修改</span>}
              {!isEditing && <button className="button-secondary" onClick={onEdit}>编辑</button>}
              <button className="button-primary" disabled={saveState === "saving"} onClick={onSave}>
                {saveState === "saving" ? "正在保存…" : saveState === "saved" ? "已保存" : "保存角色"}
              </button>
              <button className="button-secondary" onClick={onRegenerate}>重新生成</button>
            </div>
          </div>
          {saveState === "saved" && (
            <p className="context-notice" role="status">
              角色方案已保存为本机草稿，尚未在世界观中定稿或发布。<Link href="/saved-characters">前往我的作品</Link>
            </p>
          )}
          {saveError && <p className="notice" role="alert"><strong>保存失败</strong><span>{saveError}</span></p>}
          {regenerateConfirm && <div className="confirm-strip" role="alertdialog" aria-label="确认重新生成"><span>重新生成会放弃当前未保存的编辑。</span><button className="button-primary" onClick={onConfirmRegenerate}>重新生成</button><button className="button-ghost" onClick={onCancelRegenerate}>继续编辑</button></div>}
          {isEditing && isDirty && <p className="context-notice" role="note">当前方案已编辑；设计规划、世界观依据和技术详情仍描述最初生成的角色方案。</p>}
          {isEditing && validationStale && <p className="stale-notice" role="status">当前方案已编辑；上一次检查结果已过期。</p>}
          {isEditing && validationState === "error" && <p className="notice" role="alert">{validationErrorMessage ?? "设计检查请求失败；方案内容未改变，请检查服务后重试。"}</p>}
          <div className="tabs" role="tablist" aria-label="角色工作区标签">
            {tabs.map((tab) => (
              <button
                key={tab.id}
                className="tab"
                role="tab"
                aria-selected={activeTab === tab.id}
                aria-controls={`panel-${tab.id}`}
                id={`tab-${tab.id}`}
                onClick={() => onTabChange(tab.id)}
              >
                {tab.label}
              </button>
            ))}
          </div>
          <div className="tab-panel" role="tabpanel" id={`panel-${activeTab}`} aria-labelledby={`tab-${activeTab}`}>
            {activeTab === "character" && (isEditing ? <CharacterEditForm draft={draft} fieldErrors={fieldErrors} sectionErrors={sectionErrors} onChange={onDraftChange} /> : planner && <CharacterView projection={planner} />)}
            {activeTab === "plan" && <PlanView plan={result?.plan ?? null} />}
            {activeTab === "combat" && (planner ? <CombatView projection={planner} /> : <p className="column-subtitle">暂未提供战斗设计。</p>)}
            {activeTab === "skills" && (
              <section className="combat-designer-launch">
              <p className="section-label">本角色工作台模块</p>
              <h3>战斗技能设计</h3>
              <p>沿用当前角色上下文，在技能设计模块中查看 V6 候选、审核机制与数值，并把确认内容保存到独立 Draft。保存不会定稿或发布 Canon。</p>
              {characterId && <p className="combat-designer-launch-context">当前角色 ID：{characterId}</p>}
              {characterId
                ? <a
                  className="button-primary"
                  href={`/skills?character_id=${encodeURIComponent(characterId)}&view=overview&from=studio`}
                  onClick={(event) => {
                    if (isEditing && isDirty && !window.confirm("角色方案有未保存修改。离开后这些修改不会自动保存；仍要进入战斗技能设计吗？")) {
                      event.preventDefault();
                    }
                  }}
                >打开本角色战斗技能设计</a>
                : <p className="combat-designer-launch-unavailable" role="status">
                  此本机角色草稿尚未绑定 Studio Character ID，暂时不能安全切入战斗技能设计。正式角色档案入口会保留其 Character ID。
                </p>}
              </section>
            )}
            {activeTab === "canon" && (result ? <CanonBasisView basis={result.canon_basis} affiliationId={affiliationId} affiliationName={affiliationName} /> : <p className="column-subtitle">该保存版本未保存世界观依据。</p>)}
            {activeTab === "evaluation" && (result ? <DesignChecksView result={result} affiliationName={affiliationName} onOpenField={openValidationField} /> : <p className="column-subtitle">该保存版本未保存设计检查结果。</p>)}
            {activeTab === "raw" && (result ? <TechnicalDetailsView result={result} validation={validationResult} /> : <p className="column-subtitle">该保存版本未保存技术详情。</p>)}
            <span className="sr-only">Active tab: {activeLabel}</span>
          </div>
          {isEditing && activeTab === "character" && (
            <div className="edit-toolbar">
              <button className="button-secondary" disabled={!isDirty} onClick={onDiscard}>放弃修改</button>
              <button className="button-primary" disabled={!isDirty || validationState === "validating"} onClick={onValidate}>{validationState === "validating" ? "正在检查…" : "检查修改"}</button>
              {!isDirty && <p role="status">当前没有未保存修改；编辑字段后即可检查。</p>}
              {validationState === "validating" && <p role="status">正在检查当前修改；请等待结果后再提交下一项操作。</p>}
              <button className="button-ghost" onClick={onExitEdit}>退出编辑</button>
            </div>
          )}
          {exitConfirm && <div className="confirm-strip" role="alertdialog" aria-label="确认退出编辑"><span>放弃当前未保存的修改并退出编辑？</span><button className="button-primary" onClick={onConfirmExit}>放弃并退出</button><button className="button-ghost" onClick={onCancelExit}>继续编辑</button></div>}
        </>
      )}
    </section>
  );
}
