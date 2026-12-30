"use client";

import {Suspense, useCallback, useEffect, useMemo, useRef, useState} from "react";
import {useSearchParams} from "next/navigation";
import Link from "next/link";

import {apiClient, ApiClientError} from "../../lib/api/client";
import {useAIReviewNavigation} from "../../lib/use-ai-review-navigation";
import {useUnsavedNavigation} from "../../lib/use-unsaved-navigation";
import type {CanonEntityDetailResponse, CanonEntitySummary, CharacterDraftProposal, CharacterDraftProposalValidationResponse, CharacterGenerationApiResponse, CharacterGenerationProposalResponse, CharacterGenerationRequest, CharacterGenerationResponse, CharacterPlan, CharacterProposalReviewState, CharacterSkillAssociation, CharacterValidationResponse, ConceptCandidate, LiveJobStatusResponse, LLMProviderSettingsResponse, SavedCharacter, SavedCharacterDraftProposalRecord, SavedCharacterDraftProposalSummary, SavedCharacterHistorySummary} from "../../lib/api/types";
import {AgentInspector} from "../../features/character-studio/components/AgentInspector";
import {CharacterAIAssistant} from "../../features/character-studio/components/CharacterAIAssistant";
import {CharacterEditProposalReview} from "../../features/character-studio/components/CharacterEditProposalReview";
import {isCharacterGenerationProposalResponse, isCompletedCharacterGenerationResponse} from "../../features/character-studio/components/CharacterDraftProposalWorkspace";
import {buildDirectionReexpandRequest, conceptBatchKey, resolveDirectionSwitchTarget, upsertDirectionSnapshot, type ConceptDirectionCache} from "../../features/character-studio/concept-direction-state";
import {CharacterProfileCanvas, type CharacterProfileSection} from "../../features/character-studio/components/CharacterProfileCanvas";
import {CharacterRoleSidebar, type CharacterSidebarView} from "../../features/character-studio/components/CharacterRoleSidebar";
import {CharacterWorkspace, type SaveState, type StudioTab} from "../../features/character-studio/components/CharacterWorkspace";
import {PDFExportDialog} from "../../features/pdf-export/PDFExportDialog";
import {applyDraftEdit, buildValidationRequest, cloneDraft, collectValidationTargets, isDraftDirty, validationStateAfterEdit, type DraftEdit, type ValidationState} from "../../features/character-studio/studio-state";
import {acceptSuggestionField, createExistingCharacterEditProposal, rejectSuggestionField, type ExistingCharacterAiField} from "../../features/character-studio/edit-proposals";
import {useGenerationTasks} from "../../features/generation-tasks/GenerationTaskProvider";
import {isSavedProposalRecord, taskPhaseText, type CharacterGenerationTask, type CharacterTaskResult} from "../../features/generation-tasks/generation-task-state";
import {
  canReattachTaskToNewCharacterCanvas,
  displayStatusForCharacterTask,
  findActiveCharacterGenerationTask,
  isActiveCharacterGenerationTask,
} from "../../features/character-studio/active-generation-task";

const EXAMPLE_BRIEF = `设计一名公共安全协作体系所属的新角色。

要求：
- 女性
- 25 岁左右
- 性格冷静但并不冷漠
- 战斗偏向辅助控制
- 不允许新增组织
- 与现有世界观保持一致`;

type RequestState = "idle" | "loading" | "success" | "error";
type ExecutionMode = "offline" | "live";
type WorkbenchMode = "new_character" | "existing_character";

const NEW_CHARACTER_BRIEF_KEY = "character-studio:new-character-brief";
const CHARACTER_EXECUTION_MODE_KEY = "character-studio:execution-mode";

function editBriefKey(characterId: string) {
  return `character-studio:edit-brief:${characterId}`;
}

function readComposerInput(key: string): string | null {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    console.warn("角色设计台无法读取当前标签页保留的输入。");
    return null;
  }
}

function rememberComposerInput(key: string, value: string) {
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    console.warn("角色设计台无法在当前标签页保留输入。", key);
  }
}

function requestFromBrief(brief: string): CharacterGenerationRequest {
  const trimmedBrief = brief.trim();
  return {
    brief: trimmedBrief,
    hard_constraints: [],
    soft_preferences: [],
    forbidden_elements: [],
    desired_connections: [],
    request_id: `character_studio_${crypto.randomUUID()}`,
    combat_role_profile: trimmedBrief === EXAMPLE_BRIEF.trim()
      ? {primary_role: "support", secondary_roles: ["control"]}
      : null,
  };
}

function frontendError(message: string): ApiClientError {
  return new ApiClientError({
    error: {code: "FRONTEND_ERROR", message, stage: "frontend", retryable: false, details: {}, audit: null},
  }, 0);
}

function generatedOutcomeError(outcome: CharacterTaskResult, fallbackMessage = "角色生成任务失败。"): ApiClientError {
  const error = outcome.error ?? {
    code: "LIVE_EXECUTION_FAILED",
    message: fallbackMessage,
    stage: "live_execution",
    retryable: false,
    details: {},
    audit: null,
  };
  const statusLabel = error.status_code == null ? "任务执行失败" : `任务错误状态 ${error.status_code}`;
  return new ApiClientError({error}, 0, statusLabel);
}

function ensureRequestId(request: CharacterGenerationRequest, prefix: string): CharacterGenerationRequest {
  if (request.request_id) return request;
  return {
    ...request,
    request_id: `${prefix}_${crypto.randomUUID().replaceAll("-", "")}`.slice(0, 128),
  };
}

function profileSectionForEditField(field: string): CharacterProfileSection {
  if (field === "relationship_ideas" || field === "life.social_connections") return "relationships";
  if (field === "background" || field.startsWith("narrative.") || field.startsWith("life.")) return "background";
  if (field === "knowledge_scope" || field.startsWith("agent_profile.")) return "voice";
  if (field.startsWith("personality.")) return "personality";
  if (
    field.startsWith("ability.")
    || field === "character_hook.memorable_contrast"
    || field === "social_identity.professional_reputation"
  ) return "other";
  return "overview";
}

export default function StudioPage() {
  return <Suspense fallback={<p role="status">正在打开角色设计工作台…</p>}><StudioRoute /></Suspense>;
}

function StudioRoute() {
  const searchParams = useSearchParams();
  const workTarget = [searchParams.get("proposal"), searchParams.get("character"), searchParams.get("canon_character")];
  const [sidebarView, setSidebarView] = useState<CharacterSidebarView>("ALL");
  const [characterQuery, setCharacterQuery] = useState("");
  // Moving between a saved work and the main route starts a separate workspace.
  return <StudioWorkspace key={JSON.stringify(workTarget)} opensExistingWork={workTarget.some(Boolean)}
    sidebarView={sidebarView} setSidebarView={setSidebarView}
    characterQuery={characterQuery} setCharacterQuery={setCharacterQuery} />;
}

