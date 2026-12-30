import type {LiveJobStatusResponse} from "../../lib/api/types";
import type {CharacterGenerationTask, GenerationTask} from "../generation-tasks/generation-task-state";

export function isActiveCharacterGenerationTask(
  task: GenerationTask | null | undefined,
): task is CharacterGenerationTask {
  return Boolean(
    task
    && task.kind === "character_generation"
    && (
      task.status === "SUBMITTING"
      || task.status === "PENDING"
      || task.status === "RUNNING"
      || (task.status === "SUCCEEDED" && task.saveState === "saving")
    ),
  );
}

/**
 * Pick the most recently updated in-flight character generation task so `/studio`
 * can re-bind its progress view after navigating away or switching characters.
 */
export function findActiveCharacterGenerationTask(
  tasks: readonly GenerationTask[],
): CharacterGenerationTask | null {
  let latest: CharacterGenerationTask | null = null;
  for (const task of tasks) {
    if (!isActiveCharacterGenerationTask(task)) continue;
    if (
      latest === null
      || task.updatedAt > latest.updatedAt
      || (task.updatedAt === latest.updatedAt && task.createdAt > latest.createdAt)
    ) {
      latest = task;
    }
  }
  return latest;
}

export function displayStatusForCharacterTask(
  task: CharacterGenerationTask | null | undefined,
  fallbackStatus: LiveJobStatusResponse["status"] | null,
): LiveJobStatusResponse["status"] | null {
  if (!task) return fallbackStatus;
  if (task.status === "SUBMITTING") return "PENDING";
  if (task.status === "SUCCEEDED" && task.saveState === "saving") return "RUNNING";
  if (
    task.status === "PENDING"
    || task.status === "RUNNING"
    || task.status === "FAILED"
    || task.status === "CANCELLED"
  ) {
    return task.status;
  }
  return fallbackStatus;
}

export function canReattachTaskToNewCharacterCanvas(state: {
  workbenchMode: "new_character" | "existing_character";
  hasProposalDraft: boolean;
  hasCanonicalCharacter: boolean;
  hasCurrentDraft: boolean;
  proposalOpenPending: boolean;
  hasUrlTarget: boolean;
  requestState: "idle" | "loading" | "success" | "error";
}): boolean {
  return (
    state.workbenchMode === "new_character"
    && !state.hasProposalDraft
    && !state.hasCanonicalCharacter
    && !state.hasCurrentDraft
    && !state.proposalOpenPending
    && !state.hasUrlTarget
    && state.requestState === "idle"
  );
}
