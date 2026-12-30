import {useEffect, useRef, useState, type ReactNode} from "react";
import {storyApi, storyError} from "./story-api";
import {importStoryMarkdown, type StoryDraft, type StoryRecord, type StorySummary} from "./story-model";
import {Manuscript} from "./Manuscript";
import styles from "./StoryDesigner.module.css";

function Dialog({title, children, close}: {title: string; children: ReactNode; close: () => void}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} aria-label={title} className={styles.modal} onCancel={close}>
    <div className={styles.dialogTitle}>
      <h2>{title}</h2>
      <button aria-label="关闭" onClick={close}>×</button>
    </div>
    {children}
  </dialog>;
}

export function ImportDialog({close, onImport, onRevise}: {
  close: () => void;
  onImport: (draft: StoryDraft) => void;
  onRevise?: (draft: StoryDraft) => void;
}) {
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [reading, setReading] = useState(false);
  async function readFile(file: File) {
    setError("");
    setReading(true);
    try {
      if (file.size > 4_000_000) throw new Error("文件过大，请拆分后导入。");
      setText(new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer()));
    } catch (e) {
      setError(e instanceof TypeError ? "无法解码文件，请选用 UTF-8 文本。" : storyError(e));
    } finally {
      setReading(false);
    }
  }
  function commit(apply: (draft: StoryDraft) => void) {
    try {
      apply(importStoryMarkdown(text));
    } catch (e) {
      setError(storyError(e));
    }
  }
  const blocked = reading || !text.trim() || !!error;
  return <Dialog title="导入剧本" close={close}>
    <p>粘贴文字或打开 UTF-8 文件。用 # 标题、## 场景名分场，纯文本导入为一场。</p>
    <input type="file" accept=".md,.txt,text/plain,text/markdown" aria-label="选择剧本文件" disabled={reading}
      onChange={(event) => {
        const file = event.target.files?.[0];
        if (file) void readFile(file);
        event.target.value = "";
      }} />
    <textarea disabled={reading} rows={10} aria-label="待导入的剧本" placeholder="粘贴 Markdown 或纯文本"
      value={text} onChange={(event) => { setText(event.target.value); setError(""); }} />
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {onRevise && <p>修订会替换当前的标题、梗概和全部场景，保留设定绑定。预览后点「保存草稿」才会新增版本。</p>}
    <div className={styles.dialogActions}>
      {onRevise
        ? <button onClick={() => commit(onRevise)} disabled={blocked}>导入为当前稿修订</button>
        : <small>创建独立草稿，不会覆盖已保存版本。</small>}
      <button className={styles.primary} onClick={() => commit(onImport)} disabled={blocked}>导入为新稿</button>
    </div>
  </Dialog>;
}

export function formatTime(iso: string) {
  return new Date(iso).toLocaleString("zh-CN", {year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hour12: false});
}

/** Load only summaries for lists, and a single full revision when opened. */
function useDraftList(id?: string) {
  const [items, setItems] = useState<StorySummary[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    const pending = id ? storyApi.history(id) : storyApi.list();
    void pending.then((items) => {
      if (active) setItems(items);
    }).catch((e) => {
      if (active) setError(storyError(e));
    });
    return () => { active = false; };
  }, [id, attempt]);
  const retry = () => { setError(""); setAttempt(attempt + 1); };
  return {items, error, retry};
}

export function LibraryDialog({close, onOpen}: {close: () => void; onOpen: (record: StoryRecord) => void}) {
  const {items, error, retry} = useDraftList();
  const [query, setQuery] = useState("");
  const [opening, setOpening] = useState(false);
  const [problem, setProblem] = useState("");
  const active = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  async function open(id: string) {
    setOpening(true);
    setProblem("");
    try {
      const record = await storyApi.get(id);
      if (active.current) onOpen(record);
    } catch (e) {
      if (active.current) setProblem(storyError(e));
    } finally {
      if (active.current) setOpening(false);
    }
  }
  const matches = items?.filter((s) => s.title.toLowerCase().includes(query.trim().toLowerCase()));
  return <Dialog title="剧情草稿库" close={close}>
    <input aria-label="查找草稿" type="search" placeholder="按标题查找" value={query}
      onChange={(e) => setQuery(e.target.value)} />
    {error && <p role="alert" className={styles.error}>{error} <button onClick={retry}>重试</button></p>}
    {problem && <p role="alert" className={styles.error}>{problem}</p>}
    {!error && !items && <p role="status">正在读取本地草稿…</p>}
    {matches?.length === 0 && <p>{items?.length ? "没有匹配的草稿。" : "还没有草稿。保存后可在这里继续编辑。"}</p>}
    <ul className={styles.savedList}>
      {matches?.map((item) => <li key={item.id}>
        <button disabled={opening} onClick={() => void open(item.id)}>
          <strong>{item.title}</strong><span>v{item.revision} · {formatTime(item.updated_at)}</span>
        </button>
      </li>)}
    </ul>
  </Dialog>;
}

export function HistoryPanel({current, onRestore, disabled}: {
  current: StoryRecord;
  onRestore: (record: StoryRecord) => void;
  disabled: boolean;
}) {
  const {items, error, retry} = useDraftList(current.id);
  const [record, setRecord] = useState<StoryRecord | null>(null);
  const [reading, setReading] = useState(false);
  const [problem, setProblem] = useState("");
  async function preview(revision: number) {
    setReading(true);
    setProblem("");
    try {
      setRecord(await storyApi.get(current.id, revision));
    } catch (e) {
      setProblem(storyError(e));
    } finally {
      setReading(false);
    }
  }
  return <div className={styles.history}>
    <p>每次保存都保留一版。载入旧版后可先编辑，保存后才会新增版本。</p>
    {error && <p role="alert" className={styles.error}>{error} <button onClick={retry}>重试</button></p>}
    {problem && <p role="alert" className={styles.error}>{problem}</p>}
    {!error && !items && <p role="status">正在读取版本…</p>}
    <ol className={styles.savedList}>
      {items?.map((item) => <li key={item.revision}>
        <button disabled={reading || disabled} onClick={() => void preview(item.revision)}>
          <strong>v{item.revision}　{item.title}</strong>
          <span>{formatTime(item.updated_at)} · 查看</span>
        </button>
      </li>)}
    </ol>
    {record && <Dialog title={"查看版本 v" + record.revision} close={() => setRecord(null)}>
      <Manuscript draft={record.draft} />
      <div className={styles.dialogActions}>
        <small>关联资料 {record.draft.reference_ids.length} 项</small>
        <button className={styles.primary} onClick={() => { onRestore(record); setRecord(null); }}>载入此版本</button>
      </div>
    </Dialog>}
  </div>;
}
