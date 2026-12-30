export type StoryScene = {
  id: string;
  title: string;
  objective: string;
  script: string;
};

export type StoryDraft = {
  title: string;
  brief: string;
  reference_ids: string[];
  scenes: StoryScene[];
};

export type StorySummary = {
  id: string;
  title: string;
  revision: number;
  updated_at: string;
};

export type StoryRecord = StorySummary & { draft: StoryDraft };

const defaultTitle = "未命名剧情";
const draftNotice = "> 剧情草稿 · 非 Canon";

export function newScene(): StoryScene {
  return { id: crypto.randomUUID(), title: "", objective: "", script: "" };
}

export function newStory(): StoryDraft {
  return { title: defaultTitle, brief: "", reference_ids: [], scenes: [newScene()] };
}

export function moveScene(draft: StoryDraft, from: number, to: number): StoryDraft {
  const inRange = (index: number) => Number.isInteger(index) && index >= 0 && index < draft.scenes.length;
  if (from === to || !inRange(from) || !inRange(to)) return draft;

  const scenes = [...draft.scenes];
  const [scene] = scenes.splice(from, 1);
  scenes.splice(to, 0, scene);
  return { ...draft, scenes };
}

export function storyLength(draft: StoryDraft): number {
  // Count Unicode code points, including a single character for a supplementary ideograph.
  let count = 0;
  for (const scene of draft.scenes) {
    count += Array.from(scene.script.replace(/\s+/g, "")).length;
  }
  return count;
}

function quote(label: string, value: string): string {
  return `> ${label}：${value.replace(/\n/g, "\n> ")}`;
}

function unquote(block: string): string {
  return block.replace(/^> ?/gm, "");
}

export function exportStoryMarkdown(draft: StoryDraft): string {
  const blocks = [`# ${draft.title}`, draftNotice, quote("梗概", draft.brief)];
  draft.scenes.forEach((scene, index) => {
    const title = scene.title ? `　${scene.title}` : "";
    // A heading typed into dialogue must not become a new scene on reimport.
    const script = scene.script.replace(/^(\\*##(?:[ \t　]|$))/gm, "\\$1");
    blocks.push(`## 第 ${index + 1} 场${title}`, quote("任务目标", scene.objective), script);
  });
  return blocks.join("\n\n") + "\n";
}

function parseScene(section: string, fromStudio: boolean): StoryScene {
  const [heading] = section.split("\n", 1);
  const title = fromStudio ? heading.replace(/^第 \d+ 场(?:　|$)/, "") : heading.trim();
  const body = section.slice(heading.length).replace(/^\n\n?/, "");
  // Only the leading objective block belongs to the form. Later quotes are dialogue.
  const objectiveBlock = body.match(/^(?:> ?)?任务目标[：:][^\n]*(?:\n> [^\n]*)*/)?.[0] ?? "";
  const objective = unquote(objectiveBlock).replace(/^任务目标[：:]/, "");
  const script = objectiveBlock ? body.slice(objectiveBlock.length).replace(/^\n\n?/, "") : body;
  return {
    ...newScene(),
    title,
    objective,
    script: fromStudio ? script.replace(/^\\(\\*##(?:[ \t　]|$))/gm, "$1") : script,
  };
}

function validateImport(draft: StoryDraft) {
  let total = 0;
  function check(label: string, value: string, limit: number) {
    const length = Array.from(value).length;
    if (length > limit) throw new Error(`${label}不能超过 ${limit} 字，请缩短后重新导入。`);
    total += length;
  }

  if (!draft.title.trim()) throw new Error("剧情标题不能为空。");
  check("剧情标题", draft.title, 160);
  check("剧情梗概", draft.brief, 20000);
  draft.scenes.forEach((scene, index) => {
    const label = `第 ${index + 1} 场`;
    check(`${label}的场名`, scene.title, 160);
    check(`${label}的任务目标`, scene.objective, 4000);
    check(`${label}的正文`, scene.script, 50000);
  });
  if (total > 500000) throw new Error("剧情总字数不能超过 500000 字，请拆分后重新导入。");
}

/** Import authored text only. A new draft has no saved scene identities or linked references. */
export function importStoryMarkdown(text: string): StoryDraft {
  const markdown = text.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  if (!markdown.trim()) throw new Error("剧本内容为空，请先填写正文。");

  const header = markdown.match(/^(?:[ \t]*\n)*#[ \t　](.*)(?:\n|$)/);
  const content = header ? markdown.slice(header[0].length).replace(/^\n/, "") : markdown;
  const [intro, ...sections] = content.split(/^##(?:[ \t　]|$)/m);
  if (sections.length > 100) throw new Error("剧情最多支持 100 场，请拆分后重新导入。");

  const title = header ? header[1].trim() : defaultTitle;
  const draft: StoryDraft = { title, brief: "", reference_ids: [], scenes: [] };
  if (!sections.length) {
    draft.scenes.push({ ...newScene(), script: content });
  } else {
    // Preserve pre-scene production notes from existing scripts as the editable brief.
    const fromStudio = intro.startsWith(draftNotice + "\n");
    const notes = fromStudio ? intro.slice(draftNotice.length) : intro;
    const briefBlock = notes.replace(/^\n+/, "").replace(/\n\n?$/, "");
    draft.brief = unquote(briefBlock).replace(/^梗概[：:]/, "");
    draft.scenes = sections.map((section, index) => {
      // Remove the Markdown separator only, leaving authored blank lines in the script.
      const last = index === sections.length - 1;
      const scene = section.replace(last ? /\n$/ : /\n\n?$/, "");
      return parseScene(scene, fromStudio);
    });
  }
  validateImport(draft);
  return draft;
}
