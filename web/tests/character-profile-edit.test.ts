import assert from "node:assert/strict";
import test from "node:test";

import type {
  CanonEntityDetailResponse,
  CharacterDraftProposal,
  CharacterGenerationProposalResponse,
} from "../lib/api/types";
import {
  acceptSuggestionField,
  buildExistingCharacterEditBrief,
  createExistingCharacterEditProposal,
  rejectSuggestionField,
  toExistingCharacterSuggestion,
} from "../features/character-studio/edit-proposals";

function canonCharacter(): CanonEntityDetailResponse {
  return {
    schema_version: "web-canon-entity/0.1",
    entity_id: "char_test_001",
    entity_type: "character",
    name: "Synthetic Character",
    aliases: [],
    summary: "Synthetic profile used in a unit test.",
    tags: [],
    relation_count: 0,
    visibility: "public",
    playable: false,
    rarity: null,
    source_fingerprint: "a".repeat(64),
    sections: {
      faction: null,
      lore: null,
      character: {
        display_name: "Synthetic Character",
        aliases: [],
        occupation: "Test occupation",
        faction_id: null,
        first_impression: "A synthetic source profile.",
        combat_role: null,
        public_reputation: null,
        tags: [],
        profile: {
          name: {display_name: "Synthetic Character", aliases: []},
          basic_profile: {occupation: "Test occupation"},
          character_hook: {first_impression: "A synthetic source profile."},
          personality: {surface_traits: ["careful"]},
          gameplay: {playable: false, rarity: null, release_status: "npc_only"},
        },
      },
      project: null,
      case: null,
      incident: null,
      story: null,
    },
    relationships: [],
    provenance: [],
  };
}

function generationProposal(): CharacterGenerationProposalResponse {
  const base = createExistingCharacterEditProposal(canonCharacter());
  const proposal: CharacterDraftProposal = {
    ...base,
    mode: "NEW_CHARACTER",
    edit_context: null,
    generation_status: "GENERATED_DRAFT",
    name: "Synthetic Character",
    occupation: "Updated occupation",
    design_pitch: "A clearer first impression.",
    personality: ["more deliberate", "still warm"],
    background: "A longer life-history suggestion.",
    story_hook: "A new story entry point.",
    ability_concept: "A bounded, non-combat ability.",
    knowledge_scope: "Speaks carefully about verified facts.",
    relationship_ideas: ["An unconfirmed colleague relationship."],
    weapon_design: {
      name: "不速之客",
      form: "一只能够改变体型的异常生命。",
      category: "角色绑定的异常生命",
      operation: "与角色协同近身移动和连续扑击。",
      combat_expression: "异常生命抛起敌人后由角色接续攻击。",
      special_properties: "短暂伸展巨大的爪子与尾巴。",
      character_connection: "顽皮而可靠，呼应角色亲切俏皮的性格。",
      limitations: "不生成额外世界规则或技能数值。",
      design_status: "UNREVIEWED",
    },
  };
  return {
    schema_version: "web-character-generation-proposal/0.1",
    status: "review_required",
    request: {
      brief: "Synthetic request.",
      hard_constraints: [],
      soft_preferences: [],
      forbidden_elements: [],
      desired_connections: [],
      request_id: "test_request_001",
      combat_role_profile: null,
    },
    proposal,
    plan: null,
    validators: [],
    model_invocations: [],
    usage_summary: {
      invocation_count: 0,
      reported_usage_count: 0,
      known_input_tokens: null,
      known_output_tokens: null,
      known_total_tokens: null,
      complete: false,
    },
    pipeline: [],
    audit: {},
  };
}

test("existing edits bind by stable Canon ID and include current profile context", () => {
  const character = canonCharacter();
  const draft = createExistingCharacterEditProposal(character);
  const brief = buildExistingCharacterEditBrief(
    "Make her motivations easier to understand.",
    character,
    ["personality", "story_hook"],
    {},
  );

  assert.equal(draft.mode, "EXISTING_CHARACTER_EDIT");
  assert.equal(draft.edit_context?.target_character_id, "char_test_001");
  assert.equal(draft.edit_context?.source_fingerprint, "a".repeat(64));
  assert.match(brief, /char_test_001/);
  assert.match(brief, /personality\.surface_traits/);
  assert.match(brief, /未选字段必须保持原值/);
});

