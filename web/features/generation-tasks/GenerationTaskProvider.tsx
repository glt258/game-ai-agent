"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {apiClient, ApiClientError} from "../../lib/api/client";
import type {
  ApiErrorBody,
  CharacterGenerationApiResponse,
  CharacterGenerationProposalResponse,
  CharacterEditSuggestionJobRequest,
  CharacterGenerationRequest,
  LiveJobAccepted,
  LiveJobStatusResponse,
  SavedCharacterDraftProposalRecord,
} from "../../lib/api/types";
import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import {
  GENERATION_TASKS_STORAGE_KEY,
  canConfirmCharacterFallback,
  canResumeCharacterTask,
  canRetryCharacterSave,
  characterStatusFromLiveJob,
  characterTaskId,
  generateSkillClientRequestId,
  isCharacterProposalResponse,
  isSavedProposalRecord,
  isTerminalCharacterStatus,
  isTerminalSkillStatus,
  needsSkillFailureRefresh,
  newGenerationRequestId,
  parseStoredGenerationTasks,
  proposalDisplayName,
  serializeGenerationTasks,
  skillRunTaskDetails,
  skillStatusFromRun,
  skillTaskId,
  taskToast,
  updateCharacterTask,
  updateSkillTask,
  upsertTask,
  type CharacterGenerationTask,
  type CharacterGenerationTaskStatus,
  type CharacterTaskResult,
  type GenerationTask,
  type GenerationToast,
  type SkillGenerationTask,
  type SkillGenerationTaskStatus,
} from "./generation-task-state";

export interface CharacterGenerationSubmitParams {
  payload: CharacterGenerationRequest;
  source?: CharacterGenerationTask["source"];
}

export interface CharacterEditSuggestionSubmitParams {
  proposalId: string;
  targetCharacterId?: string | null;
  payload: CharacterEditSuggestionJobRequest;
}

export interface SkillTaskMeta {
  characterId?: string | null;
  characterLabel?: string | null;
  source?: SkillGenerationTask["source"];
}

export interface GenerationTaskContextValue {
  tasks: GenerationTask[];
  toasts: GenerationToast[];
  submitCharacterGeneration(params: CharacterGenerationSubmitParams): Promise<{taskId: string}>;
  submitCharacterEditSuggestion(params: CharacterEditSuggestionSubmitParams): Promise<{taskId: string}>;
  waitForCharacterTask(taskId: string): Promise<CharacterTaskResult>;
  retryTaskProposalSave(taskId: string): Promise<boolean>;
  resumeCharacterTask(taskId: string): Promise<boolean>;
  confirmCharacterFallback(taskId: string): Promise<boolean>;
  dismissCharacterFallback(taskId: string): Promise<boolean>;
  getCharacterTaskResult(taskId: string): CharacterTaskResult | null;
  submitSkillRun(
    request: Parameters<typeof apiClient.startCombatSkillKitGeneration>[0],
    meta?: SkillTaskMeta,
  ): Promise<CombatDesignerGenerationRun>;
  trackSkillRun(
    run: CombatDesignerGenerationRun,
    meta?: SkillTaskMeta,
    options?: {confirmed?: boolean},
  ): void;
  ensureSkillRun(runId: string, meta?: SkillTaskMeta): void;
  getSkillTask(runId: string): SkillGenerationTask | null;
  getSkillTaskByTaskId(taskId: string): SkillGenerationTask | null;
  getLatestSkillTaskForCharacter(characterId: string): SkillGenerationTask | null;
  getSkillRun(runId: string): CombatDesignerGenerationRun | null;
  subscribeSkillRun(runId: string, listener: (run: CombatDesignerGenerationRun) => void): () => void;
  waitForSkillRun(
    runId: string,
    onUpdate?: (run: CombatDesignerGenerationRun) => void,
  ): Promise<CombatDesignerGenerationRun | null>;
  cancelSkillRun(runId: string): Promise<CombatDesignerGenerationRun | null>;
  updateTrackedSkillRun(run: CombatDesignerGenerationRun, meta?: SkillTaskMeta): void;
  cancelTask(taskId: string): Promise<boolean>;
  removeTask(taskId: string): void;
  clearFinishedTasks(): void;
  dismissToast(id: string): void;
}

const GenerationTaskContext = createContext<GenerationTaskContextValue | null>(null);

function errorBodyFromUnknown(caught: unknown): ApiErrorBody {
  if (caught instanceof ApiClientError) {
    const error = caught.payload.error;
    return {
      ...error,
      details: error.details && typeof error.details === "object" ? error.details : {},
      audit: error.audit ?? null,
    };
  }
  return {
    code: "GENERATION_TASK_FAILED",
    message: caught instanceof Error && caught.message ? caught.message : "生成任务失败。",
    stage: "client",
    retryable: false,
    details: {},
    audit: null,
  };
}

function taskErrorFromClientError(caught: unknown, fallback: string): ApiErrorBody {
  const body = errorBodyFromUnknown(caught);
  if (caught instanceof ApiClientError) return body;
  return {...body, message: body.message || fallback};
}

