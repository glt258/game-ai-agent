"use client";

import {useEffect, useLayoutEffect, useMemo, useRef, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {PDFExportRequest, PDFExportSourcesResponse} from "../../lib/api/types";
import styles from "./PDFExportDialog.module.css";

type ExportOrigin = "character" | "combat";
type CharacterSource = "CANON" | "DRAFT";
type CombatSource = "CANON" | "DRAFT" | "AUTHORING_DRAFT";

interface PDFExportDialogProps {
  open: boolean;
  characterId: string | null;
  origin: ExportOrigin;
  preferredCharacterDraftId?: string | null;
  preferredCombatDraftId?: string | null;
  preferredAuthoringRunId?: string | null;
  hasUnsavedEdits?: boolean;
  onClose: () => void;
}

export function PDFExportDialog({
  open,
  characterId,
  origin,
  preferredCharacterDraftId = null,
  preferredCombatDraftId = null,
  preferredAuthoringRunId = null,
  hasUnsavedEdits = false,
  onClose,
}: PDFExportDialogProps) {
  const [sources, setSources] = useState<PDFExportSourcesResponse | null>(null);
  const [exporting, setExporting] = useState(false);
  const [includeCharacter, setIncludeCharacter] = useState(origin === "character");
  const [includeCombat, setIncludeCombat] = useState(origin === "combat");
  const [characterSource, setCharacterSource] = useState<CharacterSource>("CANON");
  const [characterDraftId, setCharacterDraftId] = useState("");
  const [combatSource, setCombatSource] = useState<CombatSource>("CANON");
  const [combatDraftId, setCombatDraftId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const dialogRef = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!open || !dialog) return;
    dialog.showModal();
    return () => dialog.close();
  }, [open, characterId]);

  useEffect(() => {
    if (!open || !characterId) return;
    let active = true;
    apiClient.getPDFExportSources(characterId).then((response) => {
      if (!active) return;
      setSources(response);

      const characterDraft = response.character.drafts.find((item) => item.draft_id === preferredCharacterDraftId && item.available)
        ?? response.character.drafts.find((item) => item.available);
      const combatDraft = response.combat.drafts.find((item) => item.draft_id === preferredCombatDraftId && item.available)
        ?? response.combat.drafts.find((item) => item.available);
      const authoringDraft = response.combat.authoring_drafts.find((item) => item.run_id === preferredAuthoringRunId && item.available)
        ?? response.combat.authoring_drafts.find((item) => item.available);

      if (characterDraft) {
        setCharacterSource("DRAFT");
        setCharacterDraftId(characterDraft.draft_id);
      } else {
        setCharacterSource("CANON");
        setCharacterDraftId("");
      }

      if (origin === "combat" && authoringDraft) {
        setCombatSource("AUTHORING_DRAFT");
        setCombatDraftId(authoringDraft.draft_id);
      } else if (origin === "combat" && combatDraft) {
        setCombatSource("DRAFT");
        setCombatDraftId(combatDraft.draft_id);
      } else if (authoringDraft && preferredAuthoringRunId) {
        setCombatSource("AUTHORING_DRAFT");
        setCombatDraftId(authoringDraft.draft_id);
      } else if (combatDraft) {
        setCombatSource("DRAFT");
        setCombatDraftId(combatDraft.draft_id);
      } else {
        setCombatSource("CANON");
        setCombatDraftId("");
      }
    }).catch((caught: unknown) => {
      if (active) setError(caught instanceof ApiClientError ? caught.message : "无法读取可导出的资料版本。");
    });
    return () => { active = false; };
  }, [open, characterId, origin, preferredCharacterDraftId, preferredCombatDraftId, preferredAuthoringRunId, loadAttempt]);

  const availableCharacterDrafts = useMemo(
    () => sources?.character.drafts.filter((item) => item.available) ?? [],
    [sources],
  );
  const availableCombatDrafts = useMemo(
    () => sources?.combat.drafts.filter((item) => item.available) ?? [],
    [sources],
  );
  const availableAuthoringDrafts = useMemo(
    () => sources?.combat.authoring_drafts.filter((item) => item.available) ?? [],
    [sources],
  );

  const characterSourceAvailable = characterSource === "CANON"
    ? Boolean(sources?.character.formal.available)
    : availableCharacterDrafts.some((item) => item.draft_id === characterDraftId);
  const combatSourceAvailable = combatSource === "CANON"
    ? Boolean(sources?.combat.formal.available)
    : combatSource === "DRAFT"
      ? availableCombatDrafts.some((item) => item.draft_id === combatDraftId)
      : availableAuthoringDrafts.some((item) => item.draft_id === combatDraftId);
  const canExport = Boolean(sources)
    && !exporting
    && (includeCharacter || includeCombat)
    && (!includeCharacter || characterSourceAvailable)
    && (!includeCombat || combatSourceAvailable);

  if (!open || !characterId) return null;

  const loading = sources === null && error === null;

  const handleExport = async () => {
    if (!canExport) return;
    setExporting(true);
    setError(null);
    setStatus("正在生成 PDF...");
    const request: PDFExportRequest = {
      character_id: characterId,
      include_character: includeCharacter,
      include_combat: includeCombat,
      character_source: includeCharacter ? characterSource : null,
      character_draft_id: includeCharacter && characterSource === "DRAFT" ? characterDraftId : null,
      combat_source: includeCombat ? combatSource : null,
      combat_draft_id: includeCombat && combatSource !== "CANON" ? combatDraftId : null,
    };
    try {
      const {blob, filename} = await apiClient.downloadPDFExport(request);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
      setStatus(`已开始下载：${filename}`);
    } catch (caught) {
      setStatus(null);
      setError(caught instanceof ApiClientError ? caught.message : "PDF 生成失败，请稍后重试。");
    } finally {
      setExporting(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      className={`pdf-export-dialog ${styles.modal}`}
      aria-labelledby="pdf-export-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!exporting) onClose();
      }}
    >
      <header className="pdf-export-dialog-header">
        <div>
          <p className="section-label">只读导出</p>
          <h2 id="pdf-export-title">导出 PDF</h2>
          <p>{sources?.display_name ?? "当前角色"} · ID {characterId}</p>
        </div>
        <button className="button-ghost" type="button" onClick={onClose} disabled={exporting}>关闭</button>
      </header>

      <div className="pdf-export-body">
      {hasUnsavedEdits && <p className="pdf-export-notice" role="status">当前页面有未保存编辑。本次只读取已保存草稿或正式版本，未保存改动不会写入 PDF。</p>}
      {error && <p className="pdf-export-error" role="alert">{error}</p>}
      {error && !sources && <button className="button-secondary" type="button" onClick={() => {
        dialogRef.current?.querySelector("button")?.focus();
        setError(null);
        setLoadAttempt((previous) => previous + 1);
      }}>重新读取版本</button>}
      {status && <p className="pdf-export-status" role="status">{status}</p>}
      {loading ? <p className="pdf-export-loading" role="status">正在读取可导出的版本…</p> : sources && <>
        <label className="pdf-export-choice"><input type="checkbox" checked={includeCharacter} onChange={(event) => setIncludeCharacter(event.target.checked)} /><span>人物设定</span></label>
        <fieldset className="pdf-export-source" disabled={!includeCharacter}>
          <legend>人物设定来源</legend>
          <label><input type="radio" name="character-pdf-source" checked={characterSource === "CANON"} disabled={!sources.character.formal.available} onChange={() => setCharacterSource("CANON")} />正式 Canon</label>
          {!sources.character.formal.available && <small className="pdf-export-missing">{sources.character.formal.reason}</small>}
          <label><input type="radio" name="character-pdf-source" checked={characterSource === "DRAFT"} disabled={availableCharacterDrafts.length === 0} onChange={() => setCharacterSource("DRAFT")} />已保存人物草稿</label>
          {availableCharacterDrafts.length > 0
            ? <select aria-label="选择人物设定草稿" value={characterDraftId} onChange={(event) => {setCharacterSource("DRAFT"); setCharacterDraftId(event.target.value);}}>
              {availableCharacterDrafts.map((draft) => <option key={draft.draft_id} value={draft.draft_id}>{draft.name} · 修订 {draft.revision}</option>)}
            </select>
            : <small className="pdf-export-missing">{sources.character.drafts.find((item) => item.reason)?.reason ?? "没有关联的已保存人物草稿。"}</small>}
        </fieldset>

        <label className="pdf-export-choice"><input type="checkbox" checked={includeCombat} onChange={(event) => setIncludeCombat(event.target.checked)} /><span>战斗技能</span></label>
        <fieldset className="pdf-export-source" disabled={!includeCombat}>
          <legend>战斗技能来源</legend>
          <label><input type="radio" name="combat-pdf-source" checked={combatSource === "CANON"} disabled={!sources.combat.formal.available} onChange={() => setCombatSource("CANON")} />正式 Canon</label>
          {!sources.combat.formal.available && <small className="pdf-export-missing">{sources.combat.formal.reason}</small>}
          <label><input type="radio" name="combat-pdf-source" checked={combatSource === "DRAFT"} disabled={availableCombatDrafts.length === 0} onChange={() => {setCombatSource("DRAFT"); if (!availableCombatDrafts.some((draft) => draft.draft_id === combatDraftId)) setCombatDraftId(availableCombatDrafts[0]?.draft_id ?? "");}} />已保存 SkillKit 草稿</label>
          {availableCombatDrafts.length > 0 && <select aria-label="选择战斗技能草稿" value={combatSource === "DRAFT" ? combatDraftId : availableCombatDrafts[0].draft_id} onChange={(event) => {setCombatSource("DRAFT"); setCombatDraftId(event.target.value);}}>
            {availableCombatDrafts.map((draft) => <option key={draft.draft_id} value={draft.draft_id}>{draft.name} · 修订 {draft.revision}{draft.source_changed ? " · 基于旧人物版本" : ""}</option>)}
          </select>}
          {availableCombatDrafts.length === 0 && <small className="pdf-export-missing">{sources.combat.drafts.find((item) => item.reason)?.reason ?? "没有已保存的 SkillKit 草稿。"}</small>}
          <label><input type="radio" name="combat-pdf-source" checked={combatSource === "AUTHORING_DRAFT"} disabled={availableAuthoringDrafts.length === 0} onChange={() => {setCombatSource("AUTHORING_DRAFT"); if (!availableAuthoringDrafts.some((draft) => draft.draft_id === combatDraftId)) setCombatDraftId(availableAuthoringDrafts[0]?.draft_id ?? "");}} />已保存战斗创作草稿</label>
          {availableAuthoringDrafts.length > 0 && <select aria-label="选择战斗创作草稿" value={combatSource === "AUTHORING_DRAFT" ? combatDraftId : availableAuthoringDrafts[0].draft_id} onChange={(event) => {setCombatSource("AUTHORING_DRAFT"); setCombatDraftId(event.target.value);}}>
            {availableAuthoringDrafts.map((draft) => <option key={draft.draft_id} value={draft.draft_id}>{draft.name} · 修订 {draft.revision} · {draft.draft_status === "COMPLETE_DRAFT" ? "已完成" : "部分完成"}</option>)}
          </select>}
          {availableAuthoringDrafts.length === 0 && <small className="pdf-export-missing">{sources.combat.authoring_drafts.find((item) => item.reason)?.reason ?? "没有已保存的战斗创作草稿。"}</small>}
          {combatSource === "DRAFT" && availableCombatDrafts.find((draft) => draft.draft_id === combatDraftId)?.source_changed && <small className="pdf-export-notice">此草稿基于较早的人物版本；导出时只使用保存快照，不与当前 Canon 合并。</small>}
          {combatSource === "AUTHORING_DRAFT" && availableAuthoringDrafts.find((draft) => draft.draft_id === combatDraftId)?.canon_finalized && <small className="pdf-export-notice">此创作草稿已关联正式 Canon；本次仍按所选草稿修订导出。</small>}
          {combatSource === "AUTHORING_DRAFT" && availableAuthoringDrafts.find((draft) => draft.draft_id === combatDraftId)?.source_changed && <small className="pdf-export-notice">此创作草稿基于较早的人物版本；导出时只使用保存快照，不与当前 Canon 合并。</small>}
        </fieldset>
      </>}
      </div>

      <footer className="pdf-export-dialog-footer">
        <button className="button-secondary" type="button" onClick={onClose} disabled={exporting}>取消</button>
        <button className="button-primary" type="button" onClick={() => void handleExport()} disabled={!canExport}>
          {exporting ? "正在生成…" : "生成并下载 PDF"}
        </button>
      </footer>
    </dialog>
  );
}