test("AI output is scoped, Canon-mappable fields patch the draft, and relationships stay proposals", () => {
  const generated = generationProposal();
  const suggestion = toExistingCharacterSuggestion(
    generated,
    "Improve personality and relationship ideas.",
    ["personality", "relationship_ideas", "background"],
  );
  const editDraft: CharacterDraftProposal = {
    ...createExistingCharacterEditProposal(canonCharacter()),
    edit_context: {
      ...createExistingCharacterEditProposal(canonCharacter()).edit_context!,
      ai_history: [suggestion],
    },
  };

  assert.deepEqual(suggestion.suggested_changes, {
    "personality.surface_traits": ["more deliberate", "still warm"],
  });
  assert.deepEqual(suggestion.proposal_only_changes, {
    relationship_ideas: ["An unconfirmed colleague relationship."],
    background: "A longer life-history suggestion.",
  });

  const acceptedPersonality = acceptSuggestionField(
    editDraft,
    suggestion.proposal_id,
    "personality.surface_traits",
  );
  const acceptedRelationship = acceptSuggestionField(
    acceptedPersonality,
    suggestion.proposal_id,
    "relationship_ideas",
  );
  assert.deepEqual(
    acceptedRelationship.edit_context?.accepted_changes["personality.surface_traits"],
    ["more deliberate", "still warm"],
  );
  assert.deepEqual(
    acceptedRelationship.edit_context?.proposal_only_changes.relationship_ideas,
    ["An unconfirmed colleague relationship."],
  );
  assert.equal(
    acceptedRelationship.edit_context?.ai_history[0].field_decisions["personality.surface_traits"],
    "ACCEPTED",
  );
  assert.equal(acceptedRelationship.edit_context?.ai_history[0].decision, "PENDING");

  const rejectedBackground = rejectSuggestionField(
    acceptedRelationship,
    suggestion.proposal_id,
    "background",
  );
  assert.equal(
    rejectedBackground.edit_context?.ai_history[0].field_decisions.background,
    "REJECTED",
  );
  assert.equal(rejectedBackground.edit_context?.proposal_only_changes.background, undefined);
});

test("weapon proposals become status-free patches in the existing character draft", () => {
  const generated = generationProposal();
  const suggestion = toExistingCharacterSuggestion(
    generated,
    "为她设计一个可靠的异常伙伴。",
    ["weapon_design"],
  );
  const base = createExistingCharacterEditProposal(canonCharacter());
  const editDraft: CharacterDraftProposal = {
    ...base,
    edit_context: {...base.edit_context!, ai_history: [suggestion]},
  };
  const accepted = acceptSuggestionField(editDraft, suggestion.proposal_id, "weapon_design");

  assert.deepEqual(suggestion.suggested_changes.weapon_design, {
    name: "不速之客",
    form: "一只能够改变体型的异常生命。",
    category: "角色绑定的异常生命",
    operation: "与角色协同近身移动和连续扑击。",
    combat_expression: "异常生命抛起敌人后由角色接续攻击。",
    special_properties: "短暂伸展巨大的爪子与尾巴。",
    character_connection: "顽皮而可靠，呼应角色亲切俏皮的性格。",
    limitations: "不生成额外世界规则或技能数值。",
  });
  assert.equal(accepted.edit_context?.accepted_changes.weapon_design &&
    "design_status" in (accepted.edit_context.accepted_changes.weapon_design as Record<string, unknown>), false);
});

test("existing character edit proposal preserves formal background, knowledge, visual direction and weapon", () => {
  const source = canonCharacter();
  const profile = source.sections.character!.profile;
  profile.narrative = {background: "Canonical background summary."};
  profile.phenotype = {design_notes: "Tall dark coat with brass accents."};
  profile.agent_profile = {knowledge_style: "Knows containment procedure."};
  profile.weapon_design = {
    name: "铭阖",
    form: "重刃",
    category: "近身重刃",
    operation: "连击落钉",
    combat_expression: "铅灰碎纹",
    special_properties: "黄铜活字",
    character_connection: "排版收藏",
    limitations: "近身圈域",
    design_status: "CONFIRMED",
  };

  const draft = createExistingCharacterEditProposal(source);
  assert.equal(draft.background, "Canonical background summary.");
  assert.equal(draft.knowledge_scope, "Knows containment procedure.");
  assert.equal(draft.visual_direction, "Tall dark coat with brass accents.");
  assert.equal(draft.weapon_design?.name, "铭阖");
});
