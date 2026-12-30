import {ApiClientError, request} from "../../lib/api/client";
import type {StoryDraft} from "./story-model";

export type StoryGenerationMode = "live" | "offline";
export type StoryQuestType =
  | "main_story"
  | "commission_side"
  | "character_quest"
  | "event_quest"
  | "hub_daily";

export type StoryBriefContract = {
  brief_id: string;
  title_hint: string | null;
  quest_type: StoryQuestType;
  premise_prompt: string;
  district_or_setting: string;
  featured_character_ids: string[];
  support_character_ids: string[];
  forbidden_character_ids: string[];
  faction_ids: string[];
  include_player_protagonist: boolean;
  require_anomaly: boolean;
  require_bias_mechanics: boolean;
  no_canon_ship_pairing: boolean;
  max_in_world_timespan: string;
  target_scene_count: number;
  target_playtime_minutes: number;
  tone_keywords: string[];
  immutable_constraints: string[];
  custom_notes: string;
};

export type StoryConceptCandidate = {
  concept_id: string;
  working_title: string;
  hook: string;
  central_conflict: string;
  anomaly_rule: string;
  bias_gameplay_hook: string;
  player_core_verb: string;
  character_friction: string;
  ending_payoff: string;
  differentiation_axis: string;
};

export type StoryConceptSearch = {
  schema_version: "story_concept_search_v1";
  concepts: StoryConceptCandidate[];
};

export type BlueprintCastEntry = {
  character_id: string;
  display_name: string;
  is_temporary_npc: boolean;
  scene_motivation: string;
  voice_anchor: string;
  bias_usage_plan: string;
};

export type BlueprintAnomalyMechanic = {
  working_name: string;
  anchor_carrier: string;
  trigger_loop: string;
  misleading_appearance: string;
  counterplay_and_break_condition: string;
  resolution_state: string;
};

export type KnowledgeMatrixEntry = {
  holder_name: string;
  knows_at_start: string[];
  hidden_or_misbelieves: string[];
  learns_in_scene_id: string | null;
  must_not_know: string[];
};

export type BlueprintSceneBeat = {
  scene_id: string;
  title: string;
  objective: string;
  location: string;
  present_characters: string[];
  entering_state: string;
  conflict_turn: string;
  player_interaction: string;
  failure_or_retry_beat: string | null;
  exiting_state: string;
};

export type StoryBlueprint = {
  schema_version: "story_blueprint_v1";
  source_concept_id: string;
  title: string;
  logline: string;
  setting_and_time: string;
  cast_roles: BlueprintCastEntry[];
  anomaly_mechanic: BlueprintAnomalyMechanic | null;
  knowledge_matrix: KnowledgeMatrixEntry[];
  scenes: BlueprintSceneBeat[];
  temporary_inventions: string[];
};

export type StorySceneScript = {
  schema_version: "story_scene_script_v1";
  scene_id: string;
  title: string;
  objective: string;
  blocks: Array<Record<string, unknown>>;
  continuity_handoff: string;
};

export type StoryCharacterOption = {
  id: string;
  display_name: string;
  occupation: string;
  faction_id: string | null;
  playable: boolean;
};

export type StoryFactionOption = {
  id: string;
  name: string;
};

export type StoryPresetOption = {
  id: string;
  label: string;
  brief: StoryBriefContract;
};

export type StoryProviderStatus = {
  configured: boolean;
  provider: string | null;
  model: string | null;
  source: string | null;
  error_message: string | null;
};

export type StoryGenerationMeta = {
  characters: StoryCharacterOption[];
  factions: StoryFactionOption[];
  districts: string[];
  presets: StoryPresetOption[];
  provider_status: StoryProviderStatus;
};

export type StoryConceptsResponse = {
  canon_status: "non_canon_draft";
  mode: StoryGenerationMode;
  context_fingerprint: string;
  reference_ids: string[];
  concept_search: StoryConceptSearch;
  audit: Record<string, unknown>;
};

export type StoryBlueprintResponse = {
  canon_status: "non_canon_draft";
  mode: StoryGenerationMode;
  context_fingerprint: string;
  reference_ids: string[];
  blueprint: StoryBlueprint;
  audit: Record<string, unknown>;
};

