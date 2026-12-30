import assert from "node:assert/strict";
import test from "node:test";
import {createElement, type ComponentProps} from "react";
import {renderToStaticMarkup} from "react-dom/server";

import {CharacterProfileCanvas} from "../features/character-studio/components/CharacterProfileCanvas";
import type {CharacterDraftProposal, SavedCharacterDraftProposalRecord} from "../lib/api/types";

const proposal: CharacterDraftProposal = {
  draft_id: "draft-test",
  proposal_version: "character_draft_proposal_v1",
  mode: "NEW_CHARACTER",
  generation_status: "GENERATED_DRAFT",
  review_status: "REVIEW_REQUIRED",
  canon_status: "NOT_RUN",
  edit_context: null,
  frozen_name: "阿霁",
  name: "阿霁",
  legal_age_status: "unknown",
  gender: null,
  playable: true,
  rarity: null,
  faction_id: null,
  combat_role_profile: {primary_role: null, secondary_roles: []},
  occupation: null,
  social_role: null,
  design_pitch: null,
  personality: [],
  background: null,
  story_hook: null,
  ability_concept: null,
  knowledge_scope: null,
  relationship_ideas: ["与同伴建立互信"],
  visual_direction: null,
  missing_fields: [],
  optional_missing_fields: [],
  field_issues: [],
  unmapped_fields: {},
  normalized_fields: [],
  new_design_fields: [],
};

const record: SavedCharacterDraftProposalRecord = {
  schema_version: "web-character-draft-proposal-record/0.1",
  proposal_id: "proposal-test",
  review_state: "REVIEW_REQUIRED",
  canon_status: "NOT_RUN",
  revision: 1,
  created_at: "2026-12-17T00:00:00Z",
  updated_at: "2026-12-17T00:00:00Z",
  generation: null,
  proposal,
  validation: null,
};

function renderCanvas(overrides: Partial<ComponentProps<typeof CharacterProfileCanvas>> = {}) {
  const noop = () => {};
  return renderToStaticMarkup(createElement(CharacterProfileCanvas, {
    mode: "new_character",
    canonical: null,
    canonCharacters: [],
    proposal,
    generation: null,
    record,
    validation: null,
    sourceStale: false,
    saving: false,
    saveError: null,
    isDirty: false,
    editingLocked: false,
    section: "relationships",
    onSectionChange: noop,
    onProposalChange: noop,
    onSelectConceptDirection: noop,
    onEnsureEditDraft: async () => null,
    onSaveEditDraft: async () => false,
    onSave: noop,
    onValidate: noop,
    onPublish: noop,
    onConfirmUpdate: noop,
    formalUpdatePending: false,
    formalUpdateError: null,
    onEditModeChange: noop,
    isEditing: false,
    ...overrides,
  }));
}

test("a clean saved proposal shows its status and archive link without a save action", () => {
  const html = renderCanvas();
  assert.match(html, /role="status">已保存到本机/);
  assert.match(html, /href="\/saved-characters">在我的作品中查看/);
  assert.match(html, />编辑草稿<\/button>/);
  assert.match(html, />加入正式世界观<\/button>/);
  assert.doesNotMatch(html, />保存(?:角色草稿|修改)<\/button>/);
  assert.match(renderCanvas({isEditing: true}), /修改内容后可保存/);
});

test("first save, pending edits, and a failed save expose the appropriate action", () => {
  assert.match(renderCanvas({record: null}), /class="button-primary" type="button">保存角色草稿/);
  assert.match(renderCanvas({isDirty: true, isEditing: true}), /class="button-primary" type="button">保存修改/);
  const failed = renderCanvas({isDirty: true, saveError: "测试保存错误"});
  assert.match(failed, /class="button-primary" type="button">重试保存/);
  assert.match(failed, /role="alert"><strong>草稿未保存<\/strong><span>测试保存错误/);
});

test("published drafts link to the formal character rather than offering another creation", () => {
  const html = renderCanvas({record: {...record, published_character_id: "char_studio_test"}});
  assert.match(html, /href="\/canon\/char_studio_test">查看正式角色/);
  assert.doesNotMatch(html, />加入正式世界观<\/button>/);
});

test("a save in progress or locked editor cannot start a duplicate save", () => {
  assert.match(renderCanvas({saving: true, isDirty: true}), /class="button-primary" type="button" disabled="">正在保存…/);
  assert.match(renderCanvas({editingLocked: true, isDirty: true}), /class="button-primary" type="button" disabled="">保存修改/);
});