function parseRunCreatedAt(value: string | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function terminalRunTimestamp(run: CombatDesignerGenerationRun, createdAt: number, fallback: number): number {
  const updatedAt = parseRunCreatedAt(run.updated_at);
  return updatedAt === null ? fallback : Math.max(createdAt, updatedAt);
}

export function GenerationTaskProvider({children}: {children: ReactNode}) {
  const [tasks, setTasks] = useState<GenerationTask[]>([]);
  const [toasts, setToasts] = useState<GenerationToast[]>([]);
  const tasksRef = useRef<GenerationTask[]>([]);
  const mountedRef = useRef(true);
  const characterRawResultsRef = useRef(new Map<string, CharacterGenerationApiResponse | SavedCharacterDraftProposalRecord>());
  const characterResultsRef = useRef(new Map<string, CharacterTaskResult>());
  const characterWaitersRef = useRef(new Map<string, Set<(result: CharacterTaskResult) => void>>());
  const autoSaveInFlightRef = useRef(new Set<string>());
  const characterPollTimersRef = useRef(new Map<string, number>());
  const characterPollInFlightRef = useRef(new Set<string>());
  const characterPollDelayRef = useRef(new Map<string, number>());
  const characterPollBackoffRef = useRef(new Map<string, number>());
  const skillRunsRef = useRef(new Map<string, CombatDesignerGenerationRun>());
  const skillListenersRef = useRef(new Map<string, Set<(run: CombatDesignerGenerationRun) => void>>());
  const skillWaitersRef = useRef(new Map<string, Set<(run: CombatDesignerGenerationRun | null) => void>>());
  const skillPollTimersRef = useRef(new Map<string, number>());
  const skillPollInFlightRef = useRef(new Set<string>());
  const skillPollDelayRef = useRef(new Map<string, number>());
  const skillPollBackoffRef = useRef(new Map<string, number>());
  const skillPlaceholderTasksRef = useRef(new Map<string, string>());

  const persistTasks = useCallback((next: GenerationTask[]) => {
    try {
      window.localStorage.setItem(GENERATION_TASKS_STORAGE_KEY, serializeGenerationTasks(next));
    } catch {
      // Browser storage may be unavailable; in-memory tracking still remains.
    }
  }, []);

  const commitTasks = useCallback((updater: (current: GenerationTask[]) => GenerationTask[]): GenerationTask[] => {
    const next = updater(tasksRef.current);
    tasksRef.current = next;
    if (mountedRef.current) setTasks(next);
    persistTasks(next);
    return next;
  }, [persistTasks]);

  const pushToast = useCallback((toast: GenerationToast | null) => {
    if (!toast) return;
    setToasts((current) => [...current.filter((item) => item.taskId !== toast.taskId), toast].slice(-5));
  }, []);

  const dismissToast = useCallback((id: string) => {
    setToasts((current) => current.filter((item) => item.id !== id));
  }, []);

  const getTaskById = useCallback((taskId: string): GenerationTask | null => {
    return tasksRef.current.find((task) => task.taskId === taskId) ?? null;
  }, []);

  const getCharacterTaskById = useCallback((taskId: string): CharacterGenerationTask | null => {
    const task = tasksRef.current.find((item) => item.taskId === taskId);
    return task && task.kind !== "skill_generation" ? task : null;
  }, []);

  const getSkillTaskByRunId = useCallback((runId: string): SkillGenerationTask | null => {
    const task = tasksRef.current.find((item) => item.kind === "skill_generation" && item.runId === runId);
    return task && task.kind === "skill_generation" ? task : null;
  }, []);

  const commitCharacterTask = useCallback((
    taskId: string,
    updater: (task: CharacterGenerationTask) => CharacterGenerationTask,
  ): CharacterGenerationTask | null => {
    let updated: CharacterGenerationTask | null = null;
    const next = tasksRef.current.map((item) => {
      if (item.taskId !== taskId || item.kind === "skill_generation") return item;
      updated = updater(item);
      return updated;
    });
    if (updated === null) return null;
    tasksRef.current = next;
    if (mountedRef.current) setTasks(next);
    persistTasks(next);
    return updated;
  }, [persistTasks]);

  const commitSkillTask = useCallback((
    taskId: string,
    updater: (task: SkillGenerationTask) => SkillGenerationTask,
  ): SkillGenerationTask | null => {
    let updated: SkillGenerationTask | null = null;
    const next = tasksRef.current.map((item) => {
      if (item.taskId !== taskId || item.kind !== "skill_generation") return item;
      updated = updater(item);
      return updated;
    });
    if (updated === null) return null;
    tasksRef.current = next;
    if (mountedRef.current) setTasks(next);
    persistTasks(next);
    return updated;
  }, [persistTasks]);

  const resolveCharacterWaiters = useCallback((taskId: string, outcome: CharacterTaskResult) => {
    characterResultsRef.current.set(taskId, outcome);
    const waiters = characterWaitersRef.current.get(taskId);
    characterWaitersRef.current.delete(taskId);
    if (waiters) {
      for (const resolve of waiters) resolve(outcome);
    }
  }, []);

  const waitForCharacterTask = useCallback((taskId: string): Promise<CharacterTaskResult> => {
    const completed = characterResultsRef.current.get(taskId);
    if (completed) return Promise.resolve(completed);
    const task = getCharacterTaskById(taskId);
    if (task && isTerminalCharacterStatus(task.status)) {
      const fallback: CharacterTaskResult = {
        taskId,
        status: task.status,
        result: characterRawResultsRef.current.get(taskId) ?? null,
        error: task.error && "details" in task.error
          ? task.error as ApiErrorBody
          : {code: "GENERATION_TASK_FAILED", message: task.saveError ?? task.pollError ?? "生成任务已结束。", stage: null, retryable: false, details: {}, audit: null},
        savedRecord: null,
        proposalId: task.proposalId ?? null,
        saveState: task.saveState,
        saveError: task.saveError ?? "",
      };
      return Promise.resolve(fallback);
    }
    return new Promise((resolve) => {
      const set = characterWaitersRef.current.get(taskId) ?? new Set();
      set.add(resolve);
      characterWaitersRef.current.set(taskId, set);
    });
  }, [getCharacterTaskById]);

  const getCharacterTaskResult = useCallback((taskId: string): CharacterTaskResult | null => {
    return characterResultsRef.current.get(taskId) ?? null;
  }, []);

  const autoSaveCharacterProposal = useCallback(async (
    taskId: string,
    generation: CharacterGenerationProposalResponse,
    options: {forceToast?: boolean} = {},
  ): Promise<boolean> => {
    if (autoSaveInFlightRef.current.has(taskId)) return false;
    autoSaveInFlightRef.current.add(taskId);
    try {
      const before = getCharacterTaskById(taskId);
      if (!before) return false;
      commitCharacterTask(taskId, (task) => updateCharacterTask(task, {
        status: "SUCCEEDED",
        saveState: "saving",
        saveAttempted: true,
        saveError: null,
        currentPhase: null,
        pollError: null,
      }));
      try {
        const record = await apiClient.createSavedCharacterProposal({
          schema_version: "web-character-draft-proposal-save/0.1",
          generation,
          proposal: generation.proposal,
        });
        const taskBeforeUpdate = getCharacterTaskById(taskId);
        const shouldNotify = taskBeforeUpdate?.notified !== true;
        const updated = commitCharacterTask(taskId, (task) => updateCharacterTask(task, {
          status: "SUCCEEDED",
          saveState: "saved",
          saveAttempted: true,
          proposalId: record.proposal_id,
          proposalName: proposalDisplayName(record) ?? task.proposalName ?? null,
          saveError: null,
          pollError: null,
          currentPhase: null,
          finishedAt: task.finishedAt ?? Date.now(),
          notified: shouldNotify ? true : task.notified === true,
        }));
        resolveCharacterWaiters(taskId, {
          taskId,
          status: "SUCCEEDED",
          result: generation,
          error: null,
          savedRecord: record,
          proposalId: record.proposal_id,
          saveState: "saved",
          saveError: "",
        });
        if (updated && (shouldNotify || options.forceToast)) {
          pushToast({
            id: `toast:${taskId}:saved:${Date.now()}`,
            taskId,
            kind: "character_generation",
            tone: "success",
            message: "角色生成完成，提案已自动保存，等待人工审核；未写入正式角色。",
            actionLabel: "查看提案",
            href: `/studio?proposal=${encodeURIComponent(record.proposal_id)}`,
          });
        }
        return true;
      } catch (caught) {
        const message = caught instanceof ApiClientError
          ? caught.message
          : "角色提案自动保存失败。";
        const taskBeforeUpdate = getCharacterTaskById(taskId);
        const shouldNotify = taskBeforeUpdate?.notified !== true;
        const updated = commitCharacterTask(taskId, (task) => updateCharacterTask(task, {
          status: "SUCCEEDED",
          saveState: "failed",
          saveAttempted: true,
          saveError: message,
          pollError: null,
          currentPhase: null,
          finishedAt: task.finishedAt ?? Date.now(),
          notified: shouldNotify ? true : task.notified === true,
        }));
        resolveCharacterWaiters(taskId, {
          taskId,
          status: "SUCCEEDED",
          result: generation,
          error: null,
          savedRecord: null,
          proposalId: null,
          saveState: "failed",
          saveError: message,
        });
        if (updated && shouldNotify) {
          pushToast(taskToast(updated));
        }
        return false;
      }
    } finally {
      autoSaveInFlightRef.current.delete(taskId);
    }
  }, [commitCharacterTask, getCharacterTaskById, pushToast, resolveCharacterWaiters]);

  const finishCharacterWithoutResult = useCallback((
    taskId: string,
    status: CharacterGenerationTaskStatus,
    error: ApiErrorBody,
    messageOverride?: string,
  ) => {
    const before = getCharacterTaskById(taskId);
    if (!before) return null;
    const shouldNotify = before.notified !== true;
    const updated = commitCharacterTask(taskId, (task) => updateCharacterTask(task, {
      status,
      error,
      saveError: status === "EXPIRED" ? messageOverride ?? error.message : task.saveError ?? null,
      currentPhase: null,
      pollError: null,
      finishedAt: task.finishedAt ?? Date.now(),
      notified: shouldNotify ? true : task.notified === true,
      failedStage: null,
      resumeAvailable: false,
      resumeStage: null,
    }));
    if (!updated) return null;
    resolveCharacterWaiters(taskId, {
      taskId,
      status: updated.status,
      result: characterRawResultsRef.current.get(taskId) ?? null,
      error,
      savedRecord: null,
      proposalId: updated.proposalId ?? null,
      saveState: updated.saveState,
      saveError: updated.saveError ?? "",
    });
    if (shouldNotify) pushToast(taskToast(updated));
    return updated;
  }, [commitCharacterTask, getCharacterTaskById, pushToast, resolveCharacterWaiters]);

  const applyCharacterJobStatus = useCallback((
    taskId: string,
    status: LiveJobStatusResponse,
  ): CharacterGenerationTaskStatus | null => {
    const task = getCharacterTaskById(taskId);
    if (!task) return null;
    if (status.kind !== task.kind) {
      finishCharacterWithoutResult(
        taskId,
        "FAILED",
        {
          code: "LIVE_JOB_KIND_MISMATCH",
          message: "生成任务返回的类型与跟踪记录不一致。",
          stage: "live_execution",
          retryable: false,
          details: {},
          audit: null,
        },
      );
      return "FAILED";
    }
    const mapped = characterStatusFromLiveJob(status);
    const now = Date.now();
    if (status.status === "PENDING" || status.status === "RUNNING") {
      commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        status: mapped,
        jobId: status.job_id,
        currentPhase: status.current_phase ?? current.currentPhase ?? null,
        pollError: null,
        startedAt: current.startedAt ?? now,
        failedStage: null,
        resumeAvailable: false,
        resumeStage: null,
        failover: status.failover ?? current.failover ?? null,
        fallbackConfirmationRequired: status.fallback_confirmation_required === true,
      }, now));
      return mapped;
    }
    if (status.status === "SUCCEEDED") {
      const result = status.result;
      if (task.kind === "character_edit_suggestion") {
        if (!isSavedProposalRecord(result)) {
          finishCharacterWithoutResult(
            taskId,
            "FAILED",
            {
              code: "CHARACTER_EDIT_RESULT_INVALID",
              message: "已有角色修改没有返回可用提案。",
              stage: "live_execution",
              retryable: false,
              details: {},
              audit: null,
            },
          );
          return "FAILED";
        }
        characterRawResultsRef.current.set(taskId, result);
        const before = getCharacterTaskById(taskId);
        const shouldNotify = before?.notified !== true;
        const updated = commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
          status: "SUCCEEDED",
          saveState: "not_required",
          saveAttempted: true,
          jobId: status.job_id,
          proposalId: result.proposal_id,
          targetProposalId: result.proposal_id,
          targetCharacterId: result.proposal.edit_context?.target_character_id ?? current.targetCharacterId ?? null,
          proposalName: proposalDisplayName(result),
          currentPhase: null,
          pollError: null,
          finishedAt: now,
          notified: shouldNotify ? true : current.notified === true,
          failedStage: null,
          resumeAvailable: false,
          resumeStage: null,
        }, now));
        resolveCharacterWaiters(taskId, {
          taskId,
          status: "SUCCEEDED",
          result,
          error: null,
          savedRecord: result,
          proposalId: result.proposal_id,
          saveState: "not_required",
          saveError: "",
        });
        if (updated && shouldNotify) pushToast(taskToast(updated));
        return "SUCCEEDED";
      }
      if (!result || (!isCharacterProposalResponse(result) && !("draft" in result && result.schema_version === "web-character-generation/0.1"))) {
        finishCharacterWithoutResult(
          taskId,
          "FAILED",
          {
            code: "CHARACTER_GENERATION_RESULT_INVALID",
            message: "Live 生成没有返回已完成角色草稿或审核提案。",
            stage: "live_execution",
            retryable: false,
            details: {},
            audit: null,
          },
        );
        return "FAILED";
      }
      characterRawResultsRef.current.set(taskId, result);
      if (isCharacterProposalResponse(result)) {
        const before = getCharacterTaskById(taskId);
        const needsSave = !before?.proposalId
          && before?.saveState !== "failed"
          && before?.saveState !== "saved";
        const updatingSaveState = needsSave
          ? "saving"
          : before?.saveState === "failed"
            ? "failed"
            : before?.saveState === "saved"
              ? "saved"
              : "not_required";
        commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
          status: "SUCCEEDED",
          saveState: updatingSaveState,
          saveAttempted: current.saveAttempted || needsSave,
          jobId: status.job_id,
          proposalName: proposalDisplayName(result) ?? current.proposalName ?? null,
          currentPhase: null,
          pollError: null,
          finishedAt: current.finishedAt ?? now,
          failedStage: null,
          resumeAvailable: false,
          resumeStage: null,
          failover: status.failover ?? current.failover ?? null,
          fallbackConfirmationRequired: false,
        }, now));
        if (needsSave) {
          void autoSaveCharacterProposal(taskId, result);
        } else if (before) {
          resolveCharacterWaiters(taskId, {
            taskId,
            status: "SUCCEEDED",
            result,
            error: null,
            savedRecord: null,
            proposalId: before.proposalId ?? null,
            saveState: before.saveState,
            saveError: before.saveError ?? "",
          });
        }
        return "SUCCEEDED";
      }
      const before = getCharacterTaskById(taskId);
      const shouldNotify = before?.notified !== true;
      const updated = commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        status: "SUCCEEDED",
        saveState: "not_required",
        saveAttempted: true,
        jobId: status.job_id,
        proposalName: proposalDisplayName(result) ?? current.proposalName ?? null,
        currentPhase: null,
        pollError: null,
        finishedAt: now,
        notified: shouldNotify ? true : current.notified === true,
        failedStage: null,
        resumeAvailable: false,
        resumeStage: null,
        failover: status.failover ?? current.failover ?? null,
        fallbackConfirmationRequired: false,
      }, now));
      resolveCharacterWaiters(taskId, {
        taskId,
        status: "SUCCEEDED",
        result,
        error: null,
        savedRecord: null,
        proposalId: null,
        saveState: "not_required",
        saveError: "",
      });
      if (updated && shouldNotify) pushToast(taskToast(updated));
      return "SUCCEEDED";
    }
    if (status.status === "CANCELLED" || (status.status === "FAILED" && status.error?.code === "LIVE_EXECUTION_CANCELLED")) {
      const before = getCharacterTaskById(taskId);
      const shouldNotify = before?.notified !== true;
      const updated = commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        status: "CANCELLED",
        jobId: status.job_id,
        error: null,
        currentPhase: null,
        pollError: null,
        saveError: null,
        finishedAt: now,
        notified: shouldNotify ? true : current.notified === true,
        failedStage: null,
        resumeAvailable: false,
        resumeStage: null,
      }, now));
      resolveCharacterWaiters(taskId, {
        taskId,
        status: "CANCELLED",
        result: null,
        error: {
          code: "LIVE_EXECUTION_CANCELLED",
          message: "角色生成任务已取消。",
          stage: "live_execution",
          retryable: false,
          details: {},
          audit: null,
        },
        savedRecord: null,
        proposalId: null,
        saveState: "not_required",
        saveError: "",
      });
      if (updated && shouldNotify) pushToast(taskToast(updated));
      return "CANCELLED";
    }
    const error: ApiErrorBody = status.error
      ? {
        ...status.error,
        details: status.error.details && typeof status.error.details === "object" ? status.error.details : {},
        audit: status.error.audit ?? null,
      }
      : {
        code: "LIVE_EXECUTION_FAILED",
        message: "角色生成失败。",
        stage: "live_execution",
        retryable: true,
        details: {},
        audit: null,
      };
    const before = getCharacterTaskById(taskId);
    const shouldNotify = before?.notified !== true;
    const updated = commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
      status: "FAILED",
      jobId: status.job_id,
      error,
      currentPhase: null,
      pollError: null,
      finishedAt: now,
      notified: shouldNotify ? true : current.notified === true,
      failedStage: status.failed_stage ?? current.failedStage ?? null,
      resumeAvailable: status.resume_available === true,
      resumeStage: status.resume_stage ?? null,
      failover: status.failover ?? null,
      fallbackConfirmationRequired: status.fallback_confirmation_required === true,
    }, now));
    resolveCharacterWaiters(taskId, {
      taskId,
      status: "FAILED",
      result: null,
      error,
      savedRecord: null,
      proposalId: null,
      saveState: "not_required",
      saveError: "",
    });
    if (updated && shouldNotify) pushToast(taskToast(updated));
    return "FAILED";
  }, [
    autoSaveCharacterProposal,
    commitCharacterTask,
    finishCharacterWithoutResult,
    getCharacterTaskById,
    pushToast,
    resolveCharacterWaiters,
  ]);

  const pollCharacterTaskRef = useRef<(taskId: string) => Promise<void>>(async () => undefined);

  const scheduleCharacterPoll = useCallback((taskId: string, delayMs: number) => {
    if (!mountedRef.current) return;
    const existing = characterPollTimersRef.current.get(taskId);
    if (existing !== undefined) window.clearTimeout(existing);
    const timer = window.setTimeout(() => {
      characterPollTimersRef.current.delete(taskId);
      void pollCharacterTaskRef.current(taskId);
    }, Math.max(0, delayMs));
    characterPollTimersRef.current.set(taskId, timer);
  }, []);

  const pollCharacterTask = useCallback(async (taskId: string) => {
    if (!mountedRef.current || characterPollInFlightRef.current.has(taskId)) return;
    const task = getCharacterTaskById(taskId);
    if (!task) return;
    const unknownSubmission = task.status === "SUBMITTING"
      || (task.status === "INTERRUPTED_UNKNOWN" && !task.jobId && task.error?.code === "NETWORK_ERROR");
    const queryId = task.jobId ?? (unknownSubmission ? task.requestId : null);
    if (!queryId) return;
    const needsResultRecovery = task.status === "SUCCEEDED"
      && (task.saveState === "saving" || task.saveState === "failed")
      && !characterRawResultsRef.current.has(taskId)
      && !task.proposalId;
    const shouldQuery = task.status === "PENDING"
      || task.status === "RUNNING"
      || (unknownSubmission && !task.jobId)
      || needsResultRecovery;
    if (!shouldQuery) return;
    characterPollInFlightRef.current.add(taskId);
    try {
      const status = await apiClient.getCharacterLiveJob(queryId);
      if (!mountedRef.current) return;
      const current = getCharacterTaskById(taskId);
      if (!current) return;
      if (current.jobId !== status.job_id) {
        commitCharacterTask(taskId, (item) => updateCharacterTask(item, {jobId: status.job_id}));
      }
      characterPollBackoffRef.current.delete(taskId);
      const mapped = applyCharacterJobStatus(taskId, status);
      if (mapped === "PENDING" || mapped === "RUNNING") {
        const previousDelay = characterPollDelayRef.current.get(taskId) ?? 1200;
        const nextDelay = Math.min(4000, Math.round(previousDelay * 1.5));
        characterPollDelayRef.current.set(taskId, nextDelay);
        scheduleCharacterPoll(taskId, previousDelay);
      } else {
        characterPollDelayRef.current.delete(taskId);
      }
    } catch (caught) {
      if (!mountedRef.current) return;
      const current = getCharacterTaskById(taskId);
      if (!current) return;
      const apiError = caught instanceof ApiClientError ? caught : null;
      if (apiError?.statusCode === 404) {
        if (needsResultRecovery || (current.status === "SUCCEEDED" && current.saveState !== "saved")) {
          const error: ApiErrorBody = {
            code: "LIVE_JOB_RESULT_EXPIRED",
            message: "生成结果已不可恢复：任务不在后端内存中（可能服务已重启或已过期）；系统没有自动重试生成。",
            stage: "live_execution",
            retryable: false,
            details: {},
            audit: null,
          };
          const before = getCharacterTaskById(taskId);
          const shouldNotify = before?.notified !== true;
          const updated = commitCharacterTask(taskId, (item) => updateCharacterTask(item, {
            status: "EXPIRED",
            error,
            saveState: "failed",
            saveError: error.message,
            currentPhase: null,
            pollError: null,
            finishedAt: Date.now(),
            notified: shouldNotify ? true : item.notified === true,
          }));
          if (updated) {
            resolveCharacterWaiters(taskId, {
              taskId,
              status: "EXPIRED",
              result: characterRawResultsRef.current.get(taskId) ?? null,
              error,
              savedRecord: null,
              proposalId: updated.proposalId ?? null,
              saveState: updated.saveState,
              saveError: updated.saveError ?? "",
            });
            if (shouldNotify) pushToast(taskToast(updated));
          }
        } else {
          const unknownSubmission = current.status === "SUBMITTING"
            || (current.status === "INTERRUPTED_UNKNOWN" && current.error?.code === "NETWORK_ERROR");
          const message = unknownSubmission
            ? "提交受理状态未知：未找到已受理任务；系统没有自动重试提交。"
            : "生成任务已不在后端内存中（可能服务已重启或结果已过期）；系统没有自动重试生成。";
          const error: ApiErrorBody = {
            code: unknownSubmission ? "LIVE_JOB_SUBMISSION_UNKNOWN" : "LIVE_JOB_NOT_FOUND",
            message,
            stage: "live_execution",
            retryable: false,
            details: {},
            audit: null,
          };
          const before = getCharacterTaskById(taskId);
          const shouldNotify = before?.notified !== true;
          const updated = commitCharacterTask(taskId, (item) => updateCharacterTask(item, {
            status: "INTERRUPTED_UNKNOWN",
            error,
            currentPhase: null,
            pollError: null,
            finishedAt: Date.now(),
            notified: shouldNotify ? true : item.notified === true,
          }));
          if (updated) {
            resolveCharacterWaiters(taskId, {
              taskId,
              status: "INTERRUPTED_UNKNOWN",
              result: null,
              error,
              savedRecord: null,
              proposalId: updated.proposalId ?? null,
              saveState: updated.saveState,
              saveError: "",
            });
            if (shouldNotify) pushToast(taskToast(updated));
          }
        }
        characterPollDelayRef.current.delete(taskId);
        characterPollBackoffRef.current.delete(taskId);
        return;
      }
      if (apiError && apiError.statusCode >= 400 && apiError.statusCode < 500) {
        const error = errorBodyFromUnknown(caught);
        finishCharacterWithoutResult(taskId, "FAILED", error);
        characterPollDelayRef.current.delete(taskId);
        characterPollBackoffRef.current.delete(taskId);
        return;
      }
      const backoff = characterPollBackoffRef.current.get(taskId) ?? 1000;
      commitCharacterTask(taskId, (item) => updateCharacterTask(item, {
        pollError: "任务状态暂时无法查询，正在重试；任务跟踪与恢复记录已保留。",
      }));
      characterPollBackoffRef.current.set(taskId, Math.min(8000, Math.round(backoff * 1.6)));
      scheduleCharacterPoll(taskId, backoff);
    } finally {
      characterPollInFlightRef.current.delete(taskId);
    }
  }, [
    applyCharacterJobStatus,
    commitCharacterTask,
    finishCharacterWithoutResult,
    getCharacterTaskById,
    pushToast,
    resolveCharacterWaiters,
    scheduleCharacterPoll,
  ]);
  pollCharacterTaskRef.current = pollCharacterTask;

  const submitCharacterGeneration = useCallback(async (
    params: CharacterGenerationSubmitParams,
  ): Promise<{taskId: string}> => {
    const requestId = params.payload.request_id ?? newGenerationRequestId("character_studio");
    const payload = {...params.payload, request_id: requestId};
    const taskId = characterTaskId("character_generation", requestId);
    if (getTaskById(taskId)) {
      return {taskId};
    }
    const now = Date.now();
    const initial: CharacterGenerationTask = {
      taskId,
      kind: "character_generation",
      requestId,
      jobId: null,
      status: "SUBMITTING",
      saveState: "not_required",
      saveAttempted: false,
      createdAt: now,
      updatedAt: now,
      startedAt: now,
      currentPhase: null,
      proposalId: null,
      proposalName: null,
      source: params.source ?? "studio_new",
      notified: false,
    };
    commitTasks((current) => upsertTask(current, initial));
    characterPollDelayRef.current.set(taskId, 1200);
    try {
      const accepted: LiveJobAccepted = await apiClient.createCharacterLiveJob(payload);
      if (!mountedRef.current) return {taskId};
      commitCharacterTask(taskId, (task) => updateCharacterTask(task, {
        jobId: accepted.job_id,
        status: accepted.status === "PENDING" ? "PENDING" : "RUNNING",
        pollError: null,
      }));
      characterPollDelayRef.current.set(taskId, Math.max(250, Math.min(4000, accepted.poll_after_ms || 1200)));
      scheduleCharacterPoll(taskId, 0);
      return {taskId};
    } catch (caught) {
      if (!mountedRef.current) throw caught;
      const error = taskErrorFromClientError(caught, "角色生成提交失败。");
      const unknown = !(caught instanceof ApiClientError) || caught.statusCode === 0;
      const status: CharacterGenerationTaskStatus = unknown ? "INTERRUPTED_UNKNOWN" : "FAILED";
      const shouldNotify = getCharacterTaskById(taskId)?.notified !== true;
      const updated = commitCharacterTask(taskId, (task) => updateCharacterTask(task, {
        status,
        error,
        pollError: unknown ? "提交受理状态未知；未自动重试，正在尝试仅查询确认是否已受理。" : null,
        currentPhase: null,
        finishedAt: unknown ? null : Date.now(),
        notified: unknown ? task.notified === true : shouldNotify ? true : task.notified === true,
      }));
      if (updated && !unknown) {
        resolveCharacterWaiters(taskId, {
          taskId,
          status: "FAILED",
          result: null,
          error,
          savedRecord: null,
          proposalId: null,
          saveState: "not_required",
          saveError: "",
        });
        if (shouldNotify) pushToast(taskToast(updated));
      } else if (unknown) {
        // Query the backend by the deterministic client request/job identity only.
        // Never automatically retry the POST after an unknown acceptance outcome.
        characterPollDelayRef.current.delete(taskId);
        scheduleCharacterPoll(taskId, 800);
      }
      throw caught;
    }
  }, [
    commitCharacterTask,
    commitTasks,
    getCharacterTaskById,
    getTaskById,
    pushToast,
    resolveCharacterWaiters,
    scheduleCharacterPoll,
  ]);

  const submitCharacterEditSuggestion = useCallback(async (
    params: CharacterEditSuggestionSubmitParams,
  ): Promise<{taskId: string}> => {
    const requestId = params.payload.request_id ?? newGenerationRequestId("character_edit");
    const payload = {...params.payload, request_id: requestId};
    const taskId = characterTaskId("character_edit_suggestion", requestId);
    if (getTaskById(taskId)) return {taskId};
    const now = Date.now();
    const initial: CharacterGenerationTask = {
      taskId,
      kind: "character_edit_suggestion",
      requestId,
      jobId: null,
      status: "SUBMITTING",
      saveState: "not_required",
      saveAttempted: false,
      createdAt: now,
      updatedAt: now,
      startedAt: now,
      currentPhase: null,
      proposalId: null,
      proposalName: null,
      targetProposalId: params.proposalId,
      targetCharacterId: params.targetCharacterId ?? null,
      source: "studio_edit",
      notified: false,
    };
    commitTasks((current) => upsertTask(current, initial));
    characterPollDelayRef.current.set(taskId, 1200);
    try {
      const accepted = await apiClient.createCharacterEditSuggestionLiveJob(params.proposalId, payload);
      if (!mountedRef.current) return {taskId};
      commitCharacterTask(taskId, (task) => updateCharacterTask(task, {
        jobId: accepted.job_id,
        status: accepted.status === "PENDING" ? "PENDING" : "RUNNING",
        pollError: null,
      }));
      characterPollDelayRef.current.set(taskId, Math.max(250, Math.min(4000, accepted.poll_after_ms || 1200)));
      scheduleCharacterPoll(taskId, 0);
      return {taskId};
    } catch (caught) {
      if (!mountedRef.current) throw caught;
      const error = taskErrorFromClientError(caught, "已有角色修改提交失败。");
      const unknown = !(caught instanceof ApiClientError) || caught.statusCode === 0;
      const status: CharacterGenerationTaskStatus = unknown ? "INTERRUPTED_UNKNOWN" : "FAILED";
      const shouldNotify = getCharacterTaskById(taskId)?.notified !== true;
      const updated = commitCharacterTask(taskId, (task) => updateCharacterTask(task, {
        status,
        error,
        pollError: unknown ? "提交受理状态未知；未自动重试，正在尝试仅查询确认是否已受理。" : null,
        currentPhase: null,
        finishedAt: unknown ? null : Date.now(),
        notified: unknown ? task.notified === true : shouldNotify ? true : task.notified === true,
      }));
      if (updated && !unknown) {
        resolveCharacterWaiters(taskId, {
          taskId,
          status: "FAILED",
          result: null,
          error,
          savedRecord: null,
          proposalId: null,
          saveState: "not_required",
          saveError: "",
        });
        if (shouldNotify) pushToast(taskToast(updated));
      } else if (unknown) {
        characterPollDelayRef.current.delete(taskId);
        scheduleCharacterPoll(taskId, 800);
      }
      throw caught;
    }
  }, [
    commitCharacterTask,
    commitTasks,
    getCharacterTaskById,
    getTaskById,
    pushToast,
    resolveCharacterWaiters,
    scheduleCharacterPoll,
  ]);

  const retryTaskProposalSave = useCallback(async (taskId: string): Promise<boolean> => {
    const task = getCharacterTaskById(taskId);
    if (!task || !canRetryCharacterSave(task)) return false;
    let result = characterRawResultsRef.current.get(taskId);
    if (!result && task.jobId) {
      try {
        const status = await apiClient.getCharacterLiveJob(task.jobId);
        if (status.status === "SUCCEEDED" && status.result) {
          result = status.result;
          if (isCharacterProposalResponse(status.result)) {
            characterRawResultsRef.current.set(taskId, status.result);
          } else if (isSavedProposalRecord(status.result)) {
            characterRawResultsRef.current.set(taskId, status.result);
          }
        }
      } catch {
        // The retry below reports the persisted failure when no result is available.
      }
    }
    if (!isCharacterProposalResponse(result)) return false;
    return autoSaveCharacterProposal(taskId, result, {forceToast: true});
  }, [autoSaveCharacterProposal, getCharacterTaskById]);

  const resumeCharacterTask = useCallback(async (taskId: string): Promise<boolean> => {
    const task = getCharacterTaskById(taskId);
    if (!task || !canResumeCharacterTask(task) || !task.jobId) return false;
    commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
      pollError: "正在从失败阶段继续；系统只恢复未完成阶段，不会重复调用已完成阶段。",
    }));
    try {
      const accepted = await apiClient.resumeCharacterLiveJob(task.jobId);
      if (!mountedRef.current) return false;
      commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        jobId: accepted.job_id,
        status: accepted.status === "PENDING" ? "PENDING" : "RUNNING",
        error: null,
        currentPhase: null,
        pollError: null,
        finishedAt: null,
        saveState: "not_required",
        saveAttempted: false,
        saveError: null,
        failedStage: null,
        resumeAvailable: false,
        resumeStage: null,
        notified: false,
      }));
      characterPollDelayRef.current.set(taskId, Math.max(250, Math.min(4000, accepted.poll_after_ms || 1200)));
      scheduleCharacterPoll(taskId, 0);
      return true;
    } catch (caught) {
      if (!mountedRef.current) return false;
      const error = taskErrorFromClientError(caught, "从失败阶段继续失败。");
      commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        error,
        pollError: "从失败阶段继续失败；检查点可能已过期、输入或配置已变化。",
        resumeAvailable: caught instanceof ApiClientError && caught.statusCode === 409
          ? false
          : current.resumeAvailable,
      }));
      return false;
    }
  }, [
    commitCharacterTask,
    getCharacterTaskById,
    scheduleCharacterPoll,
  ]);

  const confirmCharacterFallback = useCallback(async (taskId: string): Promise<boolean> => {
    const task = getCharacterTaskById(taskId);
    if (!task || !canConfirmCharacterFallback(task) || !task.jobId) return false;
    commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
      pollError: "正在切换至备用模型继续未完成阶段。",
    }));
    try {
      const accepted = await apiClient.confirmCharacterFallback(task.jobId);
      if (!mountedRef.current) return false;
      commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        jobId: accepted.job_id,
        status: accepted.status === "PENDING" ? "PENDING" : "RUNNING",
        error: null,
        currentPhase: null,
        pollError: null,
        finishedAt: null,
        saveState: "not_required",
        saveAttempted: false,
        saveError: null,
        failedStage: null,
        resumeAvailable: false,
        resumeStage: null,
        fallbackConfirmationRequired: false,
        failover: current.failover
          ? {...current.failover, state: "RETRYING", confirmation_required: false}
          : current.failover ?? null,
        notified: false,
      }));
      characterPollDelayRef.current.set(taskId, Math.max(250, Math.min(4000, accepted.poll_after_ms || 1200)));
      scheduleCharacterPoll(taskId, 0);
      return true;
    } catch (caught) {
      if (!mountedRef.current) return false;
      const error = taskErrorFromClientError(caught, "使用备用模型继续失败。");
      commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        error,
        pollError: "使用备用模型继续失败；确认记录可能已过期或模型配置已变化。",
        fallbackConfirmationRequired: caught instanceof ApiClientError && caught.statusCode === 409
          ? false
          : current.fallbackConfirmationRequired,
      }));
      return false;
    }
  }, [
    commitCharacterTask,
    getCharacterTaskById,
    scheduleCharacterPoll,
  ]);

  const dismissCharacterFallback = useCallback(async (taskId: string): Promise<boolean> => {
    const task = getCharacterTaskById(taskId);
    if (!task || !task.jobId) return false;
    try {
      const updated = await apiClient.dismissCharacterFallback(task.jobId);
      if (!mountedRef.current) return false;
      commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        failover: updated.failover ?? current.failover ?? null,
        fallbackConfirmationRequired: false,
        pollError: null,
      }));
      return true;
    } catch (caught) {
      commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        pollError: `取消失败：${caught instanceof ApiClientError ? caught.message : "请稍后重试。"}`,
      }));
      return false;
    }
  }, [commitCharacterTask, getCharacterTaskById]);

  const cancelCharacterTask = useCallback(async (taskId: string): Promise<boolean> => {
    const task = getCharacterTaskById(taskId);
    if (!task || !task.jobId) return false;
    try {
      const updated = await apiClient.cancelCharacterLiveJob(task.jobId);
      applyCharacterJobStatus(taskId, updated);
      if (updated.status === "PENDING" || updated.status === "RUNNING") {
        scheduleCharacterPoll(taskId, 500);
      }
      return true;
    } catch (caught) {
      commitCharacterTask(taskId, (current) => updateCharacterTask(current, {
        pollError: `取消请求未完成：${caught instanceof ApiClientError ? caught.message : "请稍后重试。"}`,
      }));
      return false;
    }
  }, [applyCharacterJobStatus, commitCharacterTask, getCharacterTaskById, scheduleCharacterPoll]);

  const notifySkillListeners = useCallback((runId: string, run: CombatDesignerGenerationRun) => {
    const listeners = skillListenersRef.current.get(runId);
    if (!listeners) return;
    for (const listener of [...listeners]) {
      try {
        listener(run);
      } catch {
        // Page subscriptions must never break background task polling.
      }
    }
  }, []);

  const resolveSkillWaiters = useCallback((runId: string, run: CombatDesignerGenerationRun | null) => {
    const waiters = skillWaitersRef.current.get(runId);
    skillWaitersRef.current.delete(runId);
    if (waiters) {
      for (const resolve of waiters) resolve(run);
    }
  }, []);

  const subscribeSkillRun = useCallback((runId: string, listener: (run: CombatDesignerGenerationRun) => void) => {
    const set = skillListenersRef.current.get(runId) ?? new Set<(run: CombatDesignerGenerationRun) => void>();
    set.add(listener);
    skillListenersRef.current.set(runId, set);
    const current = skillRunsRef.current.get(runId);
    if (current) {
      try {
        listener(current);
      } catch {
        // Ignore a page listener failure during subscription replay.
      }
    }
    return () => {
      const existing = skillListenersRef.current.get(runId);
      if (!existing) return;
      existing.delete(listener);
      if (existing.size === 0) skillListenersRef.current.delete(runId);
    };
  }, []);

  const waitForSkillRun = useCallback((
    runId: string,
    onUpdate?: (run: CombatDesignerGenerationRun) => void,
  ): Promise<CombatDesignerGenerationRun | null> => {
    const task = getSkillTaskByRunId(runId);
    const current = skillRunsRef.current.get(runId) ?? task?.run ?? null;
    if (current) onUpdate?.(current);
    if (task && isTerminalSkillStatus(task.status) && task.run && current && task.pollConfirmed !== false) {
      return Promise.resolve(current);
    }
    const unsubscribe = onUpdate ? subscribeSkillRun(runId, onUpdate) : () => undefined;
    return new Promise((resolve) => {
      const waiters = skillWaitersRef.current.get(runId) ?? new Set<(run: CombatDesignerGenerationRun | null) => void>();
      waiters.add((run) => {
        unsubscribe();
        resolve(run);
      });
      skillWaitersRef.current.set(runId, waiters);
    });
  }, [getSkillTaskByRunId, subscribeSkillRun]);

  const applySkillRunUpdate = useCallback((
    run: CombatDesignerGenerationRun,
    options: {confirmed?: boolean; meta?: SkillTaskMeta} = {},
  ) => {
    const confirmed = options.confirmed !== false;
    const existing = getSkillTaskByRunId(run.run_id);
    const now = Date.now();
    const mapped = skillStatusFromRun(run);
    const terminal = isTerminalSkillStatus(mapped);
    if (!existing) {
      const createdAt = parseRunCreatedAt(run.created_at) ?? now;
      const task: SkillGenerationTask = {
        taskId: skillTaskId(run.run_id),
        kind: "skill_generation",
        runId: run.run_id,
        clientRequestId: options.meta?.source === "submitted" ? run.run_id : null,
        characterId: options.meta?.characterId ?? run.character_id,
        characterLabel: options.meta?.characterLabel ?? null,
        status: mapped,
        ...skillRunTaskDetails(run),
        generationContract: run.generation_contract ?? null,
        generationMode: run.generation_mode ?? null,
        createdAt,
        updatedAt: now,
        startedAt: createdAt,
        finishedAt: terminal ? terminalRunTimestamp(run, createdAt, now) : null,
        cancelRequested: run.cancel_requested === true,
        resumeAvailable: run.resume_available === true,
        pollError: null,
        source: options.meta?.source ?? "restored",
        notified: terminal,
        pollConfirmed: confirmed,
        run,
      };
      commitTasks((current) => upsertTask(current, task));
    } else {
      const wasActive = existing.status === "SUBMITTING"
        || existing.status === "PENDING"
        || existing.status === "RUNNING"
        || existing.status === "UNKNOWN"
        || existing.pollConfirmed !== true;
      const shouldNotify = terminal && wasActive && existing.notified !== true && !needsSkillFailureRefresh(existing);
      const resumed = !terminal && isTerminalSkillStatus(existing.status);
      const updated = commitSkillTask(existing.taskId, (task) => updateSkillTask(task, {
        runId: run.run_id,
        characterId: run.character_id || task.characterId || null,
        characterLabel: options.meta?.characterLabel ?? task.characterLabel ?? null,
        status: mapped,
        ...skillRunTaskDetails(run),
        generationContract: run.generation_contract ?? null,
        generationMode: run.generation_mode ?? null,
        cancelRequested: run.cancel_requested === true,
        resumeAvailable: run.resume_available === true,
        pollError: null,
        startedAt: task.startedAt ?? parseRunCreatedAt(run.created_at) ?? task.createdAt,
        finishedAt: terminal
          ? (task.finishedAt ?? terminalRunTimestamp(run, task.createdAt, now))
          : null,
        notified: shouldNotify ? true : resumed ? false : task.notified === true,
        source: options.meta?.source ?? task.source,
        pollConfirmed: confirmed || task.pollConfirmed === true,
        run,
      }, now));
      if (updated && shouldNotify) pushToast(taskToast(updated));
    }
    skillRunsRef.current.set(run.run_id, run);
    notifySkillListeners(run.run_id, run);
    if (terminal && confirmed) {
      resolveSkillWaiters(run.run_id, run);
    }
  }, [commitSkillTask, commitTasks, getSkillTaskByRunId, notifySkillListeners, pushToast, resolveSkillWaiters]);

  const pollSkillTaskRef = useRef<(runId: string) => Promise<void>>(async () => undefined);

  const scheduleSkillPoll = useCallback((runId: string, delayMs: number) => {
    if (!mountedRef.current) return;
    const existing = skillPollTimersRef.current.get(runId);
    if (existing !== undefined) window.clearTimeout(existing);
    const timer = window.setTimeout(() => {
      skillPollTimersRef.current.delete(runId);
      void pollSkillTaskRef.current(runId);
    }, Math.max(0, delayMs));
    skillPollTimersRef.current.set(runId, timer);
  }, []);

  const pollSkillTask = useCallback(async (runId: string) => {
    if (!mountedRef.current || skillPollInFlightRef.current.has(runId)) return;
    const task = getSkillTaskByRunId(runId);
    if (!task) return;
    if (isTerminalSkillStatus(task.status) && task.pollConfirmed === true) {
      return;
    }
    skillPollInFlightRef.current.add(runId);
    try {
      const run = await apiClient.getCombatSkillKitGenerationRun(runId);
      if (!mountedRef.current) return;
      // Do not recreate a cleared history item or overwrite a manual resume
      // while a one-off legacy diagnostic refresh was in flight.
      if (needsSkillFailureRefresh(task) && getSkillTaskByRunId(runId) !== task) return;
      // Update the task identity if the backend mapped the stable client id to
      // a different run_id (older/mock server contract).
      if (run.run_id !== runId) {
        const oldTask = getSkillTaskByRunId(runId);
        if (oldTask) {
          const newTask: SkillGenerationTask = {
            ...oldTask,
            taskId: skillTaskId(run.run_id),
            runId: run.run_id,
            run,
          };
          commitTasks((current) => upsertTask(current.filter((item) => item.taskId !== oldTask.taskId), newTask));
          skillPollDelayRef.current.delete(runId);
          skillPollInFlightRef.current.delete(runId);
          scheduleSkillPoll(run.run_id, 0);
          return;
        }
      }
      skillPollBackoffRef.current.delete(runId);
      applySkillRunUpdate(run, {confirmed: true});
      if (!isTerminalSkillStatus(skillStatusFromRun(run))) {
        const previousDelay = skillPollDelayRef.current.get(runId) ?? 900;
        const nextDelay = Math.min(4000, Math.round(previousDelay * 1.5));
        skillPollDelayRef.current.set(runId, nextDelay);
        scheduleSkillPoll(runId, previousDelay);
      } else {
        skillPollDelayRef.current.delete(runId);
      }
    } catch (caught) {
      if (!mountedRef.current) return;
      const taskNow = getSkillTaskByRunId(runId);
      if (!taskNow) return;
      if (needsSkillFailureRefresh(taskNow)) {
        // A failed metadata refresh cannot turn a known failure into an
        // interruption or start a new polling loop.
        commitSkillTask(taskNow.taskId, (task) => updateSkillTask(task, {
          pollError: "历史任务诊断暂时无法读取，原有失败记录已保留。",
        }));
        return;
      }
      const apiError = caught instanceof ApiClientError ? caught : null;
      if (apiError?.statusCode === 404) {
        const message = taskNow.status === "SUBMITTING" || taskNow.status === "UNKNOWN"
          ? "提交受理状态未知或任务记录不可读取；系统没有自动重试生成。"
          : "任务记录不存在或已过期；系统没有自动重试生成，也没有自动发起续跑。";
        const updated = commitSkillTask(taskNow.taskId, (task) => updateSkillTask(task, {
          status: "INTERRUPTED_UNKNOWN",
          pollError: null,
          errorMessage: message,
          finishedAt: Date.now(),
          notified: true,
          pollConfirmed: true,
        }));
        if (updated) pushToast(taskToast(updated));
        resolveSkillWaiters(runId, skillRunsRef.current.get(runId) ?? null);
        skillPollDelayRef.current.delete(runId);
        skillPollBackoffRef.current.delete(runId);
        return;
      }
      if (apiError && apiError.statusCode >= 400 && apiError.statusCode < 500) {
        const message = `任务状态读取失败：${apiError.message}`;
        const updated = commitSkillTask(taskNow.taskId, (task) => updateSkillTask(task, {
          status: "INTERRUPTED_UNKNOWN",
          pollError: null,
          errorMessage: message,
          finishedAt: Date.now(),
          notified: true,
          pollConfirmed: true,
        }));
        if (updated) pushToast(taskToast(updated));
        resolveSkillWaiters(runId, skillRunsRef.current.get(runId) ?? null);
        skillPollDelayRef.current.delete(runId);
        skillPollBackoffRef.current.delete(runId);
        return;
      }
      // Temporary network / server error: retain run_id and recovery record.
      commitSkillTask(taskNow.taskId, (task) => updateSkillTask(task, {
        pollError: "任务状态暂时无法查询，正在重试；run_id 与恢复记录已保留，没有重复提交生成。",
      }));
      const backoff = skillPollBackoffRef.current.get(runId) ?? 1000;
      skillPollBackoffRef.current.set(runId, Math.min(8000, Math.round(backoff * 1.6)));
      scheduleSkillPoll(runId, backoff);
    } finally {
      skillPollInFlightRef.current.delete(runId);
    }
  }, [applySkillRunUpdate, commitSkillTask, commitTasks, getSkillTaskByRunId, pushToast, resolveSkillWaiters, scheduleSkillPoll]);
  pollSkillTaskRef.current = pollSkillTask;

  const trackSkillRun = useCallback((
    run: CombatDesignerGenerationRun,
    meta?: SkillTaskMeta,
    options: {confirmed?: boolean} = {},
  ) => {
    const confirmed = options.confirmed === true;
    const existing = getSkillTaskByRunId(run.run_id);
    if (!existing) {
      const now = Date.now();
      const createdAt = parseRunCreatedAt(run.created_at) ?? now;
      const mapped = skillStatusFromRun(run);
      const terminal = isTerminalSkillStatus(mapped);
      const task: SkillGenerationTask = {
        taskId: skillTaskId(run.run_id),
        kind: "skill_generation",
        runId: run.run_id,
        clientRequestId: meta?.source === "submitted" ? run.run_id : null,
        characterId: meta?.characterId ?? run.character_id,
        characterLabel: meta?.characterLabel ?? null,
        status: mapped,
        ...skillRunTaskDetails(run),
        generationContract: run.generation_contract ?? null,
        generationMode: run.generation_mode ?? null,
        createdAt,
        updatedAt: now,
        startedAt: createdAt,
        finishedAt: terminal ? terminalRunTimestamp(run, createdAt, now) : null,
        cancelRequested: run.cancel_requested === true,
        resumeAvailable: run.resume_available === true,
        pollError: null,
        source: meta?.source ?? "submitted",
        notified: terminal && confirmed,
        pollConfirmed: confirmed,
        run,
      };
      commitTasks((current) => upsertTask(current, task));
    } else {
      const mapped = skillStatusFromRun(run);
      const resumed = !isTerminalSkillStatus(mapped) && isTerminalSkillStatus(existing.status);
      commitSkillTask(existing.taskId, (task) => updateSkillTask(task, {
        characterId: meta?.characterId ?? task.characterId ?? run.character_id,
        characterLabel: meta?.characterLabel ?? task.characterLabel ?? null,
        status: mapped,
        ...skillRunTaskDetails(run),
        generationContract: run.generation_contract ?? null,
        generationMode: run.generation_mode ?? null,
        cancelRequested: run.cancel_requested === true,
        resumeAvailable: run.resume_available === true,
        finishedAt: isTerminalSkillStatus(mapped)
          ? task.finishedAt ?? terminalRunTimestamp(run, task.createdAt, Date.now())
          : null,
        notified: resumed ? false : task.notified === true,
        source: meta?.source ?? task.source,
        pollConfirmed: confirmed,
        run,
      }));
    }
    skillRunsRef.current.set(run.run_id, run);
    notifySkillListeners(run.run_id, run);
    if (!confirmed) {
      skillPollDelayRef.current.set(run.run_id, 900);
      scheduleSkillPoll(run.run_id, 0);
    }
  }, [commitSkillTask, commitTasks, getSkillTaskByRunId, notifySkillListeners, scheduleSkillPoll]);

  const submitSkillRun = useCallback(async (
    request: Parameters<typeof apiClient.startCombatSkillKitGeneration>[0],
    meta?: SkillTaskMeta,
  ): Promise<CombatDesignerGenerationRun> => {
    const clientRequestId = request.client_request_id ?? generateSkillClientRequestId();
    const placeholderTaskId = skillTaskId(clientRequestId);
    const now = Date.now();
    const placeholder: SkillGenerationTask = {
      taskId: placeholderTaskId,
      kind: "skill_generation",
      runId: clientRequestId,
      clientRequestId,
      draftId: request.authoring_draft_id ?? null,
      characterId: meta?.characterId ?? request.character_id,
      characterLabel: meta?.characterLabel ?? null,
      status: "SUBMITTING",
      currentStage: null,
      generationContract: request.generation_contract ?? null,
      generationMode: request.generation_mode ?? null,
      createdAt: now,
      updatedAt: now,
      startedAt: now,
      finishedAt: null,
      cancelRequested: false,
      resumeAvailable: false,
      pollError: null,
      errorMessage: null,
      source: meta?.source ?? "submitted",
      notified: false,
      pollConfirmed: false,
      run: null,
    };
    commitTasks((current) => upsertTask(current, placeholder));
    skillPlaceholderTasksRef.current.set(placeholderTaskId, clientRequestId);
    try {
      const accepted = await apiClient.startCombatSkillKitGeneration({
        ...request,
        client_request_id: clientRequestId,
      });
      if (!mountedRef.current) return accepted;
      // Replace the placeholder with the accepted Run identity. Older servers
      // may not reuse client_request_id as run_id, so migrate cleanly.
      const newTaskId = skillTaskId(accepted.run_id);
      const createdAt = parseRunCreatedAt(accepted.created_at) ?? now;
      const task: SkillGenerationTask = {
        taskId: newTaskId,
        kind: "skill_generation",
        runId: accepted.run_id,
        clientRequestId,
        characterId: meta?.characterId ?? accepted.character_id,
        characterLabel: meta?.characterLabel ?? null,
        status: skillStatusFromRun(accepted),
        ...skillRunTaskDetails(accepted),
        generationContract: accepted.generation_contract ?? null,
        generationMode: accepted.generation_mode ?? null,
        createdAt,
        updatedAt: Date.now(),
        startedAt: createdAt,
        finishedAt: null,
        cancelRequested: accepted.cancel_requested === true,
        resumeAvailable: accepted.resume_available === true,
        pollError: null,
        source: meta?.source ?? "submitted",
        notified: false,
        pollConfirmed: false,
        run: accepted,
      };
      commitTasks((current) => upsertTask(
        current.filter((item) => item.taskId !== placeholderTaskId),
        task,
      ));
      skillPlaceholderTasksRef.current.delete(placeholderTaskId);
      skillRunsRef.current.set(accepted.run_id, accepted);
      notifySkillListeners(accepted.run_id, accepted);
      skillPollDelayRef.current.set(accepted.run_id, 900);
      scheduleSkillPoll(accepted.run_id, 0);
      return accepted;
    } catch (caught) {
      if (!mountedRef.current) throw caught;
      const error = taskErrorFromClientError(caught, "技能生成提交失败。");
      const unknown = !(caught instanceof ApiClientError) || caught.statusCode === 0;
      const status: SkillGenerationTaskStatus = unknown ? "UNKNOWN" : "FAILED";
      const updated = commitSkillTask(placeholderTaskId, (task) => updateSkillTask(task, {
        status,
        errorMessage: error.message,
        pollError: unknown ? "提交受理状态未知；系统没有自动重试提交，仅查询确认是否已受理。" : null,
        finishedAt: unknown ? null : Date.now(),
        notified: unknown ? task.notified === true : true,
      }));
      if (updated && !unknown) pushToast(taskToast(updated));
      if (unknown) {
        // Only query the deterministic client_request_id/run id; never re-POST.
        skillPollDelayRef.current.set(clientRequestId, 1200);
        scheduleSkillPoll(clientRequestId, 800);
      }
      throw caught;
    }
  }, [commitSkillTask, commitTasks, notifySkillListeners, pushToast, scheduleSkillPoll]);

  const ensureSkillRun = useCallback((runId: string, meta?: SkillTaskMeta) => {
    const existing = getSkillTaskByRunId(runId);
    if (!existing) {
      const now = Date.now();
      const task: SkillGenerationTask = {
        taskId: skillTaskId(runId),
        kind: "skill_generation",
        runId,
        clientRequestId: null,
        characterId: meta?.characterId ?? null,
        characterLabel: meta?.characterLabel ?? null,
        status: "UNKNOWN",
        currentStage: null,
        generationContract: null,
        generationMode: null,
        createdAt: now,
        updatedAt: now,
        startedAt: now,
        finishedAt: null,
        cancelRequested: false,
        resumeAvailable: false,
        pollError: null,
        errorMessage: null,
        source: meta?.source ?? "restored",
        notified: false,
        pollConfirmed: false,
        run: null,
      };
      commitTasks((current) => upsertTask(current, task));
    } else if (meta?.characterLabel || meta?.characterId) {
      commitSkillTask(existing.taskId, (task) => updateSkillTask(task, {
        characterId: task.characterId ?? meta.characterId ?? null,
        characterLabel: task.characterLabel ?? meta.characterLabel ?? null,
      }));
    }
    const current = getSkillTaskByRunId(runId);
    if (current
      && (current.status === "UNKNOWN" || current.status === "PENDING" || current.status === "RUNNING" || current.status === "SUBMITTING")
      && !skillPollInFlightRef.current.has(runId)
      && !skillPollTimersRef.current.has(runId)) {
      skillPollDelayRef.current.set(runId, 900);
      scheduleSkillPoll(runId, 0);
    }
  }, [commitSkillTask, commitTasks, getSkillTaskByRunId, scheduleSkillPoll]);

  const updateTrackedSkillRun = useCallback((run: CombatDesignerGenerationRun, meta?: SkillTaskMeta) => {
    if (!getSkillTaskByRunId(run.run_id)) return;
    applySkillRunUpdate(run, {confirmed: true, meta});
  }, [applySkillRunUpdate, getSkillTaskByRunId]);

  const cancelSkillRun = useCallback(async (runId: string): Promise<CombatDesignerGenerationRun | null> => {
    try {
      const updated = await apiClient.cancelCombatSkillKitGenerationRun(runId);
      applySkillRunUpdate(updated, {confirmed: true});
      if (!isTerminalSkillStatus(skillStatusFromRun(updated))) {
        scheduleSkillPoll(runId, 800);
      }
      return updated;
    } catch (caught) {
      const task = getSkillTaskByRunId(runId);
      if (task) {
        commitSkillTask(task.taskId, (item) => updateSkillTask(item, {
          pollError: `取消请求未完成：${caught instanceof ApiClientError ? caught.message : "请稍后重试。"}`,
        }));
      }
      throw caught;
    }
  }, [applySkillRunUpdate, commitSkillTask, getSkillTaskByRunId, scheduleSkillPoll]);

  const cancelTask = useCallback(async (taskId: string): Promise<boolean> => {
    const task = getTaskById(taskId);
    if (!task) return false;
    if (task.kind === "skill_generation") {
      if (task.status !== "PENDING" && task.status !== "RUNNING") return false;
      try {
        await cancelSkillRun(task.runId);
        return true;
      } catch {
        return false;
      }
    }
    return cancelCharacterTask(taskId);
  }, [cancelCharacterTask, cancelSkillRun, getTaskById]);

  const removeTask = useCallback((taskId: string) => {
    const task = getTaskById(taskId);
    if (!task || (task.kind !== "skill_generation" && task.status === "SUCCEEDED" && task.saveState === "saving")) return;
    if (task.kind !== "skill_generation" && (task.status === "PENDING" || task.status === "RUNNING" || task.status === "SUBMITTING")) return;
    if (task.kind === "skill_generation" && (task.status === "PENDING" || task.status === "RUNNING" || task.status === "SUBMITTING")) return;
    const timer = task.kind === "skill_generation"
      ? skillPollTimersRef.current.get(task.runId)
      : characterPollTimersRef.current.get(taskId);
    if (timer !== undefined) window.clearTimeout(timer);
    if (task.kind === "skill_generation") {
      skillPollTimersRef.current.delete(task.runId);
      skillPollDelayRef.current.delete(task.runId);
      skillPollBackoffRef.current.delete(task.runId);
    } else {
      characterPollTimersRef.current.delete(taskId);
      characterPollDelayRef.current.delete(taskId);
      characterPollBackoffRef.current.delete(taskId);
      characterRawResultsRef.current.delete(taskId);
      characterResultsRef.current.delete(taskId);
    }
    commitTasks((current) => current.filter((item) => item.taskId !== taskId));
    setToasts((current) => current.filter((toast) => toast.taskId !== taskId));
  }, [commitTasks, getTaskById]);

  const clearFinishedTasks = useCallback(() => {
    const removable = tasksRef.current.filter((task) => {
      if (task.kind === "skill_generation") {
        return isTerminalSkillStatus(task.status);
      }
      return isTerminalCharacterStatus(task.status)
        && !(task.status === "SUCCEEDED" && task.saveState === "saving");
    });
    if (removable.length === 0) return;
    const removableIds = new Set(removable.map((task) => task.taskId));
    for (const task of removable) {
      if (task.kind === "skill_generation") {
        const timer = skillPollTimersRef.current.get(task.runId);
        if (timer !== undefined) window.clearTimeout(timer);
        skillPollTimersRef.current.delete(task.runId);
        skillPollTimersRef.current.delete(task.taskId);
      } else {
        const timer = characterPollTimersRef.current.get(task.taskId);
        if (timer !== undefined) window.clearTimeout(timer);
        characterPollTimersRef.current.delete(task.taskId);
        characterRawResultsRef.current.delete(task.taskId);
        characterResultsRef.current.delete(task.taskId);
      }
    }
    commitTasks((current) => current.filter((task) => !removableIds.has(task.taskId)));
    setToasts((current) => current.filter((toast) => !removableIds.has(toast.taskId)));
  }, [commitTasks]);

  useEffect(() => {
    mountedRef.current = true;
    let stored: GenerationTask[] = [];
    try {
      stored = parseStoredGenerationTasks(window.localStorage.getItem(GENERATION_TASKS_STORAGE_KEY));
    } catch {
      stored = [];
    }
    if (stored.length > 0) {
      tasksRef.current = stored;
      setTasks(stored);
      for (const task of stored) {
        if (task.kind === "skill_generation") {
          if (task.status === "SUBMITTING" || task.status === "PENDING" || task.status === "RUNNING" || task.status === "UNKNOWN"
            || needsSkillFailureRefresh(task)) {
            skillPollDelayRef.current.set(task.runId, 900);
            scheduleSkillPoll(task.runId, 0);
          }
        } else {
          const active = task.status === "PENDING" || task.status === "RUNNING";
          const unknownSubmission = task.status === "SUBMITTING" && !task.jobId;
          const unknownNetworkSubmission = task.status === "INTERRUPTED_UNKNOWN"
            && !task.jobId
            && task.error?.code === "NETWORK_ERROR";
          const needsSaveRecovery = task.status === "SUCCEEDED"
            && (task.saveState === "saving" || task.saveState === "failed")
            && !task.proposalId
            && Boolean(task.jobId);
          if ((active && task.jobId) || unknownSubmission || unknownNetworkSubmission || needsSaveRecovery) {
            characterPollDelayRef.current.set(task.taskId, 1200);
            scheduleCharacterPoll(task.taskId, 0);
          }
        }
      }
    }
    const characterTimers = characterPollTimersRef.current;
    const skillTimers = skillPollTimersRef.current;
    return () => {
      mountedRef.current = false;
      for (const timer of characterTimers.values()) window.clearTimeout(timer);
      for (const timer of skillTimers.values()) window.clearTimeout(timer);
      characterTimers.clear();
      skillTimers.clear();
    };
  }, [scheduleCharacterPoll, scheduleSkillPoll]);

  const getSkillTaskByTaskId = useCallback((taskId: string): SkillGenerationTask | null => {
    const task = getTaskById(taskId);
    return task && task.kind === "skill_generation" ? task : null;
  }, [getTaskById]);

  const getLatestSkillTaskForCharacter = useCallback((characterId: string): SkillGenerationTask | null => {
    const match = tasksRef.current.find((task) =>
      task.kind === "skill_generation"
      && task.characterId === characterId
      && !isTerminalSkillStatus(task.status));
    return match && match.kind === "skill_generation" ? match : null;
  }, []);

  const getSkillRun = useCallback((runId: string) => skillRunsRef.current.get(runId) ?? null, []);

  const value = useMemo<GenerationTaskContextValue>(() => ({
    tasks,
    toasts,
    submitCharacterGeneration,
    submitCharacterEditSuggestion,
    waitForCharacterTask,
    retryTaskProposalSave,
    resumeCharacterTask,
    confirmCharacterFallback,
    dismissCharacterFallback,
    getCharacterTaskResult,
    submitSkillRun,
    trackSkillRun,
    ensureSkillRun,
    getSkillTask: getSkillTaskByRunId,
    getSkillTaskByTaskId,
    getLatestSkillTaskForCharacter,
    getSkillRun,
    subscribeSkillRun,
    waitForSkillRun,
    cancelSkillRun,
    updateTrackedSkillRun,
    cancelTask,
    removeTask,
    clearFinishedTasks,
    dismissToast,
  }), [
    cancelSkillRun,
    cancelTask,
    clearFinishedTasks,
    dismissToast,
    ensureSkillRun,
    getCharacterTaskResult,
    getLatestSkillTaskForCharacter,
    getSkillRun,
    getSkillTaskByRunId,
    getSkillTaskByTaskId,
    removeTask,
    resumeCharacterTask,
    confirmCharacterFallback,
    dismissCharacterFallback,
    retryTaskProposalSave,
    submitCharacterEditSuggestion,
    submitCharacterGeneration,
    submitSkillRun,
    subscribeSkillRun,
    tasks,
    toasts,
    trackSkillRun,
    updateTrackedSkillRun,
    waitForCharacterTask,
    waitForSkillRun,
  ]);

  return (
    <GenerationTaskContext.Provider value={value}>
      {children}
    </GenerationTaskContext.Provider>
  );
}

export function useGenerationTasks(): GenerationTaskContextValue {
  const value = useContext(GenerationTaskContext);
  if (!value) {
    throw new Error("useGenerationTasks must be used inside GenerationTaskProvider");
  }
  return value;
}
