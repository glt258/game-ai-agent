import {useEffect, useRef} from "react";
import {newScene, moveScene, type StoryDraft, type StoryScene} from "./story-model";
import styles from "./StoryDesigner.module.css";

export const ordinal = (index: number) => String(index + 1).padStart(2, "0");
const sceneName = (scene: StoryScene, index: number) => scene.title.trim() || "第 " + (index + 1) + " 场";

type EditorProps = {
  draft: StoryDraft;
  index: number;
  onDraft: (draft: StoryDraft) => void;
  onSelect: (index: number) => void;
};

export function SceneOutline({draft, index, onDraft, onSelect}: EditorProps) {
  const active = useRef<HTMLLIElement>(null);
  const selectedId = draft.scenes[index].id;
  useEffect(() => {
    // Scroll only the outline. On a phone the page may be focused on the script below it.
    const row = active.current;
    const list = row?.parentElement;
    if (!row || !list) return;
    const item = row.getBoundingClientRect();
    const box = list.getBoundingClientRect();
    list.scrollBy({
      top: Math.max(0, item.bottom - box.bottom) + Math.min(0, item.top - box.top),
      left: Math.max(0, item.right - box.right) + Math.min(0, item.left - box.left),
    });
  }, [index, selectedId]);
  function addScene() {
    onDraft({...draft, scenes: [...draft.scenes, newScene()]});
    onSelect(draft.scenes.length);
  }
  return <section className={styles.outline} aria-label="大纲">
    <label className={styles.brief}>
      <span>剧情梗概</span>
      <textarea value={draft.brief} rows={4} maxLength={20000} placeholder="这段剧情讲什么？"
        onChange={(e) => onDraft({...draft, brief: e.target.value})} />
    </label>
    <div className={styles.outlineHead}>
      <h2>场景目录 <small>{draft.scenes.length}</small></h2>
      <button className={styles.add} onClick={addScene} disabled={draft.scenes.length >= 100}>＋ 添加场景</button>
    </div>
    <ol className={styles.sceneList}>
      {draft.scenes.map((scene, i) => <li key={scene.id} ref={i === index ? active : undefined}>
        <button aria-current={i === index ? "step" : undefined} onClick={() => onSelect(i)}>
          <span className={styles.number}>{ordinal(i)}</span>
          <span>
            <strong>{sceneName(scene, i)}</strong>
            <small>{scene.objective.trim() || scene.script.trim().slice(0, 50) || "尚未填写正文"}</small>
          </span>
        </button>
      </li>)}
    </ol>
  </section>;
}

const inserts = [
  {label: "对白", text: "**角色**　", selection: "角色"},
  {label: "演出", text: "【演出】", selection: "演出"},
  {label: "操作", text: "【玩家操作】", selection: "玩家操作"},
];

export function SceneEditor({draft, index, onDraft, onSelect}: EditorProps) {
  const editor = useRef<HTMLTextAreaElement>(null);
  const scene = draft.scenes[index];
  function edit(fields: Partial<StoryScene>) {
    const scenes = [...draft.scenes];
    scenes[index] = {...scene, ...fields};
    onDraft({...draft, scenes});
  }
  function move(to: number) {
    onDraft(moveScene(draft, index, to));
    onSelect(to);
  }
  function remove() {
    if (draft.scenes.length <= 1) return;
    if (!window.confirm("从工作稿移除「" + sceneName(scene, index) + "」？已保存的历史版本会保留。")) return;
    onDraft({...draft, scenes: draft.scenes.filter((s) => s.id !== scene.id)});
    onSelect(Math.min(index, draft.scenes.length - 2));
  }
  function insert({text, selection}: typeof inserts[number]) {
    const area = editor.current;
    if (!area) return;
    const before = scene.script.slice(0, area.selectionStart);
    const after = scene.script.slice(area.selectionEnd);
    const prefix = before && !before.endsWith("\n") ? "\n" : "";
    const content = text.replace(selection, area.value.slice(area.selectionStart, area.selectionEnd) || selection);
    const script = before + prefix + content + after;
    if (script.length > area.maxLength) {
      window.alert("本场已达到字数上限，请先拆分场景。");
      return;
    }
    const offset = before.length + prefix.length + (content === text ? text.indexOf(selection) : content.length);
    edit({script});
    requestAnimationFrame(() => {
      area.focus();
      area.setSelectionRange(offset, content === text ? offset + selection.length : offset);
    });
  }
  return <section className={styles.editor} aria-label="编辑场景">
    <div className={styles.sceneMeta}>
      <span>场景 {ordinal(index)} <span>/ {ordinal(draft.scenes.length - 1)}</span></span>
      <div className={styles.row}>
        <button disabled={index === 0} onClick={() => move(index - 1)} aria-label="上移场景">↑ 上移</button>
        <button disabled={index === draft.scenes.length - 1} onClick={() => move(index + 1)} aria-label="下移场景">↓ 下移</button>
        <button className={styles.remove} disabled={draft.scenes.length === 1} onClick={remove}>移除场景</button>
      </div>
    </div>
    <input className={styles.sceneTitle} value={scene.title} maxLength={160} aria-label="场景名称"
      placeholder="输入场景名称" onChange={(e) => edit({title: e.target.value})} />
    <label className={styles.objective}>
      <span>任务目标</span>
      <textarea value={scene.objective} rows={2} maxLength={4000} onChange={(e) => edit({objective: e.target.value})}
        placeholder="玩家在这一场要做什么？（可选）" />
    </label>
    <div className={styles.formatBar}>
      <span>剧本正文</span>
      <div className={styles.row}>
        {inserts.map((item) => <button key={item.label} onClick={() => insert(item)} title={"插入" + item.label + "格式"}>{item.label}</button>)}
      </div>
    </div>
    <textarea ref={editor} className={styles.script} aria-label="剧本正文" value={scene.script} maxLength={50000}
      placeholder="从第一句对白或一个镜头开始…" onChange={(e) => edit({script: e.target.value})} />
    <footer className={styles.foot}>
      <span>本场 {Array.from(scene.script.replace(/\s/g, "")).length.toLocaleString()} 字</span>
      <div className={styles.row}>
        <button disabled={index === 0} onClick={() => onSelect(index - 1)}>上一场</button>
        <button disabled={index === draft.scenes.length - 1} onClick={() => onSelect(index + 1)}>下一场</button>
      </div>
    </footer>
  </section>;
}

// Keep imported text inert. Only the two local stage and speaker conventions are styled.
function ScriptLine({line}: {line: string}) {
  const speaker = /^\*\*([^*]+)\*\*(.*)$/.exec(line);
  if (speaker) return <p><strong>{speaker[1]}</strong>{speaker[2]}</p>;
  if (!line.trim()) return null;
  return <p className={line.startsWith("【") ? styles.direction : undefined}>{line}</p>;
}

export function Manuscript({draft}: {draft: StoryDraft}) {
  return <article className={styles.reader} aria-label="全篇预览">
    <h2>{draft.title}</h2>
    {draft.brief && <p className={styles.synopsis}>{draft.brief}</p>}
    {draft.scenes.map((scene, i) => <section key={scene.id}>
      <h3><span>{ordinal(i)}</span>{sceneName(scene, i)}</h3>
      {scene.objective && <div className={styles.goal}><b>任务目标</b> {scene.objective}</div>}
      {scene.script.trim()
        ? scene.script.split("\n").map((line, index) => <ScriptLine line={line} key={index} />)
        : <p className={styles.direction}>尚未填写正文</p>}
    </section>)}
  </article>;
}
