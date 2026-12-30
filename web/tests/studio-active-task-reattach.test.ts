import assert from "node:assert/strict";
import test from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";

import {
  canReattachTaskToNewCharacterCanvas,
  displayStatusForCharacterTask,
  findActiveCharacterGenerationTask,
  isActiveCharacterGenerationTask,
} from "../features/character-studio/active-generation-task";
import {CharacterGenerationActivity} from "../features/character-studio/components/CharacterDraftProposalWorkspace";
import type {CharacterGenerationTask, GenerationTask} from "../features/generation-tasks/generation-task-state";

function makeCharacterTask(overrides: Partial<CharacterGenerationTask> = {}): CharacterGenerationTask {
  return {
    taskId: "character:req_1",
    kind: "character_generation",
    requestId: "req_1",
    jobId: "req_1",
    status: "RUNNING",
    saveState: "not_required",
    saveAttempted: false,
    createdAt: 1_000,
    updatedAt: 2_000,
    startedAt: 1_100,
    currentPhase: "planner",
    source: "studio_new",
    ...overrides,
  };
}

test("findActiveCharacterGenerationTask picks the latest active character generation including saving handoff", () => {
  const older = makeCharacterTask({taskId: "character:old", status: "RUNNING", updatedAt: 2_000});
  const newer = makeCharacterTask({taskId: "character:new", status: "SUBMITTING", updatedAt: 4_000});
  const finished = makeCharacterTask({taskId: "character:done", status: "SUCCEEDED", saveState: "saved", updatedAt: 5_000});
  const saving = makeCharacterTask({taskId: "character:saving", status: "SUCCEEDED", saveState: "saving", updatedAt: 6_000});
  const editTask = makeCharacterTask({
    taskId: "character:edit",
    kind: "character_edit_suggestion",
    status: "RUNNING",
    updatedAt: 9_000,
  });

  const tasks: GenerationTask[] = [older, newer, finished, editTask];
  assert.equal(findActiveCharacterGenerationTask(tasks)?.taskId, "character:new");
  assert.equal(findActiveCharacterGenerationTask([...tasks, saving])?.taskId, "character:saving");
  assert.equal(isActiveCharacterGenerationTask(finished), false);
  assert.equal(isActiveCharacterGenerationTask(editTask), false);
});

test("displayStatusForCharacterTask maps SUBMITTING to PENDING and auto-saving SUCCEEDED to RUNNING", () => {
  assert.equal(displayStatusForCharacterTask(makeCharacterTask({status: "SUBMITTING"}), null), "PENDING");
  assert.equal(
    displayStatusForCharacterTask(makeCharacterTask({status: "SUCCEEDED", saveState: "saving"}), null),
    "RUNNING",
  );
  assert.equal(displayStatusForCharacterTask(makeCharacterTask({status: "RUNNING"}), null), "RUNNING");
  assert.equal(displayStatusForCharacterTask(null, "PENDING"), "PENDING");
});

test("canReattachTaskToNewCharacterCanvas only reattaches on idle blank new-character canvas", () => {
  const blank = {
    workbenchMode: "new_character" as const,
    hasProposalDraft: false,
    hasCanonicalCharacter: false,
    hasCurrentDraft: false,
    proposalOpenPending: false,
    hasUrlTarget: false,
    requestState: "idle" as const,
  };
  assert.equal(canReattachTaskToNewCharacterCanvas(blank), true);
  assert.equal(canReattachTaskToNewCharacterCanvas({...blank, requestState: "loading"}), false);
  assert.equal(canReattachTaskToNewCharacterCanvas({...blank, requestState: "error"}), false);
  assert.equal(canReattachTaskToNewCharacterCanvas({...blank, workbenchMode: "existing_character"}), false);
  assert.equal(canReattachTaskToNewCharacterCanvas({...blank, hasProposalDraft: true}), false);
  assert.equal(canReattachTaskToNewCharacterCanvas({...blank, hasCanonicalCharacter: true}), false);
});

test("CharacterGenerationActivity accepts external startedAt and switching mode without percentage text", () => {
  const html = renderToStaticMarkup(createElement(CharacterGenerationActivity, {
    status: "RUNNING",
    phase: "planner",
    startedAt: 1_700_000_000_000,
    switching: true,
  }));
  const visibleText = html.replace(/<[^>]+>/g, " ");
  assert.match(html, /role="progressbar"/);
  assert.match(visibleText, /规划设定/);
  assert.doesNotMatch(visibleText, /%/);
});