function StudioWorkspace({opensExistingWork, sidebarView, setSidebarView, characterQuery, setCharacterQuery}: {
  opensExistingWork: boolean;
  sidebarView: CharacterSidebarView;
  setSidebarView: (view: CharacterSidebarView) => void;
  characterQuery: string;
  setCharacterQuery: (query: string) => void;
}) {
  const generationTasks = useGenerationTasks();
  const {
    submitCharacterGeneration,
    submitCharacterEditSuggestion,
    waitForCharacterTask,
  } = generationTasks;
  const [activeLiveTaskId, setActiveLiveTaskId] = useState<string | null>(null);
  const [inLinkedWork, setInLinkedWork] = useState(opensExistingWork);
  const [brief, setBrief] = useState("");
  const [requestState, setRequestState] = useState<RequestState>("idle");
  const [executionMode, setExecutionMode] = useState<ExecutionMode>("offline");
  const [liveJobStatus, setLiveJobStatus] = useState<LiveJobStatusResponse["status"] | null>(null);
  const [liveJobCurrentPhase, setLiveJobCurrentPhase] = useState<string | null>(null);
  const [result, setResult] = useState<CharacterGenerationResponse | null>(null);
  const [proposalResult, setProposalResult] = useState<CharacterGenerationProposalResponse | null>(null);
  const [directionCache, setDirectionCache] = useState<ConceptDirectionCache>({});
  const [reexpandingConceptId, setReexpandingConceptId] = useState<string | null>(null);
  const [reexpandError, setReexpandError] = useState<string | null>(null);
  const [proposalDraft, setProposalDraft] = useState<CharacterDraftProposal | null>(null);
  const [proposalValidation, setProposalValidation] = useState<CharacterDraftProposalValidationResponse | null>(null);
  const [proposalValidationPending, setProposalValidationPending] = useState(false);
  const [proposalValidationError, setProposalValidationError] = useState<string | null>(null);
  const [savedProposals, setSavedProposals] = useState<SavedCharacterDraftProposalSummary[]>([]);
  const [savedProposalsLoading, setSavedProposalsLoading] = useState(true);
  const [savedProposalListError, setSavedProposalListError] = useState<string | null>(null);
  const [activeSavedProposal, setActiveSavedProposal] = useState<SavedCharacterDraftProposalRecord | null>(null);
  const [canonCharacters, setCanonCharacters] = useState<CanonEntitySummary[]>([]);
  const [canonLoading, setCanonLoading] = useState(true);
  const [canonError, setCanonError] = useState<string | null>(null);
  const [canonicalCharacter, setCanonicalCharacter] = useState<CanonEntityDetailResponse | null>(null);
  const [workbenchMode, setWorkbenchMode] = useState<WorkbenchMode>("new_character");
  const [profileSection, setProfileSection] = useState<CharacterProfileSection>("overview");
  const [proposalEditing, setProposalEditing] = useState(false);
  const [reviewingEditProposalId, setReviewingEditProposalId] = useState<string | null>(null);
  const [assistantError, setAssistantError] = useState<string | null>(null);
  const [assistantErrorDetails, setAssistantErrorDetails] = useState<{
    failureCategory: string;
    fieldPaths: string[];
  } | null>(null);
  const [assistantFields, setAssistantFields] = useState<ExistingCharacterAiField[]>(["personality", "design_pitch"]);
  const [namingIntent, setNamingIntent] = useState<"REDESIGN" | "POLISH">("REDESIGN");
  const [assistantOpen, setAssistantOpen] = useState(true);
  const [pdfExportOpen, setPdfExportOpen] = useState(false);
  const [proposalSavePending, setProposalSavePending] = useState(false);
  const [proposalSaveError, setProposalSaveError] = useState<string | null>(null);
  const [formalUpdatePending, setFormalUpdatePending] = useState(false);
  const [formalUpdateError, setFormalUpdateError] = useState<string | null>(null);
  const [proposalOpenPending, setProposalOpenPending] = useState(false);
  const [proposalPickerId, setProposalPickerId] = useState("");
  const [generatedDraft, setGeneratedDraft] = useState<CharacterGenerationResponse["draft"] | null>(null);
  const [savedDraft, setSavedDraft] = useState<CharacterGenerationResponse["draft"] | null>(null);
  const [editedDraft, setEditedDraft] = useState<CharacterGenerationResponse["draft"] | null>(null);
  const [isEditing, setIsEditing] = useState(false);
  const [error, setError] = useState<ApiClientError | null>(null);
  const [healthMessage, setHealthMessage] = useState<string | null>(null);
  const [llmProviderSettings, setLlmProviderSettings] = useState<LLMProviderSettingsResponse | null>(null);
  const [llmProviderSettingsError, setLlmProviderSettingsError] = useState<string | null>(null);
  const [healthState, setHealthState] = useState<
    "loading" | "ready" | "backend_unreachable" | "backend_not_ready" | "database_unreadable" | "api_error"
  >("loading");
  const [activeTab, setActiveTab] = useState<StudioTab>("character");
  const [validationState, setValidationState] = useState<ValidationState>("idle");
  const [validationResult, setValidationResult] = useState<CharacterValidationResponse | null>(null);
  const [validationError, setValidationError] = useState<ApiClientError | null>(null);
  const [validationStale, setValidationStale] = useState(false);
  const [regenerateConfirm, setRegenerateConfirm] = useState(false);
  const [exitConfirm, setExitConfirm] = useState(false);
  const [attachedSkills, setAttachedSkills] = useState<CharacterSkillAssociation[]>([]);
  const [persistedIdentity, setPersistedIdentity] = useState<{characterId: string; currentRevisionId: string; currentKitAssignmentId: string | null} | null>(null);
  const [workspaceRequest, setWorkspaceRequest] = useState<CharacterGenerationRequest | null>(null);
  const [workspacePlan, setWorkspacePlan] = useState<CharacterPlan | null>(null);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [saveError, setSaveError] = useState<string | null>(null);
  const [history, setHistory] = useState<SavedCharacterHistorySummary[]>([]);
  const validationRequestRef = useRef(0);
  const openGenerationRef = useRef(0);
  const generationRef = useRef(0);
  const mountedRef = useRef(true);
  const proposalOpenRef = useRef(0);
  const openedUrlWork = useRef(false);
  const savedProposalsRequest = useRef(0);
  const proposalDraftRef = useRef(proposalDraft);
  const reattachedWatchersRef = useRef(new Set<string>());
  const focusBriefOnAssistantOpen = useRef(false);
  const assistantBrief = useRef<HTMLTextAreaElement | null>(null);

  const attachAssistantBrief = useCallback((input: HTMLTextAreaElement | null) => {
    assistantBrief.current = input;
    if (!input || !focusBriefOnAssistantOpen.current) return;
    focusBriefOnAssistantOpen.current = false;
    input.focus({preventScroll: true});
    input.scrollIntoView({block: "center"});
  }, []);

  const openAssistantBrief = useCallback(() => {
    if (assistantBrief.current) {
      assistantBrief.current.focus({preventScroll: true});
      assistantBrief.current.scrollIntoView({block: "center"});
    } else {
      focusBriefOnAssistantOpen.current = true;
      setAssistantOpen(true);
    }
  }, []);

  function focusRolePicker() {
    const search = document.getElementById("character-role-search");
    setSidebarView("ALL");
    search?.focus({preventScroll: true});
    search?.scrollIntoView({block: "nearest"});
  }

  useEffect(() => {
    const mode = readComposerInput(CHARACTER_EXECUTION_MODE_KEY);
    const savedBrief = opensExistingWork ? null : readComposerInput(NEW_CHARACTER_BRIEF_KEY);
    queueMicrotask(() => {
      if (mode === "live" || mode === "offline") setExecutionMode(mode);
      if (savedBrief !== null) setBrief(savedBrief);
      if (!opensExistingWork && window.history.state?.focusNewComposer) {
        window.history.replaceState(null, "", window.location.href);
        openAssistantBrief();
      }
    });
  }, [openAssistantBrief, opensExistingWork]);

  function changeAssistantBrief(value: string) {
    setBrief(value);
    if (workbenchMode === "existing_character" && currentCharacterId) {
      rememberComposerInput(editBriefKey(currentCharacterId), value);
    } else if (opensExistingWork && activeSavedProposal) {
      rememberComposerInput(`character-studio:proposal-brief:${activeSavedProposal.proposal_id}`, value);
    } else if (!opensExistingWork) {
      rememberComposerInput(NEW_CHARACTER_BRIEF_KEY, value);
    }
  }

  function changeExecutionMode(value: ExecutionMode) {
    setExecutionMode(value);
    rememberComposerInput(CHARACTER_EXECUTION_MODE_KEY, value);
  }

  useEffect(() => {
    proposalDraftRef.current = proposalDraft;
  }, [proposalDraft]);

  const currentDraft = editedDraft ?? generatedDraft ?? result?.draft ?? null;
  const explicitLiveTask: CharacterGenerationTask | null = activeLiveTaskId
    ? generationTasks.tasks.find(
      (task): task is CharacterGenerationTask => task.taskId === activeLiveTaskId && task.kind !== "skill_generation",
    ) ?? null
    : null;
  const backgroundCharacterTask = useMemo(
    () => findActiveCharacterGenerationTask(generationTasks.tasks),
    [generationTasks.tasks],
  );
  const canReattachCanvas = canReattachTaskToNewCharacterCanvas({
    workbenchMode,
    hasProposalDraft: proposalDraft !== null,
    hasCanonicalCharacter: canonicalCharacter !== null,
    hasCurrentDraft: currentDraft !== null,
    proposalOpenPending,
    hasUrlTarget: inLinkedWork,
    requestState,
  });
  const reattachedLiveTask = !explicitLiveTask && canReattachCanvas ? backgroundCharacterTask : null;
  const activeLiveTask = explicitLiveTask ?? reattachedLiveTask;
  const liveJobStatusForDisplay = displayStatusForCharacterTask(activeLiveTask, liveJobStatus);
  const liveJobPhaseForDisplay = activeLiveTask
    ? (activeLiveTask.status === "SUCCEEDED" && activeLiveTask.saveState === "saving"
      ? (activeLiveTask.currentPhase ?? "response_mapping")
      : activeLiveTask.currentPhase ?? null)
    : liveJobCurrentPhase;
  const liveJobStartedAtForDisplay = activeLiveTask
    ? (activeLiveTask.startedAt ?? activeLiveTask.createdAt)
    : null;
  const isReattachedLoading = Boolean(reattachedLiveTask && isActiveCharacterGenerationTask(reattachedLiveTask));
  const isReattachedSwitching = Boolean(reattachedLiveTask && reattachedLiveTask.source === "studio_direction");
  const showingMainCanvasActivity = Boolean(
    workbenchMode === "new_character"
    && !proposalDraft
    && !canonicalCharacter
    && !currentDraft
    && (liveJobStatusForDisplay === "PENDING" || liveJobStatusForDisplay === "RUNNING"),
  );
  const showBackgroundTaskBanner = Boolean(
    backgroundCharacterTask
    && activeLiveTask?.taskId !== backgroundCharacterTask.taskId
    && !showingMainCanvasActivity,
  );
  const reattachedTaskId = isReattachedLoading && reattachedLiveTask ? reattachedLiveTask.taskId : null;
  const isDirty = isDraftDirty(savedDraft ?? generatedDraft, editedDraft);
  const confirmLegacyDeparture = useCallback(() => (
    !isDirty || window.confirm("当前角色有未保存的修改。放弃这些修改并继续吗？")
  ), [isDirty]);
  const proposalDirty = proposalDraft !== null
    && (activeSavedProposal === null
      || JSON.stringify(proposalDraft) !== JSON.stringify(activeSavedProposal.proposal));
  const sourceStale = Boolean(
    proposalDraft?.mode === "EXISTING_CHARACTER_EDIT"
    && canonicalCharacter
    && proposalDraft.edit_context?.source_fingerprint !== canonicalCharacter.source_fingerprint,
  );
  const currentCharacterId = canonicalCharacter?.entity_id
    ?? proposalDraft?.edit_context?.target_character_id
    ?? null;
  const reviewNavigation = useAIReviewNavigation(currentCharacterId ?? "new-character");
  const proposalReviewState: CharacterProposalReviewState = activeSavedProposal?.review_state
    ?? proposalDraft?.review_status
    ?? "REVIEW_REQUIRED";
  const validationTargets = useMemo(() => {
    return collectValidationTargets(validationResult?.validators ?? []);
  }, [validationResult]);

  const loadHealth = useCallback(async () => {
    setHealthState("loading");
    setHealthMessage(null);
    try {
      const response = await apiClient.getReadiness();
      if (response.ready) {
        setHealthState("ready");
      } else if (!response.database_readable) {
        setHealthState("database_unreadable");
        setHealthMessage(
          `后端已连接，但数据库当前不可读。${response.diagnostic_id ? `诊断编号：${response.diagnostic_id}` : "请检查数据库权限或占用情况。"}`,
        );
      } else {
        setHealthState("backend_not_ready");
        setHealthMessage("后端已连接，但数据库结构与当前服务不兼容；启动器不会自动迁移数据库。请检查服务日志。");
      }
    } catch (caught) {
      if (caught instanceof ApiClientError && caught.statusCode === 0) {
        setHealthState("backend_unreachable");
        setHealthMessage("浏览器无法连接本地 Studio 后端。请确认后端服务仍在运行。");
        return;
      }
      try {
        await apiClient.getHealth();
        setHealthState("api_error");
        const status = caught instanceof ApiClientError ? ` HTTP ${caught.statusCode}` : "";
        setHealthMessage(`后端仍可访问，但就绪检查接口失败。${status} 请检查前后端版本或服务日志。`);
      } catch {
        setHealthState("backend_unreachable");
        setHealthMessage("Studio 后端没有响应。请确认服务进程仍在运行并检查启动日志。");
      }
    }
  }, []);

  const refreshSavedProposals = useCallback(async (showLoading = false) => {
    const request = ++savedProposalsRequest.current;
    if (showLoading) setSavedProposalsLoading(true);
    try {
      const response = await apiClient.listSavedCharacterProposals();
      if (!mountedRef.current || request !== savedProposalsRequest.current) return;
      setSavedProposals(response.proposals);
      setSavedProposalListError(null);
    } catch (caught) {
      if (!mountedRef.current || request !== savedProposalsRequest.current) return;
      setSavedProposalListError(
        caught instanceof ApiClientError
          ? caught.message
          : "无法读取已保存的角色提案。",
      );
    } finally {
      if (mountedRef.current && request === savedProposalsRequest.current) setSavedProposalsLoading(false);
    }
  }, []);

  const loadCanonCharacters = useCallback(async () => {
    setCanonLoading(true);
    try {
      const response = await apiClient.listCanonEntities({type: "character"});
      if (!mountedRef.current) return;
      setCanonCharacters(response.entities.filter((item) => item.entity_type === "character"));
      setCanonError(null);
    } catch (caught) {
      if (!mountedRef.current) return;
      setCanonError(caught instanceof ApiClientError ? caught.message : "无法读取正式角色列表。");
    } finally {
      if (mountedRef.current) setCanonLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    queueMicrotask(() => {
      if (!active) return;
      void loadHealth();
      void refreshSavedProposals();
      void loadCanonCharacters();
    });
    return () => { active = false; };
  }, [loadHealth, refreshSavedProposals, loadCanonCharacters]);

  useEffect(() => {
    let active = true;
    apiClient.getLLMProviderSettings().then(
      (response) => {
        if (active) {
          setLlmProviderSettings(response);
          setLlmProviderSettingsError(null);
        }
      },
      () => {
        if (active) {
          setLlmProviderSettings(null);
          setLlmProviderSettingsError("读取模型配置失败");
        }
      },
    );
    return () => { active = false; };
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      // Leaving the page only stops this component's subscriptions. Accepted
      // background generation tasks continue in the global task provider.
      mountedRef.current = false;
      generationRef.current += 1;
    };
  }, []);

  const startEdit = useCallback(() => {
    if (editedDraft) {
      setIsEditing(true);
      setActiveTab("character");
      setExitConfirm(false);
    }
  }, [editedDraft]);

  const editDraft = useCallback((edit: DraftEdit) => {
    validationRequestRef.current += 1;
    setEditedDraft((current) => current ? applyDraftEdit(current, edit) : current);
    const nextValidationState = validationStateAfterEdit(validationState);
    setValidationStale(nextValidationState === "stale");
    setValidationState(nextValidationState);
    setValidationResult(null);
    setValidationError(null);
  }, [validationState]);

  const discardChanges = useCallback(() => {
    const baseline = savedDraft ?? generatedDraft;
    if (!baseline) {
      return;
    }
    validationRequestRef.current += 1;
    setEditedDraft(cloneDraft(baseline));
    setValidationState("idle");
    setValidationResult(null);
    setValidationError(null);
    setValidationStale(false);
  }, [generatedDraft, savedDraft]);

  const exitEdit = useCallback(() => {
    if (isDirty) {
      setExitConfirm(true);
      return;
    }
    setIsEditing(false);
  }, [isDirty]);

  const confirmExit = useCallback(() => {
    discardChanges();
    setIsEditing(false);
    setExitConfirm(false);
  }, [discardChanges]);

  const validate = useCallback(async () => {
    if (!workspaceRequest || !editedDraft || !isDirty || validationState === "validating") {
      return;
    }
    const requestToken = ++validationRequestRef.current;
    const draftToValidate = cloneDraft(editedDraft);
    setValidationState("validating");
    setValidationError(null);
    setValidationResult(null);
    setValidationStale(false);
    try {
      const response = await apiClient.validateCharacter(buildValidationRequest(workspaceRequest, draftToValidate));
      if (validationRequestRef.current !== requestToken) {
        return;
      }
      setValidationResult(response);
      setValidationState(response.status);
    } catch (caught) {
      if (validationRequestRef.current !== requestToken) {
        return;
      }
      const safeError = caught instanceof ApiClientError ? caught : frontendError("编辑后的角色方案无法完成检查。");
      setValidationError(safeError);
      setValidationState("error");
    }
  }, [editedDraft, isDirty, validationState, workspaceRequest]);

  const syncSavedProposal = useCallback((record: SavedCharacterDraftProposalRecord, restoreBrief = false) => {
    setActiveSavedProposal(record);
    setProposalPickerId(record.proposal_id);
    setProposalResult(record.generation);
    proposalDraftRef.current = record.proposal;
    setProposalDraft(record.proposal);
    setProposalValidation(record.validation);
    setWorkspaceRequest(record.generation ? structuredClone(record.generation.request) : null);
    setWorkspacePlan(record.generation?.plan ? structuredClone(record.generation.plan) : null);
    if (restoreBrief) {
      const target = record.proposal.edit_context?.target_character_id;
      const storageKey = target ? editBriefKey(target) : `character-studio:proposal-brief:${record.proposal_id}`;
      setBrief(readComposerInput(storageKey) ?? (target ? "" : record.generation?.request.brief ?? ""));
    }
    setWorkbenchMode(record.proposal.mode === "EXISTING_CHARACTER_EDIT" ? "existing_character" : "new_character");
    setProposalEditing(record.proposal.mode === "EXISTING_CHARACTER_EDIT");
    setRequestState("success");
    setError(null);
    setResult(null);
    setGeneratedDraft(null);
    setSavedDraft(null);
    setEditedDraft(null);
    setProposalValidationError(null);
    const selectedConceptId = record.generation?.concept_selection?.selected_concept_id;
    if (record.proposal.mode === "NEW_CHARACTER" && selectedConceptId && record.generation) {
      setDirectionCache((cache) => upsertDirectionSnapshot(cache, selectedConceptId, {
        generation: record.generation!,
        proposal: record.proposal,
        record,
        validation: record.validation,
      }));
    }
    void refreshSavedProposals();
  }, [refreshSavedProposals]);

  const persistProposal = useCallback(async (
    targetProposal = proposalDraft,
    targetRecord = activeSavedProposal,
    targetGeneration = proposalResult,
  ): Promise<SavedCharacterDraftProposalRecord | null> => {
    if (!targetProposal || proposalSavePending) {
      return null;
    }
    if (targetProposal.mode === "NEW_CHARACTER" && !targetGeneration) {
      return null;
    }
    if (targetRecord && JSON.stringify(targetProposal) === JSON.stringify(targetRecord.proposal)) {
      return targetRecord;
    }
    setProposalSavePending(true);
    setProposalSaveError(null);
    try {
      const record = targetRecord
        ? await apiClient.updateSavedCharacterProposal(targetRecord.proposal_id, {
          schema_version: "web-character-draft-proposal-save/0.1",
          expected_revision: targetRecord.revision,
          proposal: targetProposal,
        })
        : await apiClient.createSavedCharacterProposal(
          targetProposal.mode === "EXISTING_CHARACTER_EDIT"
            ? {schema_version: "web-character-draft-proposal-save/0.1", proposal: targetProposal}
            : {
              schema_version: "web-character-draft-proposal-save/0.1",
              generation: targetGeneration as CharacterGenerationProposalResponse,
              proposal: targetProposal,
            },
        );
      syncSavedProposal(record);
      return record;
    } catch (caught) {
      setProposalSaveError(
        caught instanceof ApiClientError
          ? caught.message
          : "角色提案保存失败。",
      );
      return null;
    } finally {
      setProposalSavePending(false);
    }
  }, [activeSavedProposal, proposalDraft, proposalResult, proposalSavePending, syncSavedProposal]);

  const generate = useCallback(async (selectedConceptSeed?: ConceptCandidate) => {
    if (workbenchMode !== "new_character" || (!selectedConceptSeed && !brief.trim()) || requestState === "loading" || reexpandingConceptId) {
      return;
    }
    if (selectedConceptSeed && proposalResult && proposalDraft) {
      setReexpandingConceptId(selectedConceptSeed.concept_id);
      setReexpandError(null);
      let record = activeSavedProposal;
      if (!record || proposalDirty) {
        record = await persistProposal(proposalDraftRef.current, record, proposalResult);
        if (!record) {
          setReexpandError("当前提案自动保存失败，请检查后重试。");
          setReexpandingConceptId(null);
          return;
        }
      }
      const currentId = proposalResult.concept_selection?.selected_concept_id;
      let cache = directionCache;
      if (currentId) cache = upsertDirectionSnapshot(cache, currentId, {generation: proposalResult, proposal: record.proposal, record, validation: record.validation});
      setDirectionCache(cache);
      const target = resolveDirectionSwitchTarget(
        cache,
        proposalResult,
        record.sibling_proposals_by_concept_id,
        selectedConceptSeed.concept_id,
      );
      if (target.kind === "memory") {
        const cached = target.snapshot;
        setProposalResult(cached.generation);
        proposalDraftRef.current = cached.proposal;
        setProposalDraft(cached.proposal);
        setActiveSavedProposal(cached.record);
        setProposalPickerId(cached.record?.proposal_id ?? "");
        setProposalValidation(cached.validation);
        setWorkspaceRequest(structuredClone(cached.generation.request));
        setWorkspacePlan(cached.generation.plan ? structuredClone(cached.generation.plan) : null);
        setLiveJobStatus(null);
        setLiveJobCurrentPhase(null);
        setReexpandingConceptId(null);
        return;
      }
      if (target.kind === "saved_proposal") {
        const openToken = ++proposalOpenRef.current;
        try {
          const savedSibling = await apiClient.openSavedCharacterProposal(target.proposalId);
          if (openToken !== proposalOpenRef.current) return;
          if (
            savedSibling.proposal.mode !== "NEW_CHARACTER"
            || !savedSibling.generation
            || conceptBatchKey(savedSibling.generation) !== conceptBatchKey(proposalResult)
            || savedSibling.generation.concept_selection?.selected_concept_id !== selectedConceptSeed.concept_id
          ) {
            throw new Error("已保存的方向提案与所选方向不匹配。");
          }
          syncSavedProposal(savedSibling);
          setLiveJobStatus(null);
          setLiveJobCurrentPhase(null);
          setActiveTab("character");
        } catch (caught) {
          if (openToken !== proposalOpenRef.current) return;
          const safeError = caught instanceof ApiClientError
            ? caught.message
            : caught instanceof Error ? caught.message : "已展开方向无法恢复。";
          setReexpandError(safeError);
        } finally {
          setReexpandingConceptId(null);
        }
        return;
      }
    }
    const generation = generationRef.current + 1;
    generationRef.current = generation;
    validationRequestRef.current += 1;
    setRequestState("loading");
    setLiveJobStatus(executionMode === "live" ? "PENDING" : null);
    setLiveJobCurrentPhase(null);
    setError(null);
    setAssistantError(null);
    setAssistantErrorDetails(null);
    setCanonicalCharacter(null);
    setReviewingEditProposalId(null);
    if (!selectedConceptSeed) {
    setDirectionCache({});
    setReexpandError(null);
    // A new request starts a new workspace.
    setResult(null);
    setProposalResult(null);
    setProposalDraft(null);
    setProposalValidation(null);
    setProposalValidationError(null);
    setActiveSavedProposal(null);
    setProposalSavePending(false);
    setProposalSaveError(null);
    setProposalPickerId("");
    setGeneratedDraft(null);
    setSavedDraft(null);
    setEditedDraft(null);
    setWorkspaceRequest(null);
    setWorkspacePlan(null);
    setPersistedIdentity(null);
    setHistory([]);
    setAttachedSkills([]);
    setIsEditing(false);
    setSaveState("idle");
    setSaveError(null);
    setValidationState("idle");
    setValidationResult(null);
    setValidationError(null);
    setValidationStale(false);
    setRegenerateConfirm(false);
    }
    let liveOutcome: CharacterTaskResult | null = null;
    try {
      const payload = selectedConceptSeed
        ? ensureRequestId(buildDirectionReexpandRequest(proposalResult, brief, selectedConceptSeed, proposalResult?.concept_candidates ?? []), "character_direction")
        : ensureRequestId(requestFromBrief(brief), "character_studio");
      let response: CharacterGenerationApiResponse;
      if (executionMode === "live") {
        const handle = await submitCharacterGeneration({
          payload,
          source: selectedConceptSeed ? "studio_direction" : "studio_new",
        });
        setActiveLiveTaskId(handle.taskId);
        let outcome: CharacterTaskResult;
        try {
          outcome = await waitForCharacterTask(handle.taskId);
        } finally {
          setActiveLiveTaskId((current) => current === handle.taskId ? null : current);
        }
        if (!mountedRef.current || generation !== generationRef.current) return;
        if (outcome.status !== "SUCCEEDED") {
          throw generatedOutcomeError(outcome, "角色生成没有返回可用结果。");
        }
        if (!outcome.result) {
          throw generatedOutcomeError(outcome, "Live 生成没有返回可用结果。");
        }
        if (
          !isCompletedCharacterGenerationResponse(outcome.result)
          && !isCharacterGenerationProposalResponse(outcome.result)
        ) {
          throw frontendError("Live 生成没有返回已完成角色草稿或审核提案。");
        }
        response = outcome.result as CharacterGenerationApiResponse;
        liveOutcome = outcome;
      } else {
        response = await apiClient.generateCharacter(payload);
      }
      if (!mountedRef.current || generation !== generationRef.current) return;
      if ("proposal" in response) {
        if (selectedConceptSeed && proposalResult && conceptBatchKey(response) !== conceptBatchKey(proposalResult)) {
          throw frontendError("返回的方向与当前提案批次不匹配，已保留当前提案。");
        }
        setProposalResult(response);
        proposalDraftRef.current = response.proposal;
        setProposalDraft(response.proposal);
        setActiveSavedProposal(null);
        setProposalValidation(null);
        setProposalValidationError(null);
        setWorkspaceRequest(structuredClone(response.request));
        setWorkspacePlan(response.plan ? structuredClone(response.plan) : null);
        setRequestState("success");
        setLiveJobStatus(null);
        setLiveJobCurrentPhase(null);
        setActiveTab("character");
        setProposalEditing(false);
        setWorkbenchMode("new_character");
        const id = response.concept_selection?.selected_concept_id;
        if (executionMode === "live") {
          const savedRecord = liveOutcome?.savedRecord ?? null;
          if (savedRecord) {
            syncSavedProposal(savedRecord);
          } else {
            const saveMessage = liveOutcome?.saveError || "提案已生成，但自动保存失败；请手动保存。";
            setProposalSaveError(saveMessage);
            setReexpandError(saveMessage);
          }
          setActiveTab("character");
          setProposalEditing(false);
          setWorkbenchMode("new_character");
          setRequestState("success");
          setLiveJobStatus(null);
          setLiveJobCurrentPhase(null);
          if (id) setDirectionCache((cache) => upsertDirectionSnapshot(selectedConceptSeed ? cache : {}, id, {
            generation: response,
            proposal: savedRecord?.proposal ?? response.proposal,
            record: savedRecord,
            validation: savedRecord?.validation ?? null,
          }));
          setReexpandingConceptId(null);
          return;
        }
        const saved = await persistProposal(response.proposal, null, response);
        if (!mountedRef.current || generation !== generationRef.current) return;
        if (id) setDirectionCache((cache) => upsertDirectionSnapshot(selectedConceptSeed ? cache : {}, id, {generation: response, proposal: saved?.proposal ?? response.proposal, record: saved, validation: saved?.validation ?? null}));
        if (!saved) setReexpandError("提案已生成，但自动保存失败；请手动保存。");
        setReexpandingConceptId(null);
        return;
      }
      const nextGenerated = cloneDraft(response.draft);
      setResult(response);
      setProposalResult(null);
      setProposalDraft(null);
      setGeneratedDraft(nextGenerated);
      setSavedDraft(null);
      setEditedDraft(cloneDraft(nextGenerated));
      setWorkspaceRequest(structuredClone(response.request));
      setWorkspacePlan(response.plan ? structuredClone(response.plan) : null);
      setPersistedIdentity(null);
      setSaveState("idle");
      setSaveError(null);
      setHistory([]);
      setIsEditing(false);
      setValidationState("idle");
      setValidationResult(null);
      setValidationError(null);
      setValidationStale(false);
      setRegenerateConfirm(false);
      setExitConfirm(false);
      setAttachedSkills([]);
      setRequestState("success");
      setLiveJobStatus(null);
      setLiveJobCurrentPhase(null);
      setActiveTab("character");
      setWorkbenchMode("new_character");
      setProposalEditing(false);
    } catch (caught) {
      if (!mountedRef.current || generation !== generationRef.current) return;
      const safeError = caught instanceof ApiClientError ? caught : frontendError("角色设计台无法完成本次请求。");
      if (selectedConceptSeed) {
        setReexpandError(safeError.message);
        setReexpandingConceptId(null);
        setRequestState("success");
        setLiveJobStatus(null);
        setLiveJobCurrentPhase(null);
        return;
      }
      setError(safeError);
      setRequestState("error");
      setLiveJobStatus(null);
      setLiveJobCurrentPhase(null);
    }
  }, [brief, executionMode, proposalResult, proposalDraft, activeSavedProposal, proposalDirty, persistProposal, directionCache, reexpandingConceptId, requestState, workbenchMode, submitCharacterGeneration, waitForCharacterTask, syncSavedProposal]);

  const reexpandConceptDirection = useCallback((candidate: ConceptCandidate) => {
    void generate(candidate);
  }, [generate]);

  const openCanonicalCharacter = useCallback(async (characterId: string) => {
    if (!confirmLegacyDeparture()) return;
    if (proposalDirty && !(await persistProposal())) return;
    generationRef.current += 1;
    setActiveLiveTaskId(null);
    const token = ++proposalOpenRef.current;
    setProposalOpenPending(false);
    setRequestState("loading");
    setAssistantError(null);
    setAssistantErrorDetails(null);
    setError(null);
    try {
      const detail = await apiClient.getCanonEntity(characterId);
      if (proposalOpenRef.current !== token) return;
      if (detail.entity_type !== "character" || !detail.sections.character) {
        throw new Error("所选 Canon 实体不是角色记录。");
      }
      setCanonicalCharacter(detail);
      setBrief(readComposerInput(editBriefKey(characterId)) ?? "");
      setWorkbenchMode("existing_character");
      setReviewingEditProposalId(null);
      setAssistantOpen(true);
      setProposalDraft(null);
      proposalDraftRef.current = null;
      setProposalResult(null);
      setProposalValidation(null);
      setProposalValidationError(null);
      setActiveSavedProposal(null);
      setProposalPickerId("");
      setWorkspaceRequest(null);
      setWorkspacePlan(null);
      setResult(null);
      setGeneratedDraft(null);
      setSavedDraft(null);
      setEditedDraft(null);
      setProposalEditing(false);
      setIsEditing(false);
      setProfileSection("overview");
      setRequestState("success");
      setActiveTab("character");
    } catch (caught) {
      if (proposalOpenRef.current !== token) return;
      setAssistantError(
        caught instanceof ApiClientError ? caught.message : "无法读取该角色的正式 Canon 档案。",
      );
      setRequestState("error");
    }
  }, [confirmLegacyDeparture, persistProposal, proposalDirty]);

  const loadOrCreateExistingEditDraft = useCallback(async (
    preserveProfileSection = false,
  ): Promise<boolean> => {
    if (!canonicalCharacter?.sections.character) {
      setAssistantError("请先选择要修改的正式角色。");
      setAssistantErrorDetails(null);
      return false;
    }
    if (proposalOpenPending || proposalSavePending) return false;
    if (sourceStale) {
      setAssistantError("当前编辑草稿基于旧版 Canon。请重新选择角色后再编辑。");
      setAssistantErrorDetails(null);
      return false;
    }

    setWorkbenchMode("existing_character");
    setExecutionMode("live");

    const targetCharacterId = canonicalCharacter.entity_id;
    if (
      proposalDraft?.mode === "EXISTING_CHARACTER_EDIT"
      && proposalDraft.edit_context?.target_character_id === targetCharacterId
    ) {
      let record = activeSavedProposal;
      if (proposalDirty) record = await persistProposal();
      if (!record) return false;
      setProposalEditing(true);
      setReviewingEditProposalId(null);
      setAssistantOpen(true);
      setAssistantError(null);
      setAssistantErrorDetails(null);
      setRequestState("success");
      return true;
    }

    if (proposalDirty && !(await persistProposal())) return false;
    const token = ++proposalOpenRef.current;
    setProposalOpenPending(true);
    setAssistantOpen(true);
    setAssistantError(null);
    setAssistantErrorDetails(null);
    setProposalSaveError(null);
    try {
      const savedList = await apiClient.listSavedCharacterProposals();
      if (proposalOpenRef.current !== token) return false;
      setSavedProposals(savedList.proposals);
      const matchingDraft = savedList.proposals
        .filter((item) => item.mode === "EXISTING_CHARACTER_EDIT" && item.target_character_id === targetCharacterId)
        .sort((left, right) => right.updated_at.localeCompare(left.updated_at) || right.revision - left.revision)[0];

      if (matchingDraft) {
        const record = await apiClient.openSavedCharacterProposal(matchingDraft.proposal_id);
        const detail = await apiClient.getCanonEntity(targetCharacterId);
        if (proposalOpenRef.current !== token) return false;
        if (
          record.proposal.mode !== "EXISTING_CHARACTER_EDIT"
          || record.proposal.edit_context?.target_character_id !== targetCharacterId
          || detail.entity_type !== "character"
          || !detail.sections.character
        ) {
          throw new Error("已保存的修改草稿与当前角色不匹配。");
        }
        setCanonicalCharacter(detail);
        syncSavedProposal(record);
        setProposalEditing(true);
      } else {
        const next = createExistingCharacterEditProposal(canonicalCharacter);
        proposalDraftRef.current = next;
        setProposalDraft(next);
        setProposalResult(null);
        setProposalValidation(null);
        setActiveSavedProposal(null);
        setProposalPickerId("");
        const saved = await persistProposal(next, null, null);
        if (!saved || proposalOpenRef.current !== token) return false;
        setProposalEditing(true);
      }

      if (!preserveProfileSection) setProfileSection("overview");
      setReviewingEditProposalId(null);
      setRequestState("success");
      return true;
    } catch (caught) {
      if (proposalOpenRef.current === token) {
        setAssistantError(
          caught instanceof ApiClientError
            ? caught.message
            : caught instanceof Error ? caught.message : "无法恢复角色修改草稿。",
        );
        setRequestState("error");
      }
      return false;
    } finally {
      if (proposalOpenRef.current === token) setProposalOpenPending(false);
    }
  }, [
    activeSavedProposal,
    canonicalCharacter,
    persistProposal,
    proposalDirty,
    proposalDraft,
    proposalOpenPending,
    proposalSavePending,
    sourceStale,
    syncSavedProposal,
  ]);

  const ensureEditDraftForInlineField = useCallback(async () => {
    const ready = await loadOrCreateExistingEditDraft(true);
    return ready ? proposalDraftRef.current : null;
  }, [loadOrCreateExistingEditDraft]);

  const saveInlineEditDraft = useCallback(async () => {
    const latestProposal = proposalDraftRef.current;
    if (latestProposal?.mode !== "EXISTING_CHARACTER_EDIT" || !latestProposal.edit_context) return false;
    const saved = await persistProposal(latestProposal, activeSavedProposal, null);
    return saved !== null;
  }, [activeSavedProposal, persistProposal]);

  const openEditProposalForReview = useCallback((proposalId: string) => {
    const operation = reviewNavigation.start("character-edit", "正在打开选中的审核方案。");
    setReviewingEditProposalId(proposalId);
    setAssistantOpen(false);
    if (operation) reviewNavigation.complete(operation, `character:${proposalId}`);
  }, [reviewNavigation]);

  const generateExistingCharacterEdit = useCallback(async () => {
    if (
      !canonicalCharacter
      || proposalDraft?.mode !== "EXISTING_CHARACTER_EDIT"
      || !proposalDraft.edit_context
      || !brief.trim()
      || assistantFields.length === 0
      || requestState === "loading"
      || proposalOpenPending
      || proposalSavePending
    ) {
      return;
    }
    if (sourceStale) {
      setAssistantError("Canon 来源已变化，请重新载入角色后再生成修改建议。");
      setAssistantErrorDetails(null);
      return;
    }
    if (executionMode !== "live") {
      setAssistantError("已有角色局部修改需要选择“AI 生成”，以使用专用修改提案契约。");
      setAssistantErrorDetails(null);
      return;
    }

    let savedRecord = activeSavedProposal;
    if (!savedRecord || proposalDirty) {
      savedRecord = await persistProposal(proposalDraft, savedRecord, null);
      if (!savedRecord) return;
    }
    const requestProposal = savedRecord.proposal;
    const requestSnapshot = JSON.stringify(requestProposal);
    const operation = reviewNavigation.start("character-edit", "正在生成修改建议，当前人物资料保留。");
    if (!operation) return;

    const generationToken = generationRef.current + 1;
    generationRef.current = generationToken;
    setRequestState("loading");
    setLiveJobStatus(executionMode === "live" ? "PENDING" : null);
    setAssistantError(null);
    setAssistantErrorDetails(null);

    try {
      const handle = await submitCharacterEditSuggestion({
        proposalId: savedRecord.proposal_id,
        targetCharacterId: canonicalCharacter?.entity_id ?? null,
        payload: {
          expected_revision: savedRecord.revision,
          request: brief.trim(),
          fields: [...assistantFields],
          naming_intent: namingIntent,
          request_id: `character_edit_${crypto.randomUUID().replaceAll("-", "")}`.slice(0, 128),
        },
      });
      setActiveLiveTaskId(handle.taskId);
      let outcome: CharacterTaskResult;
      try {
        outcome = await waitForCharacterTask(handle.taskId);
      } finally {
        setActiveLiveTaskId((current) => current === handle.taskId ? null : current);
      }
      if (!mountedRef.current || generationToken !== generationRef.current) return;
      if (
        outcome.status !== "SUCCEEDED"
        || !outcome.result
        || !isSavedProposalRecord(outcome.result)
      ) {
        throw generatedOutcomeError(outcome, "已有角色修改没有返回可用提案。");
      }
      const updatedRecord = outcome.result as SavedCharacterDraftProposalRecord;
      if (generationToken !== generationRef.current) return;
      const latestLocalProposal = proposalDraftRef.current;
      let finalRecord = updatedRecord;
      let finalProposal = updatedRecord.proposal;
      if (
        latestLocalProposal?.mode === "EXISTING_CHARACTER_EDIT"
        && latestLocalProposal.edit_context?.target_character_id === requestProposal.edit_context?.target_character_id
        && JSON.stringify(latestLocalProposal) !== requestSnapshot
      ) {
        const localContext = latestLocalProposal.edit_context;
        const savedContext = updatedRecord.proposal.edit_context;
        if (!localContext || !savedContext) {
          throw new Error("生成期间草稿上下文发生变化，当前修改已保留，请重新载入草稿。 ");
        }
        const existingSuggestionIds = new Set(localContext.ai_history.map((item) => item.proposal_id));
        const generatedHistory = savedContext.ai_history.filter((item) => !existingSuggestionIds.has(item.proposal_id));
        finalProposal = {
          ...latestLocalProposal,
          review_status: "REVIEW_REQUIRED",
          canon_status: "NOT_RUN",
          edit_context: {
            ...localContext,
            ai_history: [...localContext.ai_history, ...generatedHistory],
          },
        };
        proposalDraftRef.current = finalProposal;
        setProposalDraft(finalProposal);
        setActiveSavedProposal(updatedRecord);
        const mergedRecord = await persistProposal(finalProposal, updatedRecord, null);
        if (!mergedRecord) {
          setAssistantError("提案已生成；生成期间的手动草稿修改仍保留在页面，请检查保存错误后重试。 ");
          setRequestState("error");
          setLiveJobStatus(null);
          return;
        }
        finalRecord = mergedRecord;
        finalProposal = mergedRecord.proposal;
      }
      setProposalDraft(finalProposal);
      proposalDraftRef.current = finalProposal;
      setProposalEditing(true);
      setActiveSavedProposal(finalRecord);
      const latestSuggestion = finalProposal.edit_context?.ai_history.slice(-1)[0];
      setReviewingEditProposalId(latestSuggestion?.proposal_id ?? null);
      reviewNavigation.complete(operation, latestSuggestion && !requestProposal.edit_context?.ai_history.some((item) => item.proposal_id === latestSuggestion.proposal_id)
        ? `character:${latestSuggestion.proposal_id}` : undefined);
      setAssistantOpen(false);
      setProposalSaveError(null);
      setRequestState("success");
      setLiveJobStatus(null);
    } catch (caught) {
      reviewNavigation.fail(operation, caught instanceof Error ? caught.message : "人物修改建议生成失败，当前内容保留。");
      if (!mountedRef.current || generationToken !== generationRef.current) return;
      setAssistantError(
        caught instanceof ApiClientError ? caught.message : caught instanceof Error ? caught.message : "已有角色修改提案生成失败。",
      );
      const details = caught instanceof ApiClientError ? caught.payload.error.details : null;
      setAssistantErrorDetails(
        details && typeof details.failure_category === "string"
          ? {
            failureCategory: details.failure_category,
            fieldPaths: Array.isArray(details.field_paths)
              ? details.field_paths.filter((value): value is string => typeof value === "string")
              : [],
          }
          : null,
      );
      setRequestState("error");
      setLiveJobStatus(null);
    }
  }, [
    activeSavedProposal,
    assistantFields,
    namingIntent,
    reviewNavigation,
    brief,
    canonicalCharacter,
    executionMode,
    persistProposal,
    proposalDraft,
    proposalDirty,
    proposalOpenPending,
    proposalSavePending,
    requestState,
    sourceStale,
    submitCharacterEditSuggestion,
    waitForCharacterTask,
  ]);

  const selectNewCharacter = useCallback(async ({keepBrief = false} = {}) => {
    const newBrief = opensExistingWork ? readComposerInput(NEW_CHARACTER_BRIEF_KEY) ?? "" : brief;
    if (isDirty) {
      const warning = !keepBrief && newBrief.trim() ? "当前角色有未保存的修改，新角色描述也会清空。放弃这些内容并继续吗？" : "当前角色有未保存的修改。放弃这些修改并继续吗？";
      if (!window.confirm(warning)) return;
    } else if (!keepBrief && (newBrief.trim() || brief.trim())) {
      let warning = "创建新角色会清空当前描述。确定要继续吗？";
      if (opensExistingWork) {
        warning = newBrief.trim()
          ? "创建新角色会清空之前暂存的新角色描述，当前作品仍会保留。确定继续吗？"
          : "当前作品的输入会单独保留。确定开始创建新角色吗？";
      }
      if (!window.confirm(warning)) return;
    }
    if (proposalDirty && !(await persistProposal())) return;
    if (opensExistingWork) {
      if (!keepBrief) rememberComposerInput(NEW_CHARACTER_BRIEF_KEY, "");
      window.history.pushState({focusNewComposer: !keepBrief}, "", "/studio");
      return;
    }
    generationRef.current += 1;
    setActiveLiveTaskId(null);
    proposalOpenRef.current += 1;
    setProposalOpenPending(false);
    setWorkbenchMode("new_character");
    setInLinkedWork(false);
    setReviewingEditProposalId(null);
    setAssistantOpen(true);
    setCanonicalCharacter(null);
    setProposalDraft(null);
    proposalDraftRef.current = null;
    setProposalResult(null);
    setProposalValidation(null);
    setActiveSavedProposal(null);
    setProposalPickerId("");
    setWorkspaceRequest(null);
    setWorkspacePlan(null);
    setResult(null);
    setGeneratedDraft(null);
    setSavedDraft(null);
    setEditedDraft(null);
    setProposalEditing(false);
    setProfileSection("overview");
    if (!keepBrief) {
      setBrief("");
      rememberComposerInput(NEW_CHARACTER_BRIEF_KEY, "");
      window.requestAnimationFrame(openAssistantBrief);
    }
    setAssistantError(null);
    setAssistantErrorDetails(null);
    setReviewingEditProposalId(null);
    setRequestState("idle");
  }, [brief, isDirty, openAssistantBrief, opensExistingWork, persistProposal, proposalDirty]);

  const switchWorkbenchMode = useCallback(async (nextMode: WorkbenchMode) => {
    if (nextMode === "existing_character") {
      await loadOrCreateExistingEditDraft();
      return;
    }
    if (workbenchMode !== "new_character") await selectNewCharacter();
  }, [loadOrCreateExistingEditDraft, selectNewCharacter, workbenchMode]);

  const validateProposal = useCallback(async () => {
    if (!proposalResult || !proposalDraft || proposalDraft.mode !== "NEW_CHARACTER" || proposalValidationPending) {
      return;
    }
    setProposalValidationPending(true);
    setProposalValidationError(null);
    setProposalValidation(null);
    const saved = await persistProposal();
    if (!saved) {
      setProposalValidationPending(false);
      setProposalValidationError("请先保存提案，再提交正式校验。");
      return;
    }
    try {
      const record = await apiClient.validateSavedCharacterProposal(saved.proposal_id, {
        confirmation: "I_CONFIRM_PROPOSAL_REVIEW",
      });
      syncSavedProposal(record);
    } catch (caught) {
      const safeError = caught instanceof ApiClientError
        ? caught
        : frontendError("人工审核提案无法完成正式校验。");
      setProposalValidationError(safeError.message);
    } finally {
      setProposalValidationPending(false);
    }
  }, [persistProposal, proposalDraft, proposalResult, proposalValidationPending, syncSavedProposal]);

  const publishProposal = useCallback(async () => {
    if (!proposalDraft || proposalDraft.mode !== "NEW_CHARACTER" || proposalValidationPending) return;
    if (proposalDraft.playable === null || (proposalDraft.playable && !proposalDraft.rarity)
      || (!proposalDraft.playable && proposalDraft.rarity)) {
      setProposalValidationError("请在角色概览确认角色用途。可玩角色请选择 A 或 S，NPC 请将稀有度设为未确定。");
      setProfileSection("overview");
      setProposalEditing(true);
      return;
    }
    const confirmation = "加入正式世界观时会先校验草稿。角色形态按常态人形、偏置按稳定登记。人物关系和武器方案留在草稿中。";
    let combatReason: string | undefined;
    if (proposalDraft.playable) {
      const reason = window.prompt(confirmation + "\n\n确认或修改她参与危险行动的理由，然后提交。", proposalDraft.story_hook ?? "");
      if (reason === null) return;
      combatReason = reason.trim();
      if (!combatReason || combatReason.length > 1200) {
        setProposalValidationError("请填写 1 到 1200 字的参战理由，再加入正式世界观。");
        return;
      }
    } else if (!window.confirm(confirmation)) {
      return;
    }
    setProposalValidationPending(true);
    setProposalValidationError(null);
    try {
      const saved = await persistProposal();
      if (!saved) {
        setProposalValidationError("草稿保存失败，请先处理保存提示。");
        return;
      }
      const record = await apiClient.createSavedCharacterCanon(saved.proposal_id, saved.revision, combatReason);
      syncSavedProposal(record);
      if (!record.published_character_id) {
        setProposalValidationError("请处理审核确认中的校验问题，然后再次加入正式世界观。");
      }
      setProfileSection("review");
    } catch (caught) {
      setProposalValidationError(caught instanceof ApiClientError ? caught.message : "加入正式世界观失败，请稍后重试。");
      setProfileSection("review");
    } finally {
      setProposalValidationPending(false);
    }
  }, [persistProposal, proposalDraft, proposalValidationPending, syncSavedProposal]);

  const updateProposal = useCallback((nextProposal: CharacterDraftProposal) => {
    const previous = proposalDraftRef.current;
    const textFields = [
      "occupation", "social_role", "design_pitch", "personality", "background",
      "story_hook", "ability_concept", "knowledge_scope", "visual_direction", "relationship_ideas", "weapon_design",
    ] as const;
    const changedTextFields = new Set(textFields.filter((field) =>
      JSON.stringify(previous?.[field]) !== JSON.stringify(nextProposal[field]),
    ));
    const updatedProposal: CharacterDraftProposal = {
      ...nextProposal,
      field_issues: nextProposal.field_issues.filter((issue) =>
        issue.code !== "META_GAME_TERMINOLOGY_LEAK" || !changedTextFields.has(issue.field_path as typeof textFields[number]),
      ),
      review_status: nextProposal.mode === "EXISTING_CHARACTER_EDIT"
        ? "REVIEW_REQUIRED"
        : nextProposal.generation_status === "REJECTED" ? "REJECTED" : "REVIEW_REQUIRED",
      canon_status: "NOT_RUN",
    };
    proposalDraftRef.current = updatedProposal;
    setProposalDraft(updatedProposal);
    setProposalValidation(null);
    setProposalValidationError(null);
    setProposalSaveError(null);
  }, []);

  const acceptExistingSuggestion = useCallback(async (proposalId: string, field: string) => {
    if (proposalDraft?.mode !== "EXISTING_CHARACTER_EDIT") return;
    const next = acceptSuggestionField(proposalDraft, proposalId, field);
    updateProposal(next);
    const saved = await persistProposal(next, activeSavedProposal, null);
    if (!saved) {
      setProposalSaveError("建议已应用到当前页面草稿，但自动保存失败；请重试保存后再刷新。");
      return;
    }
    setProfileSection(profileSectionForEditField(field));
    setReviewingEditProposalId(null);
    setAssistantOpen(true);
  }, [activeSavedProposal, persistProposal, proposalDraft, updateProposal]);

  const chooseExistingName = async (proposalId: string, name: string) => {
    if (!proposalDraft?.edit_context || !name.trim()) return false;
    const next = {...proposalDraft, edit_context: {...proposalDraft.edit_context,
      ai_history: proposalDraft.edit_context.ai_history.map((item) => item.proposal_id === proposalId
        ? {...item, suggested_changes: {...item.suggested_changes, "name.display_name": name.trim()}}
        : item),
    }};
    updateProposal(next);
    return Boolean(await persistProposal(next, activeSavedProposal, null));
  };

  const rejectExistingSuggestion = useCallback(async (proposalId: string, field: string) => {
    if (proposalDraft?.mode !== "EXISTING_CHARACTER_EDIT") return;
    const next = rejectSuggestionField(proposalDraft, proposalId, field);
    updateProposal(next);
    const saved = await persistProposal(next, activeSavedProposal, null);
    if (!saved) setProposalSaveError("拒绝状态尚未保存，请重试保存。");
  }, [activeSavedProposal, persistProposal, proposalDraft, updateProposal]);

  const confirmExistingCharacterUpdate = useCallback(async () => {
    if (
      proposalDraft?.mode !== "EXISTING_CHARACTER_EDIT"
      || !proposalDraft.edit_context
      || sourceStale
      || formalUpdatePending
    ) {
      return;
    }
    let record = activeSavedProposal;
    if (!record || proposalDirty) {
      record = await persistProposal();
    }
    if (!record) return;
    if (Object.keys(record.proposal.edit_context?.accepted_changes ?? {}).length === 0) {
      setFormalUpdateError("请先接受或编辑至少一个 Canon 字段，再确认正式更新。");
      return;
    }

    const characterId = proposalDraft.edit_context.target_character_id;
    setFormalUpdatePending(true);
    setFormalUpdateError(null);
    try {
      const updatedRecord = await apiClient.updateSavedCharacterCanon(record.proposal_id, {
        expected_revision: record.revision,
        confirmation: "CONFIRM_EXISTING_CHARACTER_CANON_UPDATE",
      });
      syncSavedProposal(updatedRecord);
      setProposalEditing(false);
      setProfileSection("overview");
      try {
        const refreshed = await apiClient.getCanonEntity(characterId);
        if (refreshed.entity_id !== characterId || refreshed.entity_type !== "character" || !refreshed.sections.character) {
          throw new Error("Canon 回读返回了不同的角色 ID 或实体类型。");
        }
        setCanonicalCharacter(refreshed);
        setCanonCharacters((current) => current.map((item) => item.entity_id === characterId
          ? {
            ...item,
            name: refreshed.name,
            aliases: refreshed.aliases,
            summary: refreshed.summary,
            tags: refreshed.tags,
            relation_count: refreshed.relation_count,
            playable: refreshed.playable,
            rarity: refreshed.rarity,
          }
          : item));
        setFormalUpdateError(null);
      } catch (readbackError) {
        setFormalUpdateError(
          readbackError instanceof ApiClientError
            ? `正式 Canon 已更新，但角色档案回读失败：${readbackError.message}`
            : readbackError instanceof Error
              ? `正式 Canon 已更新，但角色档案回读失败：${readbackError.message}`
              : "正式 Canon 已更新，但角色档案回读失败。",
        );
      }
    } catch (caught) {
      const primaryMessage = caught instanceof ApiClientError
        ? caught.message
        : caught instanceof Error ? caught.message : "正式角色更新失败。";
      setFormalUpdateError(primaryMessage);
      try {
        const latestRecord = await apiClient.openSavedCharacterProposal(record.proposal_id);
        const latestTargetId = latestRecord.proposal.edit_context?.target_character_id;
        if (latestTargetId) {
          const latestCanon = await apiClient.getCanonEntity(latestTargetId);
          if (latestCanon.entity_id === latestTargetId && latestCanon.sections.character) {
            setCanonicalCharacter(latestCanon);
          }
        }
        syncSavedProposal(latestRecord);
      } catch (refreshError) {
        const refreshMessage = refreshError instanceof ApiClientError
          ? refreshError.message
          : refreshError instanceof Error ? refreshError.message : "未知刷新错误";
        setFormalUpdateError(`${primaryMessage} 当前草稿和 Canon 状态刷新失败：${refreshMessage}`);
      }
    } finally {
      setFormalUpdatePending(false);
    }
  }, [
    activeSavedProposal,
    formalUpdatePending,
    persistProposal,
    proposalDirty,
    proposalDraft,
    sourceStale,
    syncSavedProposal,
  ]);

  const openSavedProposal = useCallback(async (requestedProposalId = proposalPickerId) => {
    if (!requestedProposalId || proposalOpenPending) {
      return;
    }
    if (!confirmLegacyDeparture()) return;
    if (proposalDirty && !(await persistProposal())) return;
    generationRef.current += 1;
    setActiveLiveTaskId(null);
    const token = ++proposalOpenRef.current;
    setProposalOpenPending(true);
    setRequestState("loading");
    setError(null);
    try {
      const record = await apiClient.openSavedCharacterProposal(requestedProposalId);
      if (proposalOpenRef.current === token) {
        if (record.proposal.mode === "EXISTING_CHARACTER_EDIT") {
          const targetId = record.proposal.edit_context?.target_character_id;
          if (!targetId) throw new Error("已有角色草稿缺少稳定角色 ID。");
          const detail = await apiClient.getCanonEntity(targetId);
          if (proposalOpenRef.current !== token) return;
          if (detail.entity_type !== "character" || !detail.sections.character) {
            throw new Error("关联的 Canon 实体不再是角色记录。");
          }
          setCanonicalCharacter(detail);
          setWorkbenchMode("existing_character");
        } else {
          setCanonicalCharacter(null);
          setWorkbenchMode("new_character");
        }
        syncSavedProposal(record, true);
        setReviewingEditProposalId(null);
        setActiveTab("character");
      }
    } catch (caught) {
      if (proposalOpenRef.current === token) {
        const safeError = caught instanceof ApiClientError
          ? caught
          : frontendError("无法打开已保存的角色提案。");
        setError(safeError);
        setRequestState("error");
      }
    } finally {
      if (proposalOpenRef.current === token) {
        setProposalOpenPending(false);
      }
    }
  }, [confirmLegacyDeparture, persistProposal, proposalDirty, proposalOpenPending, proposalPickerId, syncSavedProposal]);

  const requestRegenerate = useCallback(() => {
    if (isDirty) {
      setRegenerateConfirm(true);
      return;
    }
    void generate();
  }, [generate, isDirty]);

  const applySavedCharacter = useCallback((saved: SavedCharacter) => {
    openGenerationRef.current += 1;
    validationRequestRef.current += 1;
    const nextDraft = cloneDraft(saved.draft);
    setResult(null);
    setCanonicalCharacter(null);
    setWorkbenchMode("new_character");
    setReviewingEditProposalId(null);
    setAssistantOpen(true);
    setProposalResult(null);
    setProposalDraft(null);
    setProposalValidation(null);
    setProposalValidationError(null);
    setActiveSavedProposal(null);
    setProposalPickerId("");
    setProposalSaveError(null);
    setGeneratedDraft(nextDraft);
    setSavedDraft(nextDraft);
    setEditedDraft(cloneDraft(nextDraft));
    setWorkspaceRequest(structuredClone(saved.request));
    setWorkspacePlan(saved.plan ? structuredClone(saved.plan) : null);
    setPersistedIdentity({characterId: saved.character_id, currentRevisionId: saved.current_revision_id, currentKitAssignmentId: saved.current_kit_assignment_id});
    setAttachedSkills(saved.associations);
    setRequestState("success");
    setError(null);
    setSaveState("idle");
    setSaveError(null);
    setHistory(saved.history);
    setValidationState("idle");
    setValidationResult(null);
    setValidationError(null);
    setValidationStale(false);
    setIsEditing(false);
    setActiveTab("character");
  }, []);

  const openSavedCharacter = useCallback(async (characterId: string) => {
    if (proposalDirty && !(await persistProposal())) return;
    generationRef.current += 1;
    setActiveLiveTaskId(null);
    const token = ++openGenerationRef.current;
    setRequestState("loading");
    setError(null);
    try {
      const saved = await apiClient.openSavedCharacter(characterId);
      if (openGenerationRef.current === token) applySavedCharacter(saved);
    } catch (caught) {
      if (openGenerationRef.current !== token) return;
      const safeError = caught instanceof ApiClientError ? caught : frontendError("无法打开已保存的角色方案。");
      setError(safeError);
      setRequestState("error");
    }
  }, [applySavedCharacter, persistProposal, proposalDirty]);

  useEffect(() => {
    // StudioRoute remounts for a different target. Edits must not replay this open.
    if (!opensExistingWork || openedUrlWork.current) return;
    openedUrlWork.current = true;
    const query = new URLSearchParams(window.location.search);
    const proposalId = query.get("proposal");
    const canonCharacterId = query.get("canon_character");
    const characterId = query.get("character");
    queueMicrotask(() => {
      if (!mountedRef.current) return;
      if (proposalId) void openSavedProposal(proposalId);
      else if (canonCharacterId) void openCanonicalCharacter(canonCharacterId);
      else if (characterId) void openSavedCharacter(characterId);
    });
  }, [opensExistingWork, openCanonicalCharacter, openSavedCharacter, openSavedProposal]);

  useEffect(() => {
    if (!reattachedTaskId) return;
    const watchKey = `${reattachedTaskId}:${generationRef.current}`;
    if (reattachedWatchersRef.current.has(watchKey)) return;
    reattachedWatchersRef.current.add(watchKey);
    const watchToken = generationRef.current;
    void waitForCharacterTask(reattachedTaskId)
      .then((outcome) => {
        if (!mountedRef.current || watchToken !== generationRef.current) return;
        if (outcome.status === "SUCCEEDED") {
          if (outcome.savedRecord) {
            syncSavedProposal(outcome.savedRecord);
            setActiveTab("character");
            setProposalEditing(false);
            setWorkbenchMode("new_character");
            setLiveJobStatus(null);
            setLiveJobCurrentPhase(null);
            return;
          }
          if (outcome.proposalId) {
            void openSavedProposal(outcome.proposalId);
            return;
          }
          if (outcome.result && isCharacterGenerationProposalResponse(outcome.result)) {
            const response = outcome.result;
            setProposalResult(response);
            proposalDraftRef.current = response.proposal;
            setProposalDraft(response.proposal);
            setActiveSavedProposal(null);
            setProposalValidation(null);
            setProposalValidationError(null);
            setWorkspaceRequest(structuredClone(response.request));
            setWorkspacePlan(response.plan ? structuredClone(response.plan) : null);
            setRequestState("success");
            setLiveJobStatus(null);
            setLiveJobCurrentPhase(null);
            setActiveTab("character");
            setProposalEditing(false);
            setWorkbenchMode("new_character");
            const saveMessage = outcome.saveError || "提案已生成，但自动保存失败；请手动保存。";
            setProposalSaveError(saveMessage);
            const id = response.concept_selection?.selected_concept_id;
            if (id) {
              setDirectionCache((cache) => upsertDirectionSnapshot(cache, id, {
                generation: response,
                proposal: response.proposal,
                record: null,
                validation: null,
              }));
            }
            return;
          }
        }
        setError(generatedOutcomeError(outcome, "角色生成任务失败。"));
        setRequestState("error");
        setLiveJobStatus(null);
        setLiveJobCurrentPhase(null);
      })
      .finally(() => {
        reattachedWatchersRef.current.delete(watchKey);
      });
  }, [openSavedProposal, reattachedTaskId, syncSavedProposal, waitForCharacterTask]);

  const save = useCallback(async () => {
    if (!editedDraft || !workspaceRequest || saveState === "saving") return;
    setSaveState("saving");
    setSaveError(null);
    const payload = {
      schema_version: "web-saved-character-save/0.1" as const,
      request: structuredClone(workspaceRequest),
      draft: cloneDraft(editedDraft),
      plan: workspacePlan ? structuredClone(workspacePlan) : null,
      associations: structuredClone(attachedSkills),
      expected_current_revision_id: persistedIdentity?.currentRevisionId ?? null,
      expected_current_kit_assignment_id: persistedIdentity?.currentKitAssignmentId ?? null,
    };
    try {
      const response = persistedIdentity
        ? await apiClient.updateSavedCharacter(persistedIdentity.characterId, payload)
        : await apiClient.createSavedCharacter(payload);
      applySavedCharacter(response.saved);
      setIsEditing(true);
      setSaveState("saved");
    } catch (caught) {
      const safeError = caught instanceof ApiClientError ? caught : frontendError("角色方案无法保存。");
      setSaveError(safeError.message);
      setSaveState("error");
    }
  }, [applySavedCharacter, attachedSkills, editedDraft, persistedIdentity, saveState, workspacePlan, workspaceRequest]);

  const healthLabel = healthState === "ready"
    ? "后端与数据库已就绪"
    : healthState === "loading" ? "正在检查后端"
      : healthState === "backend_unreachable" ? "后端未连接"
        : healthState === "database_unreadable" ? "数据库不可读"
          : healthState === "backend_not_ready" ? "后端未就绪"
            : "就绪检查失败";
  const canvasMode = workbenchMode;
  const showLegacyCharacterWorkspace = workbenchMode === "new_character"
    && !proposalDraft
    && currentDraft !== null;
  const composingCharacter = workbenchMode === "new_character" && !inLinkedWork && !proposalDraft
    && !canonicalCharacter && !currentDraft && !showingMainCanvasActivity;
  const showingSavedRoles = sidebarView === "DRAFTS" || sidebarView === "RECENT";
  const currentProposalId = activeSavedProposal?.proposal_id ?? null;
  const linkedWorkReady = opensExistingWork && Boolean(currentCharacterId || currentProposalId || currentDraft);
  useEffect(() => {
    // The mobile role list sits below the profile. After loading, show the newly selected title.
    if (!linkedWorkReady || !window.matchMedia("(max-width: 720px)").matches) return;
    const title = document.querySelector<HTMLElement>(".workbench-main h1");
    title?.focus({preventScroll: true});
    title?.scrollIntoView({block: "start"});
  }, [linkedWorkReady]);

  async function selectWorkspace(kind: "canon_character" | "proposal", id: string) {
    const url = new URL(window.location.href);
    if (url.searchParams.get(kind) === id) {
      if (kind === "canon_character") await openCanonicalCharacter(id);
      else await openSavedProposal(id);
      return;
    }
    if (!confirmLegacyDeparture() || (proposalDirty && !(await persistProposal()))) return;
    // Use the same route as My Works. Refresh, Back and Forward then open the visible selection.
    url.searchParams.delete("proposal");
    url.searchParams.delete("character");
    url.searchParams.delete("canon_character");
    url.searchParams.set(kind, id);
    window.history.pushState(null, "", url);
  }
  const reviewingEditProposal = proposalDraft?.mode === "EXISTING_CHARACTER_EDIT"
    ? proposalDraft.edit_context?.ai_history.find((item) => item.proposal_id === reviewingEditProposalId) ?? null
    : null;

  useUnsavedNavigation(isDirty || proposalDirty, "当前角色草稿有未保存修改。放弃这些修改并离开吗？");

  return (
    <main ref={reviewNavigation.rootRef} className="character-workbench">
      <header className="workbench-topbar">
        <span className="workbench-brand">角色设计工作台</span>
        <div className="workbench-topbar-actions">
          <span className={`health ${healthState === "ready" ? "online" : healthState === "loading" ? "" : "offline"}`} role="status">
            <span className="health-dot" aria-hidden="true" />{healthLabel}
          </span>
          {healthMessage && <small className="health-detail" role="status">{healthMessage}</small>}
          {healthState !== "ready" && healthState !== "loading" && <button className="button-ghost" onClick={() => void loadHealth()}>重试服务</button>}
          <button className="button-ghost workbench-assistant-toggle" type="button" aria-expanded={assistantOpen} onClick={() => {
            if (assistantOpen) setAssistantOpen(false);
            else openAssistantBrief();
          }}>{assistantOpen ? "收起 AI 助手" : "打开 AI 助手"}</button>
          {currentCharacterId && <details className="header-secondary-actions"><summary className="button-secondary">更多操作</summary><div><button className="button-secondary" type="button" onClick={() => setPdfExportOpen(true)}>导出 PDF</button></div></details>}
          {canonicalCharacter && currentCharacterId && <Link className="button-secondary" href={`/skills?character_id=${encodeURIComponent(currentCharacterId)}&view=overview&from=studio`}>打开战斗技能设计台</Link>}
        </div>
      </header>

      {showBackgroundTaskBanner && backgroundCharacterTask && (
        <div className="studio-background-task-banner" role="status" data-testid="studio-background-task-banner">
          <div className="studio-background-task-meta">
            <span className="studio-background-task-dot" aria-hidden="true" />
            <strong>后台正在生成角色提案</strong>
            <span>{taskPhaseText(backgroundCharacterTask) ?? "执行中"}</span>
          </div>
          <button
            type="button"
            className="button-secondary"
            onClick={() => void selectNewCharacter({keepBrief: true})}
          >
            查看生成进度
          </button>
        </div>
      )}

      <div className={`workbench-grid${composingCharacter ? " is-composing" : ""}${assistantOpen ? "" : " assistant-collapsed"}`}>
        <CharacterRoleSidebar
          characters={canonCharacters}
          proposals={savedProposals}
          currentCharacterId={currentCharacterId}
          currentProposalId={currentProposalId}
          view={sidebarView}
          query={characterQuery}
          loading={showingSavedRoles ? savedProposalsLoading : canonLoading}
          error={showingSavedRoles ? savedProposalListError : canonError}
          onRetry={() => void (showingSavedRoles ? refreshSavedProposals(true) : loadCanonCharacters())}
          onViewChange={setSidebarView}
          onQueryChange={setCharacterQuery}
          onCreateNew={() => void selectNewCharacter()}
          onSelectCharacter={(id) => {
            if (id !== currentCharacterId || currentProposalId) void selectWorkspace("canon_character", id);
          }}
          onSelectProposal={(id) => {
            if (id !== currentProposalId) void selectWorkspace("proposal", id);
          }}
        />

        {composingCharacter ? (!assistantOpen && (
          <section className="workbench-composer-empty" aria-labelledby="closed-composer-title">
            <div>
              <h1 id="closed-composer-title">新角色设计</h1>
              <button className="button-primary" type="button" onClick={openAssistantBrief}>继续写角色描述</button>
            </div>
          </section>
        )) : showLegacyCharacterWorkspace ? (
          <div className="workbench-main legacy-workspace-wrap">
            <div className="notice notice-warning"><strong>本地角色记录</strong><span>这是 SQLite 工作台记录，不是正式 Canon 角色。</span></div>
            <CharacterWorkspace
              result={result}
              draft={currentDraft}
              affiliationName={workspacePlan?.affiliation_context?.name ?? result?.plan?.affiliation_context?.name ?? null}
              activeTab={activeTab}
              isEditing={isEditing}
              isDirty={isDirty}
              validationState={validationState}
              validationErrorMessage={validationError?.message ?? null}
              validationResult={validationResult}
              validationStale={validationStale}
              fieldErrors={validationTargets.fields}
              sectionErrors={validationTargets.sections}
              regenerateConfirm={regenerateConfirm}
              exitConfirm={exitConfirm}
              onTabChange={setActiveTab}
              onEdit={startEdit}
              onDraftChange={editDraft}
              onDiscard={discardChanges}
              onValidate={() => void validate()}
              onExitEdit={exitEdit}
              onConfirmExit={confirmExit}
              onCancelExit={() => setExitConfirm(false)}
              onRegenerate={requestRegenerate}
              onConfirmRegenerate={() => void generate()}
              onCancelRegenerate={() => setRegenerateConfirm(false)}
              characterId={currentDraft?.canonical_character_id ?? null}
              saveState={saveState}
              saveError={saveError}
              onSave={() => void save()}
            />
          </div>
        ) : reviewingEditProposal && canonicalCharacter && proposalDraft ? (
          <CharacterEditProposalReview
            key={reviewingEditProposal.proposal_id}
            canonical={canonicalCharacter}
            proposal={proposalDraft}
            suggestion={reviewingEditProposal}
            saving={proposalSavePending}
            saveError={proposalSaveError}
            onAcceptField={(id, field) => void acceptExistingSuggestion(id, field)}
            onRejectField={(id, field) => void rejectExistingSuggestion(id, field)}
            onReturnToProfile={() => {
              setReviewingEditProposalId(null);
              setAssistantOpen(true);
            }}
            onChooseName={chooseExistingName}
          />
        ) : (
          <CharacterProfileCanvas
            mode={canvasMode}
            canonical={canonicalCharacter}
            canonCharacters={canonCharacters}
            proposal={proposalDraft}
            generation={proposalResult}
            record={activeSavedProposal}
            validation={proposalValidation}
            sourceStale={sourceStale}
            saving={proposalSavePending || proposalValidationPending || formalUpdatePending}
            saveError={proposalSaveError}
            validationError={proposalValidationError}
            validationPending={proposalValidationPending}
            isDirty={proposalDirty}
            editingLocked={proposalSavePending || proposalValidationPending || formalUpdatePending || proposalOpenPending || requestState === "loading" || isReattachedLoading}
            section={profileSection}
            onSectionChange={setProfileSection}
            onProposalChange={updateProposal}
            onSelectConceptDirection={reexpandConceptDirection}
            reexpandingConceptId={reexpandingConceptId}
            reexpandError={reexpandError}
            reexpandStatus={liveJobStatusForDisplay}
            reexpandPhase={liveJobPhaseForDisplay}
            reexpandStartedAt={liveJobStartedAtForDisplay}
            reexpandSwitching={isReattachedSwitching}
            cachedConceptIds={[...new Set([
              ...Object.keys(proposalResult ? directionCache[conceptBatchKey(proposalResult)] ?? {} : {}),
              ...Object.keys(activeSavedProposal?.sibling_proposals_by_concept_id ?? {}),
            ])]}
            onEnsureEditDraft={ensureEditDraftForInlineField}
            onSaveEditDraft={saveInlineEditDraft}
            onSave={() => void persistProposal()}
            onValidate={() => void validateProposal()}
            onPublish={() => void publishProposal()}
            onConfirmUpdate={() => void confirmExistingCharacterUpdate()}
            formalUpdatePending={formalUpdatePending}
            formalUpdateError={formalUpdateError}
            onEditModeChange={setProposalEditing}
            isEditing={proposalEditing}
          />
        )}

        {assistantOpen && (
          <CharacterAIAssistant
            placement={composingCharacter ? "canvas" : "sidebar"}
            mode={workbenchMode}
            canonical={canonicalCharacter}
            proposal={proposalDraft}
            brief={brief}
            executionMode={executionMode}
            providerSettings={llmProviderSettings}
            providerSettingsError={llmProviderSettingsError}
            loading={requestState === "loading" || proposalOpenPending || isReattachedLoading}
            loadingLabel={proposalOpenPending ? "正在恢复修改草稿…" : "正在生成提案…"}
            error={assistantError ?? error?.message ?? null}
            errorDetails={assistantErrorDetails}
            selectedFields={assistantFields}
            namingIntent={namingIntent}
            onNamingIntentChange={setNamingIntent}
            briefRef={attachAssistantBrief}
            onBriefChange={changeAssistantBrief}
            onExecutionModeChange={changeExecutionMode}
            onFieldSelectionChange={setAssistantFields}
            onGenerate={() => void (workbenchMode === "existing_character" ? generateExistingCharacterEdit() : generate())}
            onOpenProposal={openEditProposalForReview}
            onModeChange={(next) => {
              if (next === "existing_character" && !canonicalCharacter) focusRolePicker();
              else void switchWorkbenchMode(next);
            }}
          />
        )}
      </div>

      <details className="workbench-diagnostics">
        <summary>高级诊断与生成审计</summary>
        <AgentInspector
          result={result}
          proposalResult={proposalResult}
          proposalDraft={proposalDraft}
          proposalReviewState={proposalReviewState}
          proposalValidation={proposalValidation}
          requestState={requestState}
          error={error}
          validationState={validationState}
          validationResult={validationResult}
          validationError={validationError}
          liveJobStatus={liveJobStatusForDisplay}
          failover={activeLiveTask?.failover ?? null}
          validationStale={validationStale}
          onRetry={() => void generate()}
          onRetryValidation={() => void validate()}
          history={history}
        />
      </details>
      {pdfExportOpen && <PDFExportDialog
        open
        characterId={currentCharacterId}
        origin="character"
        preferredCharacterDraftId={currentProposalId}
        hasUnsavedEdits={isDirty || proposalDirty}
        onClose={() => setPdfExportOpen(false)}
      />}
    </main>
  );
}