export type StorySceneResponse = {
  canon_status: "non_canon_draft";
  mode: StoryGenerationMode;
  scene_script: StorySceneScript;
  rendered_script: string;
  audit: Record<string, unknown>;
};

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object";
}

function isMeta(value: unknown): value is StoryGenerationMeta {
  return (
    isObject(value)
    && Array.isArray(value.characters)
    && Array.isArray(value.factions)
    && Array.isArray(value.districts)
    && Array.isArray(value.presets)
    && isObject(value.provider_status)
  );
}

function isConceptsResponse(value: unknown): value is StoryConceptsResponse {
  return (
    isObject(value)
    && isObject(value.concept_search)
    && Array.isArray(value.concept_search.concepts)
    && Array.isArray(value.reference_ids)
  );
}

function isBlueprintResponse(value: unknown): value is StoryBlueprintResponse {
  return (
    isObject(value)
    && isObject(value.blueprint)
    && Array.isArray(value.blueprint.scenes)
    && Array.isArray(value.reference_ids)
  );
}

function isSceneResponse(value: unknown): value is StorySceneResponse {
  return (
    isObject(value)
    && isObject(value.scene_script)
    && typeof value.rendered_script === "string"
  );
}

const base = "/story-generation";
const invalidCode = "STORY_GENERATION_RESPONSE_INVALID";

export const storyGenerationApi = {
  meta() {
    return request(`${base}/meta`, {method: "GET", cache: "no-store"}, isMeta, invalidCode);
  },
  concepts(brief: StoryBriefContract, mode: StoryGenerationMode) {
    return request(
      `${base}/concepts`,
      {
        method: "POST",
        body: JSON.stringify({brief, mode}),
      },
      isConceptsResponse,
      invalidCode,
    );
  },
  blueprint(
    brief: StoryBriefContract,
    selectedConcept: StoryConceptCandidate,
    mode: StoryGenerationMode,
    humanFeedback?: string,
  ) {
    return request(
      `${base}/blueprint`,
      {
        method: "POST",
        body: JSON.stringify({
          brief,
          selected_concept: selectedConcept,
          human_feedback: humanFeedback?.trim() || null,
          mode,
        }),
      },
      isBlueprintResponse,
      invalidCode,
    );
  },
  scene(
    brief: StoryBriefContract,
    blueprint: StoryBlueprint,
    sceneId: string,
    mode: StoryGenerationMode,
    priorHandoff?: string | null,
    humanFeedback?: string,
  ) {
    return request(
      `${base}/scene`,
      {
        method: "POST",
        body: JSON.stringify({
          brief,
          blueprint,
          scene_id: sceneId,
          prior_handoff: priorHandoff || null,
          human_feedback: humanFeedback?.trim() || null,
          mode,
        }),
      },
      isSceneResponse,
      invalidCode,
    );
  },
};

export function storyGenerationError(error: unknown): string {
  if (!(error instanceof ApiClientError)) {
    return error instanceof Error ? error.message : "剧情生成失败，请重试。";
  }
  if (error.statusCode === 0) {
    return "无法连接本地 Studio 后端，请确认服务仍在运行。";
  }
  return error.message || "剧情生成失败，请检查约束单或模型设置。";
}

export function assembleDraftFromWorkshop(
  blueprint: StoryBlueprint,
  sceneMap: Record<string, StorySceneResponse>,
  referenceIds: string[],
): StoryDraft {
  const briefLines = [
    blueprint.logline,
    `场域与时间：${blueprint.setting_and_time}`,
  ];
  if (blueprint.anomaly_mechanic) {
    briefLines.push(
      `核心异象：${blueprint.anomaly_mechanic.working_name} — ${blueprint.anomaly_mechanic.trigger_loop}`,
    );
  }
  if (blueprint.temporary_inventions.length > 0) {
    briefLines.push(`本稿临时虚构（非 Canon）：${blueprint.temporary_inventions.join("、")}`);
  }
  return {
    title: blueprint.title,
    brief: briefLines.join("\n"),
    reference_ids: [...referenceIds],
    scenes: blueprint.scenes.map((scene) => {
      const generated = sceneMap[scene.scene_id];
      return {
        id: scene.scene_id,
        title: generated?.scene_script.title || scene.title,
        objective: generated?.scene_script.objective || scene.objective,
        script: generated?.rendered_script || "",
      };
    }),
  };
}
