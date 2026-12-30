import type {
  ApiErrorBody,
  CharacterGenerationApiResponse,
  CharacterGenerationProposalResponse,
  LiveJobFailover,
  LiveJobStatusResponse,
  SavedCharacterDraftProposalRecord,
} from "../../lib/api/types";
import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";

export const GENERATION_TASKS_STORAGE_KEY = "game-ai-agent:generation-tasks:v1";
export const GENERATION_TASKS_STORAGE_VERSION = 1;
export const MAX_STORED_GENERATION_TASKS = 20;

export type CharacterGenerationTaskStatus =
  | "SUBMITTING"
  | "PENDING"
  | "RUNNING"
  | "SUCCEEDED"
  | "FAILED"
  | "CANCELLED"
  | "INTERRUPTED_UNKNOWN"
  | "EXPIRED";

export type CharacterTaskSaveState = "not_required" | "saving" | "saved" | "failed";

export interface SafeStoredTaskError {
  code: string;
  message: string;
  stage: string | null;
  retryable: boolean;
  status_code?: number | null;
  context_failure_reason?: string | null;
}

export interface CharacterGenerationTask {
  taskId: string;
  kind: "character_generation" | "character_edit_suggestion";
  requestId: string;
  jobId: string | null;
  status: CharacterGenerationTaskStatus;
  saveState: CharacterTaskSaveState;
  saveAttempted: boolean;
  createdAt: number;
  updatedAt: number;
  startedAt?: number | null;
  finishedAt?: number | null;
  currentPhase?: string | null;
  proposalId?: string | null;
  proposalName?: string | null;
  targetCharacterId?: string | null;
  targetProposalId?: string | null;
  saveError?: string | null;
  pollError?: string | null;
  error?: ApiErrorBody | SafeStoredTaskError | null;
  source?: "studio_new" | "studio_direction" | "studio_edit" | "restored";
  notified?: boolean;
  failedStage?: string | null;
  resumeAvailable?: boolean;
  resumeStage?: string | null;
  failover?: LiveJobFailover | null;
  fallbackConfirmationRequired?: boolean;
}

export type SkillGenerationTaskStatus =
  | "SUBMITTING"
  | "PENDING"
  | "RUNNING"
  | "SUCCEEDED"
  | "FAILED"
  | "CANCELLED"
  | "INTERRUPTED_UNKNOWN"
  | "UNKNOWN";

export interface SkillGenerationTask {
  taskId: string;
  kind: "skill_generation";
  runId: string;
  draftId?: string | null;
  clientRequestId?: string | null;
  characterId?: string | null;
  characterLabel?: string | null;
  status: SkillGenerationTaskStatus;
  currentStage?: string | null;
  generationContract?: string | null;
  generationMode?: "runtime" | "design_first" | "authoring_direct" | null;
  /** Navigation hint only. The workspace rechecks the source Run before accepting a new submission. */
  canRegenerateSkill?: boolean;
  /** Presentation only. A restored workspace rechecks the server response before offering replay. */
  offlineRecovery?: "available" | "repaired" | null;
  createdAt: number;
  updatedAt: number;
  startedAt?: number | null;
  finishedAt?: number | null;
  cancelRequested?: boolean;
  resumeAvailable?: boolean;
  pollError?: string | null;
  errorMessage?: string | null;
  source?: "submitted" | "restored" | "resumed" | "replay";
  notified?: boolean;
  /** Runtime-only: whether a status GET confirmed this task state. */
  pollConfirmed?: boolean;
  /** Runtime-only full run snapshot; never serialized to localStorage. */
  run?: CombatDesignerGenerationRun | null;
}

export type GenerationTask = CharacterGenerationTask | SkillGenerationTask;

export interface GenerationToast {
  id: string;
  taskId: string;
  kind: GenerationTask["kind"];
  tone: "success" | "warning" | "error" | "info";
  message: string;
  actionLabel?: string | null;
  href?: string | null;
  regenerateHref?: string | null;
}

export interface CharacterTaskResult {
  taskId: string;
  status: CharacterGenerationTaskStatus;
  result: CharacterGenerationApiResponse | SavedCharacterDraftProposalRecord | null;
  error: ApiErrorBody | null;
  savedRecord: SavedCharacterDraftProposalRecord | null;
  proposalId: string | null;
  saveState: CharacterTaskSaveState;
  saveError: string | null;
}

const CHARACTER_STATUSES: ReadonlySet<string> = new Set([
  "SUBMITTING",
  "PENDING",
  "RUNNING",
  "SUCCEEDED",
  "FAILED",
  "CANCELLED",
  "INTERRUPTED_UNKNOWN",
  "EXPIRED",
]);
const SAVE_STATES: ReadonlySet<string> = new Set(["not_required", "saving", "saved", "failed"]);
const SKILL_STATUSES: ReadonlySet<string> = new Set([
  "SUBMITTING",
  "PENDING",
  "RUNNING",
  "SUCCEEDED",
  "FAILED",
  "CANCELLED",
  "INTERRUPTED_UNKNOWN",
  "UNKNOWN",
]);

