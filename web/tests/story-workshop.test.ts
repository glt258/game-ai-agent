import assert from "node:assert/strict";
import test from "node:test";

import {
  assembleDraftFromWorkshop,
  type StoryBlueprint,
  type StorySceneResponse,
} from "../features/story-designer/story-generation-api";
import {exportStoryMarkdown, importStoryMarkdown} from "../features/story-designer/story-model";

test("assembleDraftFromWorkshop builds a StoryDraft that round-trips Studio Markdown", () => {
  const blueprint: StoryBlueprint = {
    schema_version: "story_blueprint_v1",
    source_concept_id: "dir_1",
    title: "返场快门",
    logline: "试映会镜墙失控，玩家与同伴在十分钟内救人断环。",
    setting_and_time: "新河区，深夜连续约 8 分钟。",
    cast_roles: [],
    anomaly_mechanic: {
      working_name: "回单钟摆",
      anchor_carrier: "镜面灯箱与追光轨",
      trigger_loop: "追光照到突出手影即触发实绸动作。",
      misleading_appearance: "像单纯道具故障。",
      counterplay_and_break_condition: "接住人后切断追光并斩断绷带扣。",
      resolution_state: "loop_broken",
    },
    knowledge_matrix: [],
    scenes: [
      {
        scene_id: "scene_01",
        title: "错拍开场",
        objective: "稳住现场",
        location: "新河区影廊",
        present_characters: ["玩家", "夜莺"],
        entering_state: "电梯开门。",
        conflict_turn: "海报红手翻出画框。",
        player_interaction: "拔刃截击。",
        failure_or_retry_beat: "失手从电梯门后重试。",
        exiting_state: "退至摄影台。",
      },
      {
        scene_id: "scene_02",
        title: "断环收束",
        objective: "斩开镜墙",
        location: "西侧看台",
        present_characters: ["玩家", "夜莺", "帕菲"],
        entering_state: "追光熄灭。",
        conflict_turn: "绸冠坠落。",
        player_interaction: "沿亮线斩开绷带扣。",
        failure_or_retry_beat: null,
        exiting_state: "全员撤离。",
      },
    ],
    temporary_inventions: ["海上影廊"],
  };

  const sceneMap: Record<string, StorySceneResponse> = {
    scene_01: {
      canon_status: "non_canon_draft",
      mode: "offline",
      scene_script: {
        schema_version: "story_scene_script_v1",
        scene_id: "scene_01",
        title: "错拍开场",
        objective: "稳住现场",
        blocks: [],
        continuity_handoff: "已抵达摄影台。",
      },
      rendered_script: "【黑屏。快门声响。】\n\n**夜莺**　别关灯。",
      audit: {},
    },
    scene_02: {
      canon_status: "non_canon_draft",
      mode: "offline",
      scene_script: {
        schema_version: "story_scene_script_v1",
        scene_id: "scene_02",
        title: "断环收束",
        objective: "斩开镜墙",
        blocks: [],
        continuity_handoff: "全员撤离。",
      },
      rendered_script: "【偏置/战斗介入】沿亮线突进斩开绷带扣。",
      audit: {},
    },
  };

  const draft = assembleDraftFromWorkshop(blueprint, sceneMap, ["char_launch_003", "char_launch_002"]);
  assert.equal(draft.title, "返场快门");
  assert.deepEqual(draft.reference_ids, ["char_launch_003", "char_launch_002"]);
  assert.equal(draft.scenes.length, 2);
  assert.match(draft.brief, /核心异象：回单钟摆/);
  assert.match(draft.brief, /海上影廊/);

  const exported = exportStoryMarkdown(draft);
  const reimported = importStoryMarkdown(exported);
  assert.equal(reimported.title, "返场快门");
  assert.equal(reimported.scenes.length, 2);
  assert.equal(reimported.scenes[0].objective, "稳住现场");
  assert.match(reimported.scenes[0].script, /夜莺/);
});
