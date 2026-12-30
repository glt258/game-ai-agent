import assert from "node:assert/strict";
import test from "node:test";

import {
  exportStoryMarkdown,
  importStoryMarkdown,
  moveScene,
  newScene,
  newStory,
  storyLength,
} from "../features/story-designer/story-model";

test("each new draft has one independently identified blank scene", () => {
  const story = newStory();
  const first = story.scenes[0];
  assert.deepEqual(story, {
    title: "未命名剧情",
    brief: "",
    reference_ids: [],
    scenes: [{ id: first.id, title: "", objective: "", script: "" }],
  });
  assert.ok(first.id);
  assert.notEqual(first.id, newStory().scenes[0].id);
});

test("reordering preserves identities and leaves the original draft untouched", () => {
  const [first, second, third] = [newScene(), newScene(), newScene()];
  const story = { ...newStory(), scenes: [first, second, third] };
  const moved = moveScene(story, 0, 2);
  assert.deepEqual(moved.scenes, [second, third, first]);
  assert.deepEqual(story.scenes, [first, second, third]);
  assert.deepEqual(moveScene(moved, 2, 0), story);
  assert.equal(moveScene(story, -1, 0), story);
  assert.equal(moveScene(story, 0, 3), story);
  assert.equal(moveScene(story, 1, 1), story);
});

test("length counts non-whitespace script code points across scenes only", () => {
  const story = newStory();
  story.brief = "这里不计入字数";
  story.scenes[0].objective = "离开车站";
  story.scenes[0].script = "走　吧！\n  ";
  story.scenes.push({ ...newScene(), title: "雨夜", script: "\t𠮷 A" });
  assert.equal(storyLength(story), 5);
});

test("Markdown handoff round-trips multiline fields, dialogue and blank scenes without internal ids", () => {
  const story = newStory();
  story.title = "失物招领";
  story.brief = "车站。\n\n## 远景";
  story.reference_ids = ["private-source-id"];
  story.scenes = [{
    ...newScene(),
    title: "最后一班车",
    objective: "找到行李\n\n登车",
    script: "\n【铃响】\n\n**乘客**　我还没上车！  \n## 画外音\n\\## 站牌\n> 广播\n",
  }, newScene()];
  const markdown = exportStoryMarkdown(story);
  assert.match(markdown, /^# 失物招领\n/);
  assert.match(markdown, /非 Canon/);
  assert.match(markdown, /梗概：车站/);
  assert.match(markdown, /^## .*最后一班车$/m);
  assert.match(markdown, /任务目标：找到行李/);
  assert.ok(markdown.includes("【铃响】\n\n**乘客**　我还没上车！"));
  assert.ok(!markdown.includes(story.reference_ids[0]));
  for (const scene of story.scenes) assert.ok(!markdown.includes(scene.id));

  const imported = importStoryMarkdown(markdown);
  assert.deepEqual(imported.reference_ids, []);
  assert.equal(imported.title, story.title);
  assert.equal(imported.brief, story.brief);
  assert.equal(imported.scenes.length, story.scenes.length);
  imported.scenes.forEach((scene, index) => {
    const original = story.scenes[index];
    assert.notEqual(scene.id, original.id);
    assert.deepEqual(scene, { ...original, id: scene.id });
  });
});

test("existing mission scripts keep their preamble, scene headings and stage directions", () => {
  const text = [
    "\uFEFF# 支线任务　末班车",
    "",
    "> 试写 · 未采纳",
    "> 【】内为演出。",
    "",
    "## 任务接入　找到行李",
    "",
    "【汽笛响。】",
    "",
    "**站长**　请退后。",
    "",
    "## 交付　登车",
    "",
    "任务目标：出示车票",
    "",
    "【关门。】",
  ].join("\r\n");
  const story = importStoryMarkdown(text);
  assert.equal(story.title, "支线任务　末班车");
  assert.equal(story.brief, "试写 · 未采纳\n【】内为演出。");
  assert.equal(story.scenes.length, 2);
  assert.equal(story.scenes[0].title, "任务接入　找到行李");
  assert.equal(story.scenes[0].script, "【汽笛响。】\n\n**站长**　请退后。");
  assert.equal(story.scenes[1].objective, "出示车票");
  assert.equal(story.scenes[1].script, "【关门。】");
});

test("plain text and a single titled script preserve the entire opening", () => {
  const opening = "【黑屏】\n   先听见雨声。\n\n站长：谁？";
  const plain = importStoryMarkdown(opening);
  assert.equal(plain.title, "未命名剧情");
  assert.equal(plain.scenes.length, 1);
  assert.equal(plain.scenes[0].script, opening);
  assert.equal(importStoryMarkdown(`# 雨声\n\n${opening}`).scenes[0].script, opening);
  assert.equal(importStoryMarkdown(`${opening}\n\n## 第一场\n登车`).brief, opening);
});

test("import refuses blank or oversized drafts with a specific field and limit", () => {
  assert.throws(() => importStoryMarkdown("\n　\t"), /内容为空/);
  assert.throws(() => importStoryMarkdown("#   \n正文"), /标题不能为空/);
  assert.throws(() => importStoryMarkdown("# " + "字".repeat(161)), /标题.*160/);
  assert.throws(() => importStoryMarkdown("字".repeat(20001) + "\n## 场"), /梗概.*20000/);
  assert.throws(() => importStoryMarkdown("## " + "字".repeat(161)), /场名.*160/);
  assert.throws(() => importStoryMarkdown("## 场\n任务目标：" + "字".repeat(4001)), /任务目标.*4000/);
  assert.throws(() => importStoryMarkdown("字".repeat(50001)), /正文.*50000/);
  assert.throws(() => importStoryMarkdown("## 场\n".repeat(101)), /100 场/);
  const fullScene = `## 开场\n${"字".repeat(50000)}\n`;
  assert.throws(() => importStoryMarkdown(fullScene.repeat(10)), /总字数.*500000/);
  assert.equal(importStoryMarkdown("## 场\n".repeat(100)).scenes.length, 100);
  assert.equal(storyLength(importStoryMarkdown("𠮷".repeat(50000))), 50000);
});