export function newGenerationRequestId(prefix: string): string {
  const uuid = globalThis.crypto?.randomUUID
    ? globalThis.crypto.randomUUID()
    : `${Date.now().toString(36)}_${Math.random().toString(36).slice(2)}`;
  return `${prefix}_${uuid.replaceAll("-", "")}`.slice(0, 128);
}

export function generateSkillClientRequestId(): string {
  const uuid = globalThis.crypto?.randomUUID
    ? globalThis.crypto.randomUUID()
    : `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
  return uuid.replaceAll("-", "").toLowerCase().padEnd(32, "0").slice(0, 32);
}

export function characterTaskId(kind: CharacterGenerationTask["kind"], requestId: string): string {
  return `${kind}:${requestId}`;
}

export function skillTaskId(runId: string): string {
  return `skill:${runId}`;
}

export function isTerminalCharacterStatus(status: CharacterGenerationTaskStatus): boolean {
  return ["SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED_UNKNOWN", "EXPIRED"].includes(status);
}

export function isTerminalSkillStatus(status: SkillGenerationTaskStatus): boolean {
  return ["SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED_UNKNOWN"].includes(status);
}

export function isTerminalTask(task: GenerationTask): boolean {
  return task.kind === "skill_generation"
    ? isTerminalSkillStatus(task.status)
    : isTerminalCharacterStatus(task.status);
}

export function isActiveTask(task: GenerationTask): boolean {
  if (task.status === "SUBMITTING" || task.status === "PENDING" || task.status === "RUNNING") {
    return true;
  }
  return task.kind !== "skill_generation" && task.status === "SUCCEEDED" && task.saveState === "saving";
}

export function isDisplayableActiveTask(task: GenerationTask): boolean {
  return isActiveTask(task);
}

export function isFinishedForCleanup(task: GenerationTask): boolean {
  return isTerminalTask(task) && !isActiveTask(task);
}

export function canCancelTask(task: GenerationTask): boolean {
  if (task.kind === "skill_generation") {
    return (task.status === "PENDING" || task.status === "RUNNING") && task.cancelRequested !== true;
  }
  if (!task.jobId) return false;
  return task.status === "PENDING" || task.status === "RUNNING";
}

export function canRetryCharacterSave(task: GenerationTask): task is CharacterGenerationTask {
  return task.kind === "character_generation"
    && task.status === "SUCCEEDED"
    && task.saveState === "failed";
}

export function canResumeCharacterTask(task: GenerationTask): task is CharacterGenerationTask {
  return task.kind === "character_generation"
    && task.status === "FAILED"
    && Boolean(task.jobId)
    && task.resumeAvailable === true;
}

export function canConfirmCharacterFallback(task: GenerationTask): task is CharacterGenerationTask {
  return task.kind === "character_generation"
    && task.status === "FAILED"
    && Boolean(task.jobId)
    && task.fallbackConfirmationRequired === true;
}

export function sortTasks(tasks: GenerationTask[]): GenerationTask[] {
  return [...tasks].sort((left, right) => right.createdAt - left.createdAt || left.taskId.localeCompare(right.taskId));
}

export function upsertTask(tasks: GenerationTask[], task: GenerationTask): GenerationTask[] {
  const next = tasks.filter((item) => item.taskId !== task.taskId);
  next.push(task);
  return sortTasks(next).slice(0, MAX_STORED_GENERATION_TASKS);
}

export function removeFinishedTasks(tasks: GenerationTask[]): GenerationTask[] {
  return tasks.filter((task) => !isFinishedForCleanup(task));
}

export function updateCharacterTask(
  task: CharacterGenerationTask,
  patch: Partial<CharacterGenerationTask>,
  now = Date.now(),
): CharacterGenerationTask {
  return {
    ...task,
    ...patch,
    updatedAt: now,
  };
}

export function updateSkillTask(
  task: SkillGenerationTask,
  patch: Partial<SkillGenerationTask>,
  now = Date.now(),
): SkillGenerationTask {
  return {
    ...task,
    ...patch,
    updatedAt: now,
  };
}

export function characterStatusFromLiveJob(status: LiveJobStatusResponse): CharacterGenerationTaskStatus {
  if (status.status === "SUCCEEDED") return "SUCCEEDED";
  if (status.status === "FAILED") {
    return status.error?.code === "LIVE_EXECUTION_CANCELLED" ? "CANCELLED" : "FAILED";
  }
  if (status.status === "CANCELLED") return "CANCELLED";
  if (status.status === "RUNNING") return "RUNNING";
  return "PENDING";
}

export function skillStatusFromRun(run: CombatDesignerGenerationRun): SkillGenerationTaskStatus {
  if (run.status === "QUEUED") return "PENDING";
  if (run.status === "RUNNING") return "RUNNING";
  if (run.status === "SUCCEEDED") return "SUCCEEDED";
  if (run.status === "FAILED") return "FAILED";
  if (run.status === "CANCELLED") return "CANCELLED";
  if (run.status === "INTERRUPTED_UNKNOWN") return "INTERRUPTED_UNKNOWN";
  return "UNKNOWN";
}

const LEGACY_SKILL_FAILURE = "AI 技能组设计未完成；原草稿未修改，请查看安全诊断。";
const INCONCLUSIVE_SKILL_FAILURE = "生成未完成，当前保存的诊断无法进一步确认具体原因。";

/** Retrying a narrow proposal as an entire kit would expand the requested scope. */
export function isFailedFullSkillRun(run: CombatDesignerGenerationRun | null | undefined): boolean {
  return run?.status === "FAILED"
    && (run.effective_status == null || run.effective_status === "FAILED")
    && run.status_evidence?.confidence !== "UNCONFIRMED"
    && run.generation_contract === "combat_designer_v6_unified"
    && run.generation_mode !== "design_first"
    && !run.stop_after_stage
    && !run.authoring_bridge;
}

/** A successful local check pauses the same Run before the next paid stage. */
export function skillOfflineRecovery(run: CombatDesignerGenerationRun): SkillGenerationTask["offlineRecovery"] {
  if (!isFailedFullSkillRun(run)) return null;
  if (run.error?.code === "COMBAT_SKILLKIT_OFFLINE_REPLAY_SUCCEEDED"
    && run.current_stage === "initial_numeric_design") return "repaired";
  const action = run.failure_summary?.next_action;
  return (run.current_stage === "skill_mechanics" || (run.current_stage === "numeric_constellations"
    && run.error?.details?.integrated_replay_ready === true)) && action?.kind === "OFFLINE_REPLAY"
    && action.provider_call_may_occur === false ? "available" : null;
}

/** Older Stage B histories concatenated both attempts and could include cascading state errors. */
function hasMixedStageBFailure(task: SkillGenerationTask): boolean {
  return task.currentStage === "skill_mechanics"
    && Boolean(task.errorMessage?.includes("自动修复后仍有未解决问题"))
    && !task.errorMessage?.includes("纠错稿");
}

/** Older compact tasks discarded the failure details or the distinction between full and partial Runs. */
export function needsSkillFailureRefresh(task: SkillGenerationTask): boolean {
  if (task.status !== "FAILED" || task.run || !task.currentStage) return false;
  return task.errorMessage === LEGACY_SKILL_FAILURE
    || task.errorMessage === INCONCLUSIVE_SKILL_FAILURE
    || hasMixedStageBFailure(task)
    || (task.currentStage === "numeric_constellations" && Boolean(task.errorMessage?.includes("整份技能机制")))
    || (task.canRegenerateSkill === undefined
      && task.generationContract === "combat_designer_v6_unified"
      && task.generationMode !== "design_first");
}

/** Keep the notification, compact history and workspace on the same safe diagnosis. */
export function skillRunErrorText(run: CombatDesignerGenerationRun): string | null {
  if (run.status !== "FAILED") return run.error?.message ?? null;
  const summary = run.failure_summary;
  const knownReason = typeof summary?.reason === "string" ? summary.reason.trim() : "";
  const reason = knownReason === INCONCLUSIVE_SKILL_FAILURE ? "" : knownReason;
  if (skillOfflineRecovery(run) === "repaired") {
    return reason || "技能机制已离线修复，未调用模型。下一步可继续数值设计。";
  }
  // Older servers classified an expired invocation deadline as a generic
  // request failure. Never infer a timeout from latency or missing HTTP data.
  if (summary?.category === "PROVIDER_TIMEOUT" && reason) return reason;
  if (run.error?.reason_code === "PROVIDER_TIMEOUT"
    || run.error?.details?.exception_type === "ModelDeadlineExceededError") {
    return "模型响应超时。请先核对模型用量，避免重复提交。";
  }
  if (reason) return reason;
  // Older parsers rejected every repeated key without checking the two values.
  if (run.error?.reason_code === "JSON_DUPLICATE_KEY" || run.error?.details?.reason_code === "JSON_DUPLICATE_KEY") {
    return "模型返回的技能数据里有重复字段，未能通过校验。";
  }
  if (!run.error?.details?.exception_type && run.error?.message
    && run.error.message !== LEGACY_SKILL_FAILURE && run.error.message !== INCONCLUSIVE_SKILL_FAILURE) {
    return run.error.message;
  }
  return "未收到明确的失败原因，请查看任务诊断。";
}

/** Persist only the navigation identity and user-facing explanation, never raw diagnostics. */
export function skillRunTaskDetails(run: CombatDesignerGenerationRun): Pick<SkillGenerationTask, "currentStage" | "errorMessage" | "draftId" | "canRegenerateSkill" | "offlineRecovery"> {
  const recovery = skillOfflineRecovery(run);
  const initialCount = run.failure_summary?.affected_fields?.length;
  const repairCount = run.failure_summary?.repair?.remaining_issues?.length;
  let message = skillRunErrorText(run);
  if (message && initialCount && repairCount && (run.current_stage === "skill_mechanics" || recovery === "repaired")) {
    const label = recovery ? "历史记录" : "校验记录";
    message = `${message}（${label} · 初稿 ${initialCount} 项，自动纠错稿 ${repairCount} 项）`;
  }
  return {
    canRegenerateSkill: isFailedFullSkillRun(run),
    offlineRecovery: recovery,
    currentStage: run.status === "FAILED"
      ? run.failure_summary?.stage ?? run.error?.stage ?? run.current_stage
      : run.current_stage,
    errorMessage: message,
    draftId: run.input_authoring_draft?.draft_id
      ?? run.failure_summary?.impact?.draft_id
      ?? run.candidate_recovery?.draft_id
      ?? run.authoring_bridge?.source_draft_id
      ?? null,
  };
}

export function safeErrorFromBody(error: ApiErrorBody | null | undefined): ApiErrorBody | null {
  if (!error) return null;
  return {
    code: typeof error.code === "string" ? error.code : "UNKNOWN_ERROR",
    status_code: typeof error.status_code === "number" ? error.status_code : null,
    message: typeof error.message === "string" ? error.message : "生成任务失败。",
    stage: typeof error.stage === "string" ? error.stage : null,
    retryable: error.retryable === true,
    ...(typeof error.context_failure_reason === "string"
      ? {context_failure_reason: error.context_failure_reason}
      : {}),
    details: {},
    audit: null,
  };
}

function safeStoredError(error: CharacterGenerationTask["error"]): SafeStoredTaskError | null {
  if (!error) return null;
  return {
    code: typeof error.code === "string" ? error.code : "UNKNOWN_ERROR",
    message: typeof error.message === "string" ? error.message : "生成任务失败。",
    stage: typeof error.stage === "string" ? error.stage : null,
    retryable: error.retryable === true,
    ...(typeof error.status_code === "number" ? {status_code: error.status_code} : {}),
    ...(typeof error.context_failure_reason === "string"
      ? {context_failure_reason: error.context_failure_reason}
      : {}),
  };
}

export function compactTaskForStorage(task: GenerationTask): Record<string, unknown> {
  if (task.kind === "skill_generation") {
    return {
      taskId: task.taskId,
      kind: task.kind,
      runId: task.runId,
      draftId: task.draftId ?? null,
      clientRequestId: task.clientRequestId ?? null,
      characterId: task.characterId ?? null,
      characterLabel: task.characterLabel ?? null,
      status: task.status,
      currentStage: task.currentStage ?? null,
      generationContract: task.generationContract ?? null,
      generationMode: task.generationMode ?? null,
      canRegenerateSkill: task.canRegenerateSkill,
      offlineRecovery: task.offlineRecovery,
      createdAt: task.createdAt,
      updatedAt: task.updatedAt,
      startedAt: task.startedAt ?? null,
      finishedAt: task.finishedAt ?? null,
      cancelRequested: task.cancelRequested === true,
      resumeAvailable: task.resumeAvailable === true,
      pollError: task.pollError ?? null,
      errorMessage: task.errorMessage ?? null,
      source: task.source ?? null,
      notified: task.notified === true,
    };
  }
  return {
    taskId: task.taskId,
    kind: task.kind,
    requestId: task.requestId,
    jobId: task.jobId ?? null,
    status: task.status,
    saveState: task.saveState,
    saveAttempted: task.saveAttempted === true,
    createdAt: task.createdAt,
    updatedAt: task.updatedAt,
    startedAt: task.startedAt ?? null,
    finishedAt: task.finishedAt ?? null,
    currentPhase: task.currentPhase ?? null,
    proposalId: task.proposalId ?? null,
    proposalName: task.proposalName ?? null,
    targetCharacterId: task.targetCharacterId ?? null,
    targetProposalId: task.targetProposalId ?? null,
    saveError: task.saveError ?? null,
    pollError: task.pollError ?? null,
    error: safeStoredError(task.error),
    source: task.source ?? null,
    notified: task.notified === true,
    failedStage: task.failedStage ?? null,
    resumeAvailable: task.resumeAvailable === true,
    resumeStage: task.resumeStage ?? null,
    fallbackConfirmationRequired: task.fallbackConfirmationRequired === true,
    failover: task.failover
      ? {
        state: task.failover.state,
        stage: task.failover.stage,
        trigger: task.failover.trigger,
        trigger_label: task.failover.trigger_label,
        primary_provider: task.failover.primary_provider,
        primary_model: task.failover.primary_model,
        fallback_provider: task.failover.fallback_provider,
        fallback_model: task.failover.fallback_model,
        reason: task.failover.reason,
        primary_failure_code: task.failover.primary_failure_code,
        fallback_failure_code: task.failover.fallback_failure_code,
        confirmation_required: task.failover.confirmation_required,
      }
      : null,
  };
}

export function serializeGenerationTasks(tasks: GenerationTask[]): string {
  const payload = {
    schema_version: GENERATION_TASKS_STORAGE_VERSION,
    tasks: sortTasks(tasks).slice(0, MAX_STORED_GENERATION_TASKS).map(compactTaskForStorage),
  };
  return JSON.stringify(payload);
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function stringOrNull(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

export function parseStoredGenerationTasks(serialized: string | null): GenerationTask[] {
  if (!serialized) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(serialized);
  } catch {
    return [];
  }
  const root = asRecord(parsed);
  if (!root || root.schema_version !== GENERATION_TASKS_STORAGE_VERSION || !Array.isArray(root.tasks)) {
    return [];
  }
  const tasks: GenerationTask[] = [];
  for (const raw of root.tasks) {
    const item = asRecord(raw);
    if (!item || typeof item.taskId !== "string" || typeof item.kind !== "string") continue;
    const createdAt = finiteNumber(item.createdAt);
    const updatedAt = finiteNumber(item.updatedAt);
    if (createdAt === null || updatedAt === null) continue;
    if (item.kind === "character_generation" || item.kind === "character_edit_suggestion") {
      if (typeof item.requestId !== "string" || typeof item.status !== "string" || !CHARACTER_STATUSES.has(item.status)) {
        continue;
      }
      const saveState = typeof item.saveState === "string" && SAVE_STATES.has(item.saveState)
        ? item.saveState as CharacterTaskSaveState
        : "not_required";
      const rawError = asRecord(item.error);
      const error: SafeStoredTaskError | null = rawError && typeof rawError.code === "string" && typeof rawError.message === "string"
        ? {
          code: rawError.code,
          message: rawError.message,
          stage: stringOrNull(rawError.stage),
          retryable: rawError.retryable === true,
          ...(typeof rawError.status_code === "number" ? {status_code: rawError.status_code} : {}),
          ...(typeof rawError.context_failure_reason === "string"
            ? {context_failure_reason: rawError.context_failure_reason}
            : {}),
        }
        : null;
      tasks.push({
        taskId: item.taskId,
        kind: item.kind,
        requestId: item.requestId,
        jobId: stringOrNull(item.jobId),
        status: item.status as CharacterGenerationTaskStatus,
        saveState,
        saveAttempted: item.saveAttempted === true,
        createdAt,
        updatedAt,
        startedAt: finiteNumber(item.startedAt),
        finishedAt: finiteNumber(item.finishedAt),
        currentPhase: stringOrNull(item.currentPhase),
        proposalId: stringOrNull(item.proposalId),
        proposalName: stringOrNull(item.proposalName),
        targetCharacterId: stringOrNull(item.targetCharacterId),
        targetProposalId: stringOrNull(item.targetProposalId),
        saveError: stringOrNull(item.saveError),
        pollError: stringOrNull(item.pollError),
        error,
        source: typeof item.source === "string" ? item.source as CharacterGenerationTask["source"] : "restored",
        notified: item.notified === true,
        failedStage: stringOrNull(item.failedStage),
        resumeAvailable: item.resumeAvailable === true,
        resumeStage: stringOrNull(item.resumeStage),
        fallbackConfirmationRequired: item.fallbackConfirmationRequired === true,
        failover: asRecord(item.failover)
          ? {
            state: stringOrNull((item.failover as Record<string, unknown>).state),
            stage: stringOrNull((item.failover as Record<string, unknown>).stage),
            trigger: stringOrNull((item.failover as Record<string, unknown>).trigger),
            trigger_label: stringOrNull((item.failover as Record<string, unknown>).trigger_label),
            primary_provider: stringOrNull((item.failover as Record<string, unknown>).primary_provider),
            primary_model: stringOrNull((item.failover as Record<string, unknown>).primary_model),
            fallback_provider: stringOrNull((item.failover as Record<string, unknown>).fallback_provider),
            fallback_model: stringOrNull((item.failover as Record<string, unknown>).fallback_model),
            reason: stringOrNull((item.failover as Record<string, unknown>).reason),
            primary_failure_code: stringOrNull((item.failover as Record<string, unknown>).primary_failure_code),
            fallback_failure_code: stringOrNull((item.failover as Record<string, unknown>).fallback_failure_code),
            confirmation_required: (item.failover as Record<string, unknown>).confirmation_required === true,
          }
          : null,
      });
    } else if (item.kind === "skill_generation") {
      if (typeof item.runId !== "string" || typeof item.status !== "string" || !SKILL_STATUSES.has(item.status)) {
        continue;
      }
      tasks.push({
        taskId: item.taskId,
        kind: "skill_generation",
        runId: item.runId,
        draftId: stringOrNull(item.draftId),
        clientRequestId: stringOrNull(item.clientRequestId),
        characterId: stringOrNull(item.characterId),
        characterLabel: stringOrNull(item.characterLabel),
        status: item.status as SkillGenerationTaskStatus,
        currentStage: stringOrNull(item.currentStage),
        generationContract: stringOrNull(item.generationContract),
        generationMode: item.generationMode === "design_first" || item.generationMode === "runtime" || item.generationMode === "authoring_direct"
          ? item.generationMode
          : null,
        canRegenerateSkill: typeof item.canRegenerateSkill === "boolean" ? item.canRegenerateSkill : undefined,
        offlineRecovery: item.offlineRecovery === "available" || item.offlineRecovery === "repaired" ? item.offlineRecovery : null,
        createdAt,
        updatedAt,
        startedAt: finiteNumber(item.startedAt),
        finishedAt: finiteNumber(item.finishedAt),
        cancelRequested: item.cancelRequested === true,
        resumeAvailable: item.resumeAvailable === true,
        pollError: stringOrNull(item.pollError),
        errorMessage: stringOrNull(item.errorMessage),
        source: typeof item.source === "string" ? item.source as SkillGenerationTask["source"] : "restored",
        notified: item.notified === true,
        run: null,
      });
    }
  }
  return sortTasks(tasks).slice(0, MAX_STORED_GENERATION_TASKS);
}

export function formatTaskElapsed(milliseconds: number): string {
  const totalSeconds = Math.max(0, Math.floor(milliseconds / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

export function taskElapsedMs(task: GenerationTask, now: number): number {
  if (task.kind === "skill_generation") {
    const end = typeof task.finishedAt === "number" ? task.finishedAt : now;
    return Math.max(0, end - task.createdAt);
  }
  const end = typeof task.finishedAt === "number" ? task.finishedAt : now;
  return Math.max(0, end - (task.createdAt ?? now));
}

const CHARACTER_PHASE_LABELS: Record<string, string> = {
  request_validation: "准备请求",
  v2_generation: "准备生成",
  concept_search: "候选方向",
  selector: "筛选方向",
  concept_selection: "筛选方向",
  planner: "规划设定与命名",
  generator: "生成提案",
  response_mapping: "整理结果",
  evaluation: "设计检查",
  finalization_context: "整理上下文",
};

export function characterPhaseLabel(phase: string | null | undefined): string | null {
  if (!phase) return null;
  return CHARACTER_PHASE_LABELS[phase] ?? phase;
}

const SKILL_STAGE_LABELS: Record<string, string> = {
  core_concept: "核心玩法构思",
  skill_mechanics: "技能机制展开",
  initial_numeric_design: "初始数值设计",
  numeric_constellations: "数值与命座",
  compile: "数值编译",
  mechanism_validation: "机制验证",
  human_review: "待人工审核",
  design_first_review: "策划人工审核",
  authoring_name: "技能命名提案",
  authoring_mechanic_recovery: "机制补全",
  authoring_skill: "技能补全",
  authoring_numeric: "数值补全",
  authoring_constellation: "命座补全",
};

export function skillStageLabel(stage: string | null | undefined): string | null {
  if (!stage) return null;
  return SKILL_STAGE_LABELS[stage] ?? stage;
}

export function taskTitle(task: GenerationTask): string {
  if (task.kind === "skill_generation") {
    const label = task.characterLabel?.trim();
    return label ? `技能生成 · ${label}` : "技能生成";
  }
  const name = task.proposalName?.trim();
  const base = task.kind === "character_edit_suggestion" ? "角色修改" : "角色生成";
  return name ? `${base} · ${name}` : base;
}

export function taskStatusLabel(task: GenerationTask): string {
  if (task.kind === "skill_generation") {
    if (task.status === "SUBMITTING") return "提交中";
    if (task.status === "PENDING") return "排队中";
    if (task.status === "RUNNING") return task.cancelRequested ? "已请求取消后续阶段" : "生成中";
    if (task.status === "SUCCEEDED") return "已完成，待人工审核";
    if (task.status === "FAILED") {
      if (task.offlineRecovery === "repaired") return "已离线修复";
      if (task.offlineRecovery === "available") return "可离线修复";
      return "失败";
    }
    if (task.status === "CANCELLED") return "已取消，已完成阶段保留";
    if (task.status === "INTERRUPTED_UNKNOWN") return "已中断，调用状态待核实";
    return "状态待核实";
  }
  if (task.status === "SUBMITTING") return "提交中";
  if (task.status === "PENDING") return "排队中";
  if (task.status === "RUNNING") return "生成中";
  if (task.status === "SUCCEEDED") {
    if (task.kind === "character_edit_suggestion") return "已完成，建议已保存";
    if (task.saveState === "saving") return "已完成，正在保存提案";
    if (task.saveState === "saved") return "已完成，提案已保存";
    if (task.saveState === "failed") return "已完成，自动保存失败";
    return "已完成";
  }
  if (task.status === "FAILED") return "失败";
  if (task.status === "CANCELLED") return "已取消";
  if (task.status === "INTERRUPTED_UNKNOWN") return "已中断，状态未知";
  return "结果已过期";
}

export function taskPhaseText(task: GenerationTask): string | null {
  if (task.kind === "skill_generation") {
    if (task.status === "PENDING" || task.status === "SUBMITTING") return "排队等待";
    const stage = skillStageLabel(task.currentStage);
    return stage ? `当前阶段：${stage}` : null;
  }
  if (task.status === "PENDING" || task.status === "SUBMITTING") return "排队等待";
  const phase = characterPhaseLabel(task.currentPhase);
  return phase ? `当前阶段：${phase}` : null;
}

export function taskWorkspaceLabel(task: GenerationTask): string {
  if (task.kind !== "skill_generation" || task.status !== "FAILED" || !task.currentStage) return "返回工作区";
  if (task.offlineRecovery === "available") return "离线修复 · 不耗额度";
  if (task.offlineRecovery === "repaired") return "前往数值设计";
  return "查看失败诊断";
}

/** The fragment opens confirmation only. No input text or authorization is carried in the URL. */
export function skillRegenerateHref(task: GenerationTask): string | null {
  if (task.kind !== "skill_generation" || task.status !== "FAILED" || !task.currentStage
    || !task.runId || !task.characterId || task.pollError || task.offlineRecovery || needsSkillFailureRefresh(task)) return null;
  if (task.run) {
    if (!isFailedFullSkillRun(task.run) || task.run.run_id !== task.runId || task.run.character_id !== task.characterId) return null;
  } else if (!task.canRegenerateSkill || task.generationContract !== "combat_designer_v6_unified"
    || task.generationMode === "design_first") return null;

  const params = new URLSearchParams({character_id: task.characterId, run_id: task.runId});
  if (task.draftId) params.set("draft_id", task.draftId);
  params.set("view", "generation");
  return `/skills?${params.toString()}#regenerate-skill-kit`;
}

