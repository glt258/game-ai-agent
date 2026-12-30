"use client";

import {useCallback, useEffect, useState} from "react";
import {ApiClientError} from "../../lib/api/client";
import {useUnsavedNavigation} from "../../lib/use-unsaved-navigation";
import {Manuscript, SceneEditor, SceneOutline} from "./Manuscript";
import {ReferencePanel} from "./ReferencePanel";
import {formatTime, HistoryPanel, ImportDialog, LibraryDialog} from "./StoryDialogs";
import {storyApi, storyError} from "./story-api";
import {StoryWorkshop} from "./StoryWorkshop";
import {exportStoryMarkdown, newStory, storyLength, type StoryDraft, type StoryRecord} from "./story-model";
import styles from "./StoryDesigner.module.css";

const discardMessage = "当前改动尚未保存，确定放弃这些改动吗？";

function setDraftAddress(id?: string) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set("draft", id);
  else url.searchParams.delete("draft");
  window.history.replaceState(null, "", url);
}

function download(draft: StoryDraft) {
  const url = URL.createObjectURL(new Blob([exportStoryMarkdown(draft)], {type: "text/markdown;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = (draft.title.trim() || "剧情草稿").replace(/[\\/:*?"<>|]/g, "_") + ".md";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function StoryDesigner() {
  const [draft, setDraft] = useState(newStory);
  const [current, setCurrent] = useState<StoryRecord | null>(null);
  const [clean, setClean] = useState<StoryDraft | null>(draft);
  const [index, setIndex] = useState(0);
  const [view, setView] = useState<"edit" | "preview" | "workshop">("edit");
  const [inspector, setInspector] = useState<"references" | "history">("references");
  const [dialog, setDialog] = useState<"library" | "import" | null>(null);
  const [busy, setBusy] = useState<"open" | "save" | null>("open");
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState("");
  const [conflict, setConflict] = useState(false);
  const [recoveryPending, setRecoveryPending] = useState(false);
  const dirty = clean !== draft && JSON.stringify(draft) !== JSON.stringify(clean);
  useUnsavedNavigation(dirty, discardMessage);

  const openRecord = useCallback((record: StoryRecord) => {
    setCurrent(record);
    setDraft(record.draft);
    setClean(record.draft);
    setIndex(0);
    setView("edit");
    setFailure("");
    setConflict(false);
    setRecoveryPending(false);
    setMessage("");
    setDialog(null);
    setDraftAddress(record.id);
  }, []);

  useEffect(() => {
    let active = true;
    async function reopen() {
      const id = new URLSearchParams(window.location.search).get("draft");
      try {
        if (!id) return;
        const record = await storyApi.get(id);
        if (active) openRecord(record);
      } catch (error) {
        if (active) setFailure(storyError(error));
      } finally {
        if (active) setBusy(null);
      }
    }
    void reopen();
    return () => { active = false; };
  }, [openRecord]);

  function edit(next: StoryDraft) {
    setDraft(next);
    setMessage("");
  }
  function selectScene(next: number) {
    setIndex(next);
    setView("edit");
  }
  function mayReplace() {
    return !dirty || window.confirm(discardMessage);
  }
  function start(imported?: StoryDraft) {
    if (!mayReplace()) return;
    const next = imported ?? newStory();
    setCurrent(null);
    setClean(imported ? null : next);
    edit(next);
    selectScene(0);
    setDialog(null);
    setFailure("");
    setConflict(false);
    setRecoveryPending(false);
    setDraftAddress();
    if (imported) setMessage("已导入 " + next.scenes.length + " 场，尚未保存");
  }
  function revise(imported: StoryDraft) {
    if (!current || !mayReplace()) return;
    edit({...imported, reference_ids: draft.reference_ids});
    setIndex(0);
    setView("preview");
    setDialog(null);
    setFailure("");
    setMessage("已载入修订稿，保留当前绑定的设定。保存后将新增一个版本。");
  }
  function restore(record: StoryRecord) {
    if (!mayReplace()) return;
    // Keep the latest base revision for optimistic concurrency. Only the working text changes.
    edit(record.draft);
    selectScene(0);
    setMessage("已载入 v" + record.revision + " 的内容");
  }

  const save = useCallback(async (asCopy = false) => {
    if (busy || recoveryPending || (!dirty && !asCopy)) return;
    if (!draft.title.trim()) {
      setFailure("请填写剧情标题。");
      return;
    }
    setBusy("save");
    setFailure("");
    setMessage("");
    try {
      const record = await storyApi.save(draft, asCopy ? null : current);
      setCurrent(record);
      setClean(record.draft);
      setDraft(record.draft);
      setConflict(false);
      setDraftAddress(record.id);
    } catch (error) {
      // The transaction succeeded. A retry could create a second draft or another revision.
      if (error instanceof ApiClientError && error.payload.error.code === "PERSISTENCE_COMMITTED_RECOVERY_PENDING") {
        setRecoveryPending(true);
        return;
      }
      setConflict(error instanceof ApiClientError && error.statusCode === 409);
      setFailure(storyError(error));
    } finally {
      setBusy(null);
    }
  }, [busy, current, dirty, draft, recoveryPending]);

  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (!e.repeat && !document.querySelector("dialog[open]")) void save();
      }
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [save]);

  async function copyText() {
    try {
      await navigator.clipboard.writeText(exportStoryMarkdown(draft));
      setMessage("已复制全文，不包含设定资料");
    } catch {
      setFailure("无法写入剪贴板，请检查浏览器权限或导出 Markdown。");
    }
  }

  function applyWorkshopDraft(generated: StoryDraft, asNew: boolean) {
    if (!mayReplace()) return;
    if (asNew) {
      setCurrent(null);
      setClean(null);
      setDraftAddress();
    }
    edit(generated);
    setIndex(0);
    setView("edit");
    setFailure("");
    setConflict(false);
    setRecoveryPending(false);
    setMessage(`已从 AI 工坊载入 ${generated.scenes.length} 场剧本，尚未保存。`);
  }

  const props = {draft, index, onSelect: selectScene, onDraft: edit};
  let state = current ? "已保存 · v" + current.revision : "新草稿";
  if (dirty) state = "未保存";
  if (recoveryPending) state = "已写入 · 待核验";
  if (busy === "open") state = "读取中…";
  if (busy === "save") state = "保存中…";

  return <main className={styles.workspace} aria-label="剧情设计台">
    <header className={styles.header}>
      <div className={styles.brand}>
        <svg viewBox="0 0 24 24" width="23" height="23" fill="none" stroke="currentColor" strokeWidth="1.8"
          strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">
          <path d="M4 5a2 2 0 0 1 2-2h9l5 5v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM14 3v6h6M8 12h8M8 16h5"/>
        </svg>
        <h1>剧情设计</h1>
        <span className={dirty ? styles.dirty : styles.status} title={current ? formatTime(current.updated_at) : undefined}
          role="status">{state}</span>
      </div>
      <div className={styles.actions}>
        <button disabled={!!busy} onClick={() => setDialog("library")}>草稿库</button>
        <button disabled={!!busy} onClick={() => start()}>新建</button>
        <button disabled={!!busy} onClick={() => setDialog("import")}>导入</button>
        <button disabled={!!busy} onClick={() => download(draft)} title="下载 Markdown，不含设定资料">导出</button>
        <button disabled={!!busy || !dirty || recoveryPending} onClick={() => void save()} className={styles.primary}
          title="保存草稿 (Ctrl / ⌘ + S)">保存草稿</button>
      </div>
    </header>
    {recoveryPending && <div role="alert" className={styles.alert}>
      草稿已经写入，本地恢复记录更新失败。请勿重复保存。可先导出备份，待恢复后从草稿库重新打开。
    </div>}
    {failure && <div role="alert" className={styles.alert}>
      <span>{failure}</span>
      {conflict && <button disabled={!!busy} onClick={() => void save(true)}>另存为新稿</button>}
      <button onClick={() => setFailure("")}>关闭提示</button>
    </div>}
    {message && <p role="status" className={styles.notice}>{message}</p>}
    <fieldset disabled={!!busy || recoveryPending} className={styles.workarea}>
      <div className={styles.documentBar}>
        <input className={styles.title} aria-label="剧情标题" value={draft.title} maxLength={160}
          placeholder="剧情标题" onFocus={(e) => { if (e.target.value === "未命名剧情") e.target.select(); }}
          onChange={(e) => edit({...draft, title: e.target.value})} />
        <small>共 {draft.scenes.length} 场 · {storyLength(draft).toLocaleString()} 字</small>
        <div className={styles.modes}>
          <button aria-pressed={view === "edit"} onClick={() => setView("edit")}>分场编辑</button>
          <button aria-pressed={view === "preview"} onClick={() => setView("preview")}>全篇预览</button>
          <button aria-pressed={view === "workshop"} onClick={() => setView("workshop")}>AI 工坊</button>
        </div>
        <button className={styles.copy} onClick={() => void copyText()}>复制全文</button>
      </div>
      <StoryWorkshop
        visible={view === "workshop"}
        hasExistingDraft={current !== null}
        onApplyDraft={applyWorkshopDraft}
      />
      {view !== "workshop" && <div className={styles.columns}>
        <SceneOutline {...props} />
        {view === "preview" ? <Manuscript draft={draft} /> : <SceneEditor {...props} key={draft.scenes[index].id} />}
        <aside className={styles.inspector} aria-label="创作参考">
          <div className={styles.tabs}>
            <button aria-pressed={inspector === "references"} onClick={() => setInspector("references")}>
              设定资料{draft.reference_ids.length > 0 && " · " + draft.reference_ids.length}
            </button>
            <button aria-pressed={inspector === "history"} onClick={() => setInspector("history")}>版本记录</button>
          </div>
          <div className={styles.sideBody}>
            {inspector === "references"
              ? <ReferencePanel ids={draft.reference_ids} disabled={!!busy}
                  onChange={(reference_ids) => edit({...draft, reference_ids})} />
              : current
                ? <HistoryPanel key={current.id + current.revision} current={current} disabled={!!busy} onRestore={restore} />
                : <p className={styles.history}>保存草稿后，每次保存的版本都会出现在这里。</p>}
          </div>
        </aside>
      </div>}
    </fieldset>
    {dialog === "library" && <LibraryDialog close={() => setDialog(null)}
      onOpen={(record) => { if (mayReplace()) openRecord(record); }} />}
    {dialog === "import" && <ImportDialog close={() => setDialog(null)} onImport={start}
      onRevise={current && !recoveryPending ? revise : undefined} />}
  </main>;
}