export function taskWorkspaceHref(task: GenerationTask): string {
  if (task.kind === "skill_generation") {
    const params = new URLSearchParams();
    if (task.characterId) params.set("character_id", task.characterId);
    // A rejected submission has a client request ID but no server-side Run.
    const submissionFailed = task.status === "FAILED" && !task.currentStage;
    if (task.runId && !submissionFailed) params.set("run_id", task.runId);
    if (task.status === "FAILED") {
      // V6 restoration rejects a Run when its input draft is missing from the URL.
      if (task.draftId) params.set("draft_id", task.draftId);
      params.set("view", submissionFailed ? "generation" : "repair");
    } else {
      params.set("view", isTerminalSkillStatus(task.status) ? "review" : "generation");
    }
    const anchor = task.status === "FAILED" && !submissionFailed ? "#generation-failure" : "";
    return `/skills?${params.toString()}${anchor}`;
  }
  if (task.targetCharacterId && task.kind === "character_edit_suggestion") {
    return `/studio?canon_character=${encodeURIComponent(task.targetCharacterId)}`;
  }
  return "/studio";
}

export function taskProposalHref(task: GenerationTask): string | null {
  if (task.kind === "skill_generation") {
    if (!task.runId || !task.characterId || task.status === "FAILED") return null;
    return `/skills?character_id=${encodeURIComponent(task.characterId)}&run_id=${encodeURIComponent(task.runId)}&view=review`;
  }
  if (task.proposalId) return `/studio?proposal=${encodeURIComponent(task.proposalId)}`;
  if (task.kind === "character_edit_suggestion" && task.targetProposalId) {
    return `/studio?proposal=${encodeURIComponent(task.targetProposalId)}`;
  }
  return null;
}

export function taskErrorText(task: GenerationTask): string | null {
  if (task.kind === "skill_generation") {
    if (needsSkillFailureRefresh(task)) {
      if (task.pollError) return task.pollError;
      if (task.errorMessage === INCONCLUSIVE_SKILL_FAILURE || hasMixedStageBFailure(task)) {
        return "正在读取已保存的失败原因…";
      }
    }
    return task.errorMessage || task.pollError || null;
  }
  if (task.error && typeof task.error.message === "string") return task.error.message;
  if (task.saveError) return task.saveError;
  return task.pollError || null;
}

export function characterTaskToToast(task: CharacterGenerationTask): GenerationToast | null {
  if (task.status === "SUCCEEDED") {
    if (task.kind === "character_edit_suggestion") {
      return {
        id: `toast:${task.taskId}:${task.updatedAt}`,
        taskId: task.taskId,
        kind: task.kind,
        tone: "success",
        message: "角色修改建议已生成，审核草稿已保存；未写入正式角色。",
        actionLabel: task.proposalId ? "查看提案" : "返回工作区",
        href: taskWorkspaceHref(task),
      };
    }
    if (task.saveState === "saved") {
      return {
        id: `toast:${task.taskId}:${task.updatedAt}`,
        taskId: task.taskId,
        kind: task.kind,
        tone: "success",
        message: "角色生成完成，提案已自动保存，等待人工审核。",
        actionLabel: task.proposalId ? "查看提案" : "返回工作区",
        href: taskWorkspaceHref(task),
      };
    }
    if (task.saveState === "failed") {
      return {
        id: `toast:${task.taskId}:${task.updatedAt}`,
        taskId: task.taskId,
        kind: task.kind,
        tone: "warning",
        message: "角色生成完成，但提案自动保存失败；结果已保留，可在任务中心重试保存。",
        actionLabel: "返回工作区",
        href: taskWorkspaceHref(task),
      };
    }
    return null;
  }
  if (task.status === "FAILED") {
    return {
      id: `toast:${task.taskId}:${task.updatedAt}`,
      taskId: task.taskId,
      kind: task.kind,
      tone: "error",
      message: `角色生成失败：${task.error?.message ?? "请查看任务记录。"}`,
      actionLabel: "返回工作区",
      href: taskWorkspaceHref(task),
    };
  }
  if (task.status === "CANCELLED") {
    return {
      id: `toast:${task.taskId}:${task.updatedAt}`,
      taskId: task.taskId,
      kind: task.kind,
      tone: "info",
      message: "角色生成任务已取消。",
    };
  }
  if (task.status === "INTERRUPTED_UNKNOWN") {
    return {
      id: `toast:${task.taskId}:${task.updatedAt}`,
      taskId: task.taskId,
      kind: task.kind,
      tone: "warning",
      message: "角色生成任务状态未知或已中断；系统没有自动重试。",
      actionLabel: "返回工作区",
      href: taskWorkspaceHref(task),
    };
  }
  return null;
}

export function skillTaskToToast(task: SkillGenerationTask): GenerationToast | null {
  if (task.status === "SUCCEEDED") {
    return {
      id: `toast:${task.taskId}:${task.updatedAt}`,
      taskId: task.taskId,
      kind: task.kind,
      tone: "success",
      message: "技能生成任务已完成，结果保存在任务记录中，等待人工审核；当前草稿未被自动改写。",
      actionLabel: "返回工作区",
      href: taskWorkspaceHref(task),
    };
  }
  if (task.status === "FAILED") {
    const stage = task.currentStage && SKILL_STAGE_LABELS[task.currentStage];
    const message = taskErrorText(task) ?? "请查看任务记录。";
    const recoveryTone = task.offlineRecovery === "repaired" ? "success" : "info";
    return {
      id: `toast:${task.taskId}:${task.updatedAt}`,
      taskId: task.taskId,
      kind: task.kind,
      tone: task.offlineRecovery ? recoveryTone : "error",
      message: task.offlineRecovery ? message : `技能生成失败${stage ? `（${stage}）` : ""}。${message}`,
      actionLabel: taskWorkspaceLabel(task),
      href: taskWorkspaceHref(task),
      regenerateHref: skillRegenerateHref(task),
    };
  }
  if (task.status === "CANCELLED") {
    return {
      id: `toast:${task.taskId}:${task.updatedAt}`,
      taskId: task.taskId,
      kind: task.kind,
      tone: "info",
      message: "技能生成任务已取消；已完成阶段仍保留，当前草稿未修改。",
      actionLabel: "返回工作区",
      href: taskWorkspaceHref(task),
    };
  }
  if (task.status === "INTERRUPTED_UNKNOWN") {
    return {
      id: `toast:${task.taskId}:${task.updatedAt}`,
      taskId: task.taskId,
      kind: task.kind,
      tone: "warning",
      message: "技能生成任务已中断或状态未知；系统没有自动恢复或重试。",
      actionLabel: "返回工作区",
      href: taskWorkspaceHref(task),
    };
  }
  return null;
}

export function taskToast(task: GenerationTask): GenerationToast | null {
  return task.kind === "skill_generation"
    ? skillTaskToToast(task)
    : characterTaskToToast(task);
}

export function isCharacterProposalResponse(
  value: CharacterGenerationApiResponse | SavedCharacterDraftProposalRecord | null | undefined,
): value is CharacterGenerationProposalResponse {
  return Boolean(
    value
    && typeof value === "object"
    && "proposal" in value
    && "request" in value
    && "schema_version" in value
    && value.schema_version === "web-character-generation-proposal/0.1",
  );
}

export function isSavedProposalRecord(
  value: CharacterGenerationApiResponse | SavedCharacterDraftProposalRecord | null | undefined,
): value is SavedCharacterDraftProposalRecord {
  return Boolean(
    value
    && typeof value === "object"
    && "proposal_id" in value
    && "proposal" in value
    && "revision" in value
    && value.schema_version === "web-character-draft-proposal-record/0.1",
  );
}

export function proposalDisplayName(
  result: CharacterGenerationApiResponse | SavedCharacterDraftProposalRecord | null | undefined,
): string | null {
  if (!result) return null;
  if (isSavedProposalRecord(result)) {
    if (result.proposal.mode === "EXISTING_CHARACTER_EDIT") {
      return result.proposal.edit_context?.target_name ?? null;
    }
    return typeof result.proposal.name === "string" && result.proposal.name.trim()
      ? result.proposal.name.trim()
      : null;
  }
  if (isCharacterProposalResponse(result)) {
    const name = result.proposal.name;
    return typeof name === "string" && name.trim() ? name.trim() : null;
  }
  return typeof result.draft?.name === "string" && result.draft.name.trim()
    ? result.draft.name.trim()
    : null;
}
