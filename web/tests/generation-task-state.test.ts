import assert from "node:assert/strict";
import test from "node:test";

import {
  GENERATION_TASKS_STORAGE_KEY,
  MAX_STORED_GENERATION_TASKS,
  canCancelTask,
  canConfirmCharacterFallback,
  canResumeCharacterTask,
  canRetryCharacterSave,
  characterPhaseLabel,
  characterStatusFromLiveJob,
  characterTaskId,
  compactTaskForStorage,
  formatTaskElapsed,
  isFailedFullSkillRun,
  isFinishedForCleanup,
  needsSkillFailureRefresh,
  parseStoredGenerationTasks,
  removeFinishedTasks,
  serializeGenerationTasks,
  skillRegenerateHref,
  skillRunTaskDetails,
  skillStageLabel,
  skillStatusFromRun,
  skillTaskId,
  taskElapsedMs,
  taskErrorText,
  taskPhaseText,
  taskProposalHref,
  taskStatusLabel,
  taskTitle,
  taskToast,
  taskWorkspaceHref,
  type CharacterGenerationTask,
  type SkillGenerationTask,
} from "../features/generation-tasks/generation-task-state";
import type {CombatDesignerGenerationRun} from "../lib/api/combat-designer-types";
import type {LiveJobStatusResponse} from "../lib/api/types";

function characterTask(overrides: Partial<CharacterGenerationTask> = {}): CharacterGenerationTask {
  return {
    taskId: characterTaskId("character_generation", "req_1"),
    kind: "character_generation",
    requestId: "req_1",
    jobId: "req_1",
    status: "RUNNING",
    saveState: "not_required",
    saveAttempted: false,
    createdAt: 1_000,
    updatedAt: 2_000,
    currentPhase: "planner",
    notified: false,
    ...overrides,
  };
}

function skillTask(overrides: Partial<SkillGenerationTask> = {}): SkillGenerationTask {
  return {
    taskId: skillTaskId("run_1"),
    kind: "skill_generation",
    runId: "run_1",
    characterId: "char_1",
    characterLabel: "测试角色",
    status: "RUNNING",
    currentStage: "skill_mechanics",
    createdAt: 1_000,
    updatedAt: 2_000,
    notified: false,
    ...overrides,
  };
}

test("a failed full skill Run offers a fresh round independently of resume and restores the same draft after reload", () => {
  const run = {
    run_id: "run_1", character_id: "char_1", generation_contract: "combat_designer_v6_unified",
    current_stage: "skill_mechanics", status: "FAILED", effective_status: "FAILED", resume_available: false,
    input_authoring_draft: {draft_id: "draft+2", revision: 3}, brief: "不应写入历史摘要的要求",
    provider_transport_budget: {remaining: 1, used: 5, limit: 6},
  } as CombatDesignerGenerationRun;
  const task = skillTask({
    status: "FAILED", run, generationContract: run.generation_contract, ...skillRunTaskDetails(run),
  });
  const href = "/skills?character_id=char_1&run_id=run_1&draft_id=draft%2B2&view=generation#regenerate-skill-kit";
  assert.equal(isFailedFullSkillRun(run), true);
  assert.equal(skillRegenerateHref(task), href);
  assert.equal(taskToast(task)?.regenerateHref, href);
  assert.match(taskToast(task)?.href ?? "", /view=repair#generation-failure$/);
  assert.equal(skillRegenerateHref({...task, resumeAvailable: true}), href);
  assert.equal(skillRegenerateHref({...task, characterId: "other"}), null);
  const serialized = serializeGenerationTasks([task]);
  assert.doesNotMatch(serialized, /不应写入|provider_transport_budget|input_authoring_draft/);
  const [restored] = parseStoredGenerationTasks(serialized);
  assert.ok(restored.kind === "skill_generation");
  assert.equal(restored.run, null);
  assert.equal(needsSkillFailureRefresh(restored), false);
  assert.equal(skillRegenerateHref(restored), href);

  // A legacy cached V6 task could be a narrow operation. Never guess its scope.
  const previous = {...restored, canRegenerateSkill: undefined};
  assert.equal(skillRegenerateHref(previous), null);
  assert.equal(needsSkillFailureRefresh(previous), true);
  assert.equal(needsSkillFailureRefresh({...previous, currentStage: null}), false);
  assert.equal(skillRegenerateHref({...previous, pollError: "读取失败"}), null);
});

test("partial skill operations, unconfirmed outcomes and unaccepted submissions cannot regenerate an entire kit", () => {
  const task = skillTask({status: "FAILED", currentStage: null, generationContract: "combat_designer_v6_unified"});
  assert.equal(skillRegenerateHref(task), null);
  assert.equal(taskToast(task)?.regenerateHref, null);
  assert.equal(skillRegenerateHref(characterTask({status: "FAILED"})), null);
  for (const change of [
    {status: "RUNNING"}, {status: "INTERRUPTED_UNKNOWN"}, {status: "CANCELLED"}, {status: "SUCCEEDED"},
    {effective_status: "INTERRUPTED_UNKNOWN"}, {status_evidence: {confidence: "UNCONFIRMED"}},
    {generation_mode: "design_first"}, {generation_contract: null},
    {stop_after_stage: "skill_mechanics"}, {authoring_bridge: {source_draft_id: "bridge"}},
  ]) {
    const run = {
      status: "FAILED", generation_mode: "runtime", generation_contract: "combat_designer_v6_unified",
      current_stage: "skill_mechanics", run_id: "run_1", character_id: "char_1", ...change,
    } as unknown as CombatDesignerGenerationRun;
    const narrow = {...task, run, ...skillRunTaskDetails(run)};
    assert.equal(isFailedFullSkillRun(run), false, JSON.stringify(change));
    assert.equal(skillRegenerateHref(narrow), null);
    const [restored] = parseStoredGenerationTasks(serializeGenerationTasks([narrow]));
    assert.equal(skillRegenerateHref(restored), null);
    assert.ok(restored.kind === "skill_generation");
    assert.equal(needsSkillFailureRefresh(restored), false);
  }
});

test("skill timeouts use the safe stage summary and retain the exact repair workspace after refresh", () => {
  const reason = "模型响应超时（约 91 秒，已尝试 3 次）。请先核对模型用量，避免重复提交。";
  const run = {
    run_id: "run_1", status: "FAILED", current_stage: "skill_mechanics",
    input_authoring_draft: {draft_id: "draft+2", revision: 3},
    error: {
      code: "COMBAT_SKILLKIT_AI_FAILED", reason_code: "PROVIDER_TIMEOUT", stage: "skill_mechanics",
      message: "不应重复拼接的失败阶段", details: {exception_type: "ModelDeadlineExceededError"},
    },
    failure_summary: {
      category: "PROVIDER_TIMEOUT", stage: "skill_mechanics", reason,
      diagnostics: {run_id: "run_1", diagnostic_reference: "internal trace"},
    },
  } as unknown as CombatDesignerGenerationRun;
  const task = skillTask({status: "FAILED", ...skillRunTaskDetails(run), run});
  const toast = taskToast(task);
  assert.equal(taskErrorText(task), reason);
  assert.match(taskPhaseText(task) ?? "", /技能机制/);
  assert.match(toast?.message ?? "", /技能机制.*模型响应超时.*91 秒.*3 次/);
  assert.equal(toast?.actionLabel, "查看失败诊断");
  assert.equal(toast?.href, taskWorkspaceHref(task));
  assert.equal(taskProposalHref(task), null);
  assert.ok(toast?.href);
  const params = new URL(toast.href, "http://localhost").searchParams;
  assert.equal(new URL(toast.href, "http://localhost").hash, "#generation-failure");
  assert.equal(params.get("view"), "repair");
  assert.equal(params.get("character_id"), "char_1");
  assert.equal(params.get("run_id"), run.run_id);
  assert.equal(params.get("draft_id"), "draft+2");
  const stored = serializeGenerationTasks([task]);
  assert.doesNotMatch(stored, /internal trace|ModelDeadlineExceededError|不应重复拼接/);
  const [restored] = parseStoredGenerationTasks(stored);
  assert.equal(taskWorkspaceHref(restored), toast?.href);
  assert.equal(taskErrorText(restored), reason);
});

test("a legacy deadline beats the generic failure category without guessing from elapsed time", () => {
  const run = {
    run_id: "run_1", status: "FAILED", current_stage: "skill_mechanics",
    error: {
      code: "COMBAT_SKILLKIT_AI_FAILED", reason_code: "PROVIDER_REQUEST_FAILED", stage: "skill_mechanics",
      message: "AI 技能组设计未完成；原草稿未修改，请查看安全诊断。",
      details: {exception_type: "ModelDeadlineExceededError", request_elapsed_ms: 91047, diagnostic: "internal trace"},
    },
    failure_summary: {category: "PROVIDER_REQUEST_FAILED", reason: "模型服务请求失败。"},
  } as unknown as CombatDesignerGenerationRun;
  const old = skillTask({status: "FAILED", errorMessage: run.error!.message, notified: true});
  assert.equal(needsSkillFailureRefresh(old), true);
  assert.equal(needsSkillFailureRefresh({...old, status: "CANCELLED"}), false);
  assert.equal(needsSkillFailureRefresh({...old, run}), false);
  const refreshFailed = {...old, pollError: "历史任务诊断暂时无法读取，原有失败记录已保留。"};
  assert.equal(taskErrorText(refreshFailed), refreshFailed.pollError);
  const legacy = skillTask({status: "FAILED", ...skillRunTaskDetails(run)});
  assert.equal(needsSkillFailureRefresh(legacy), false);
  assert.match(taskErrorText(legacy) ?? "", /超时/);
  assert.doesNotMatch(taskToast(legacy)?.message ?? "", /internal trace|模型服务请求失败|ModelDeadlineExceededError/);
  const otherFailure = {...run, error: {...run.error!, details: {request_elapsed_ms: 91047}}};
  assert.equal(skillRunTaskDetails(otherFailure).errorMessage, "模型服务请求失败。");
  assert.equal(skillRunTaskDetails({...run, status: "RUNNING", error: null}).errorMessage, null);
  const cancelled = skillTask({status: "CANCELLED"});
  assert.equal(taskWorkspaceHref(cancelled), "/skills?character_id=char_1&run_id=run_1&view=review");
  assert.match(taskToast(cancelled)?.message ?? "", /已取消/);
});

test("a saved inconclusive skill failure refreshes once and keeps the clarified mechanism diagnosis", () => {
  const old = skillTask({
    status: "FAILED", notified: true, generationContract: "combat_designer_v6_unified",
    generationMode: "runtime", canRegenerateSkill: true,
    errorMessage: "生成未完成，当前保存的诊断无法进一步确认具体原因。",
  });
  assert.equal(needsSkillFailureRefresh(old), true);
  assert.equal(needsSkillFailureRefresh({...old, currentStage: null}), false);
  assert.equal(needsSkillFailureRefresh({...old, status: "CANCELLED"}), false);
  assert.doesNotMatch(taskErrorText(old) ?? "", /无法进一步确认/);
  const reason = "同值重复字段已合并。7 个动作缺少触发时机，R 技能的免费释放与资源消耗冲突。";
  const run = {
    status: "FAILED", generation_contract: old.generationContract, generation_mode: old.generationMode,
    current_stage: "skill_mechanics", input_authoring_draft: {draft_id: "draft_1"},
    error: {reason_code: "JSON_DUPLICATE_KEY", details: {diagnostic: "internal trace"}},
    failure_summary: {reason, stage: "skill_mechanics", category: "MECHANISM_CONTRACT_INVALID"},
  } as unknown as CombatDesignerGenerationRun;
  const updated = {...old, run, ...skillRunTaskDetails(run)};
  assert.equal(needsSkillFailureRefresh(updated), false);
  assert.equal(taskErrorText(updated), reason);
  assert.ok(taskToast(updated)?.message.includes(reason));
  const stored = serializeGenerationTasks([updated]);
  assert.doesNotMatch(stored, /internal trace|JSON_DUPLICATE_KEY|无法进一步确认/);
  const [restored] = parseStoredGenerationTasks(stored);
  assert.ok(restored.kind === "skill_generation");
  assert.equal(needsSkillFailureRefresh(restored), false);
  assert.equal(taskErrorText(restored), reason);
  assert.match(taskWorkspaceHref(restored), /draft_id=draft_1.*#generation-failure/);
  assert.match(skillRegenerateHref(restored) ?? "", /#regenerate-skill-kit/);
});

test("a cached combined failure is refreshed and the task distinguishes the two checks", () => {
  const old = skillTask({
    status: "FAILED", generationContract: "combat_designer_v6_unified", generationMode: "runtime",
    currentStage: "skill_mechanics", canRegenerateSkill: true,
    errorMessage: "状态前置未找到；另有 7 项字段问题列在下方；自动修复后仍有未解决问题",
  });
  assert.equal(needsSkillFailureRefresh(old), true);
  assert.doesNotMatch(taskErrorText(old) ?? "", /状态前置未找到/);
  const run = {
    status: "FAILED", generation_contract: old.generationContract, current_stage: old.currentStage,
    failure_summary: {
      reason: "机制已通过离线校验。", affected_fields: [{}, {}], repair: {remaining_issues: [{}]},
      next_action: {kind: "OFFLINE_REPLAY", provider_call_may_occur: false},
    },
  } as unknown as CombatDesignerGenerationRun;
  const [updated] = parseStoredGenerationTasks(serializeGenerationTasks([{...old, ...skillRunTaskDetails(run)}]));
  assert.ok(updated.kind === "skill_generation");
  assert.equal(needsSkillFailureRefresh(updated), false);
  assert.match(taskErrorText(updated) ?? "", /初稿 2 项.*纠错稿 1 项/);
  assert.doesNotMatch(taskErrorText(updated) ?? "", /剩余问题|尚未解决|未通过|初稿 3 项/);
});

test("numeric recovery requires a validated response and a zero-call action, even at zero remaining budget", () => {
  const run = {
    run_id: "run_1", character_id: "char_1", status: "FAILED", generation_mode: "runtime",
    current_stage: "numeric_constellations", generation_contract: "combat_designer_v6_unified",
    input_authoring_draft: {draft_id: "draft_1", revision: 3}, provider_transport_budget: {remaining: 0},
    error: {details: {integrated_replay_ready: true, integrated_replay_growth_count: 2}},
    failure_summary: {
      stage: "numeric_constellations", reason: "可离线修复成长曲线。",
      next_action: {kind: "OFFLINE_REPLAY", provider_call_may_occur: false},
    },
  } as unknown as CombatDesignerGenerationRun;
  const task = skillTask({status: "FAILED", run, ...skillRunTaskDetails(run)});
  assert.equal(task.offlineRecovery, "available");
  const legacy = {...task, run: null, errorMessage: "纠错稿仍未通过。整份技能机制：旧诊断"};
  assert.equal(needsSkillFailureRefresh(legacy), true);
  assert.equal(needsSkillFailureRefresh({...legacy, errorMessage: task.errorMessage}), false);
  assert.equal(taskToast(task)?.actionLabel, "离线修复 · 不耗额度");
  assert.equal(skillRegenerateHref(task), null);
  assert.equal(skillRunTaskDetails({...run, error: null}).offlineRecovery, null);
  assert.equal(skillRunTaskDetails({...run, failure_summary: null}).offlineRecovery, null);
});

test("offline replay is a navigation choice, and a repaired pause never reads as another failure", () => {
  const run = {
    run_id: "run_1", character_id: "char_1", status: "FAILED", generation_mode: "runtime",
    current_stage: "skill_mechanics", generation_contract: "combat_designer_v6_unified",
    input_authoring_draft: {draft_id: "draft_1"},
    failure_summary: {
      stage: "skill_mechanics", reason: "重复字段已核对一致，保存的技能机制可以离线修复。",
      next_action: {kind: "OFFLINE_REPLAY", provider_call_may_occur: false},
    },
  } as unknown as CombatDesignerGenerationRun;
  const old = skillTask({status: "FAILED", run, ...skillRunTaskDetails(run)});
  const toast = taskToast(old);
  assert.equal(toast?.actionLabel, "离线修复 · 不耗额度");
  assert.equal(toast?.tone, "info");
  assert.match(toast?.href ?? "", /run_id=run_1.*draft_id=draft_1.*view=repair#generation-failure/);
  assert.equal(toast?.regenerateHref, null);
  assert.equal(taskStatusLabel(old), "可离线修复");
  const unsafe = {...run, failure_summary: {...run.failure_summary!, next_action: {
    ...run.failure_summary!.next_action, provider_call_may_occur: true,
  }}};
  assert.equal(skillRunTaskDetails(unsafe).offlineRecovery, null);
  assert.equal(skillRunTaskDetails({...run, effective_status: "INTERRUPTED_UNKNOWN"}).offlineRecovery, null);
  assert.equal(skillRunTaskDetails({...run, stop_after_stage: "skill_mechanics"}).offlineRecovery, null);

  const paused = {
    ...run, current_stage: "initial_numeric_design",
    error: {code: "COMBAT_SKILLKIT_OFFLINE_REPLAY_SUCCEEDED"},
    failure_summary: {
      stage: "initial_numeric_design", reason: "技能机制已离线修复，未调用模型。",
      next_action: {kind: "EXPLICIT_RESUME", provider_call_may_occur: true},
    },
  } as unknown as CombatDesignerGenerationRun;
  const repaired = skillTask({status: "FAILED", run: paused, ...skillRunTaskDetails(paused)});
  const [restored] = parseStoredGenerationTasks(serializeGenerationTasks([repaired]));
  assert.equal(taskStatusLabel(restored), "已离线修复");
  assert.equal(taskToast(restored)?.tone, "success");
  assert.equal(taskToast(restored)?.actionLabel, "前往数值设计");
  assert.doesNotMatch(taskToast(restored)?.message ?? "", /失败/);
  assert.equal(taskToast(restored)?.regenerateHref, null);
  assert.equal(skillRunTaskDetails({...paused, status: "RUNNING"}).offlineRecovery, null);
});

test("a legacy duplicate key alone identifies repetition but cannot establish a conflict", () => {
  const run = {
    status: "FAILED", current_stage: "skill_mechanics",
    error: {reason_code: "JSON_DUPLICATE_KEY", details: {diagnostic: "internal trace"}},
    failure_summary: {category: "UNKNOWN", reason: "生成未完成，当前保存的诊断无法进一步确认具体原因。"},
  } as unknown as CombatDesignerGenerationRun;
  const details = skillRunTaskDetails(run);
  assert.match(details.errorMessage ?? "", /重复字段/);
  assert.doesNotMatch(details.errorMessage ?? "", /冲突|已合并|无法进一步确认|internal trace/);
  assert.equal(needsSkillFailureRefresh(skillTask({status: "FAILED", ...details})), false);
  const reason = "同一动作的类型字段有两个不同的值，无法安全合并。";
  const conflict = {...run, failure_summary: {...run.failure_summary!, reason}};
  assert.equal(skillRunTaskDetails(conflict).errorMessage, reason);
});

test("a failed submission has no Run to diagnose and an unknown exception is never copied into a toast", () => {
  const submission = skillTask({status: "FAILED", currentStage: null, draftId: "local", errorMessage: "提交失败。"});
  assert.equal(taskToast(submission)?.actionLabel, "返回工作区");
  assert.equal(taskWorkspaceHref(submission), "/skills?character_id=char_1&draft_id=local&view=generation");
  const failed = {
    status: "FAILED", current_stage: "skill_mechanics",
    error: {
      code: "COMBAT_SKILLKIT_AI_FAILED", reason_code: "PROVIDER_REQUEST_FAILED", stage: "skill_mechanics",
      message: "internal error details", details: {exception_type: "InternalProviderError"},
    },
  } as unknown as CombatDesignerGenerationRun;
  const task = skillTask({status: "FAILED", ...skillRunTaskDetails(failed)});
  assert.doesNotMatch(taskToast(task)?.message ?? "", /internal error details|InternalProviderError/);
  assert.doesNotMatch(serializeGenerationTasks([task]), /internal error details|InternalProviderError/);
});

test("generation task storage keeps only compact metadata and never full proposals or run payloads", () => {
  const secret = "sk-should-never-be-persisted";
  const task = characterTask({
    status: "SUCCEEDED",
    saveState: "failed",
    proposalId: "proposal_saved",
    proposalName: "合成角色",
    error: {
      code: "LIVE_EXECUTION_FAILED",
      message: "安全失败",
      stage: "planner",
      retryable: true,
      details: {authorization: secret, brief: "私有需求正文"},
      audit: null,
    },
  });
  const compact = compactTaskForStorage(task) as Record<string, unknown>;
  assert.equal("details" in compact, false);
  assert.equal(JSON.stringify(compact).includes(secret), false);
  assert.equal(JSON.stringify(compact).includes("私有需求正文"), false);
  assert.equal(compact.proposalId, "proposal_saved");

  const skill = skillTask({
    status: "SUCCEEDED",
    run: {
      run_id: "run_1",
      brief: "私有需求正文",
      final_kit: {skills: {q: {name: "秘密技能"}}},
    } as unknown as CombatDesignerGenerationRun,
  });
  const serialized = serializeGenerationTasks([task, skill]);
  assert.equal(serialized.includes("final_kit"), false);
  assert.equal(serialized.includes("brief"), false);
  assert.equal(serialized.includes("私有需求正文"), false);
  assert.equal(serialized.includes(secret), false);

  const restored = parseStoredGenerationTasks(serialized);
  assert.equal(restored.length, 2);
  const restoredCharacter = restored.find((item) => item.kind !== "skill_generation") as CharacterGenerationTask;
  assert.equal(restoredCharacter.proposalId, "proposal_saved");
  assert.equal(restoredCharacter.error?.message, "安全失败");
  const restoredSkill = restored.find((item) => item.kind === "skill_generation") as SkillGenerationTask;
  assert.equal(restoredSkill.run, null);
  assert.equal(restoredSkill.runId, "run_1");
});

test("generation task storage handles corrupted or unsupported payloads and bounds size", () => {
  assert.deepEqual(parseStoredGenerationTasks(null), []);
  assert.deepEqual(parseStoredGenerationTasks("{bad json"), []);
  assert.deepEqual(parseStoredGenerationTasks(JSON.stringify({schema_version: 99, tasks: []})), []);
  const many = Array.from({length: MAX_STORED_GENERATION_TASKS + 5}, (_, index) =>
    characterTask({
      taskId: characterTaskId("character_generation", `req_${index}`),
      requestId: `req_${index}`,
      createdAt: index,
    }));
  const restored = parseStoredGenerationTasks(serializeGenerationTasks(many));
  assert.equal(restored.length, MAX_STORED_GENERATION_TASKS);
  assert.equal(restored[0].createdAt, MAX_STORED_GENERATION_TASKS + 4);
  assert.ok(GENERATION_TASKS_STORAGE_KEY.includes("generation-tasks"));
});

test("live job and skill status mappings preserve cancellation, interruption and unknown states", () => {
  const base: LiveJobStatusResponse = {
    schema_version: "web-live-job/0.2",
    job_id: "job_1",
    kind: "character_generation",
    status: "RUNNING",
    provider: "fake",
    model: "fake",
    elapsed_ms: 10,
    current_phase: "concept_search",
    result: null,
    error: null,
  };
  assert.equal(characterStatusFromLiveJob({...base, status: "PENDING"}), "PENDING");
  assert.equal(characterStatusFromLiveJob({...base, status: "SUCCEEDED"}), "SUCCEEDED");
  assert.equal(characterStatusFromLiveJob({...base, status: "CANCELLED"}), "CANCELLED");
  assert.equal(characterStatusFromLiveJob({
    ...base,
    status: "FAILED",
    error: {code: "LIVE_EXECUTION_CANCELLED", message: "cancelled", stage: "live_execution", retryable: false, details: {}, audit: null},
  }), "CANCELLED");
  assert.equal(characterStatusFromLiveJob({
    ...base,
    status: "FAILED",
    error: {code: "PROVIDER_FAILURE", message: "failed", stage: "provider", retryable: true, details: {}, audit: null},
  }), "FAILED");
  assert.equal(skillStatusFromRun({
    run_id: "run_1",
    status: "INTERRUPTED_UNKNOWN",
  } as CombatDesignerGenerationRun), "INTERRUPTED_UNKNOWN");
  assert.equal(skillStatusFromRun({run_id: "run_1", status: "QUEUED"} as CombatDesignerGenerationRun), "PENDING");
});

test("task labels show real phases and elapsed time without inventing percentages", () => {
  assert.equal(characterPhaseLabel("planner"), "规划设定与命名");
  assert.equal(characterPhaseLabel("unknown_real_phase"), "unknown_real_phase");
  assert.equal(skillStageLabel("skill_mechanics"), "技能机制展开");
  assert.equal(characterPhaseLabel(null), null);
  assert.equal(formatTaskElapsed(0), "0:00");
  assert.equal(formatTaskElapsed(61_000), "1:01");
  assert.equal(formatTaskElapsed(-5), "0:00");
  const running = characterTask({createdAt: 1000, finishedAt: null});
  assert.equal(taskElapsedMs(running, 62_000), 61_000);
  const done = characterTask({createdAt: 1000, finishedAt: 31_000});
  assert.equal(taskElapsedMs(done, 999_999), 30_000);
  const text = `${taskStatusLabel(running)} ${taskPhaseText(running)} ${formatTaskElapsed(taskElapsedMs(running, 62_000))}`;
  assert.equal(text.includes("%"), false);
  assert.match(text, /规划设定与命名/);
  assert.match(text, /生成中/);
});

test("task actions only offer cancel for explicit active jobs and keep manual retry save available", () => {
  assert.equal(canCancelTask(characterTask({status: "RUNNING"})), true);
  assert.equal(canCancelTask(characterTask({status: "PENDING"})), true);
  assert.equal(canCancelTask(characterTask({status: "SUCCEEDED"})), false);
  assert.equal(canCancelTask(characterTask({status: "RUNNING", jobId: null})), false);
  assert.equal(canCancelTask(skillTask({status: "RUNNING"})), true);
  assert.equal(canCancelTask(skillTask({status: "RUNNING", cancelRequested: true})), false);
  assert.equal(canCancelTask(skillTask({status: "SUCCEEDED"})), false);
  const failedSave = characterTask({status: "SUCCEEDED", saveState: "failed"});
  assert.equal(canRetryCharacterSave(failedSave), true);
  assert.equal(canRetryCharacterSave(characterTask({status: "SUCCEEDED", saveState: "saved"})), false);
  assert.equal(canRetryCharacterSave(characterTask({status: "SUCCEEDED", saveState: "not_required"})), false);
  assert.equal(canRetryCharacterSave(skillTask()), false);

  const resumable = characterTask({
    status: "FAILED",
    failedStage: "planner",
    resumeAvailable: true,
    resumeStage: "planner",
  });
  assert.equal(canResumeCharacterTask(resumable), true);
  assert.equal(canResumeCharacterTask(characterTask({status: "FAILED"})), false);
  assert.equal(canResumeCharacterTask(characterTask({status: "FAILED", resumeAvailable: true, jobId: null})), false);
  assert.equal(canResumeCharacterTask(characterTask({status: "FAILED", kind: "character_edit_suggestion", resumeAvailable: true})), false);
  assert.equal(canResumeCharacterTask(characterTask({status: "RUNNING", resumeAvailable: true})), false);
  const confirmable = characterTask({
    status: "FAILED",
    jobId: "job_confirm",
    fallbackConfirmationRequired: true,
    failover: {
      state: "CONFIRMATION_REQUIRED",
      stage: "concept_selector",
      trigger: "REASONING_BUDGET_EXHAUSTED",
      trigger_label: "推理预算耗尽",
      primary_provider: "opencode_go",
      primary_model: "deepseek-v4.1-flash",
      fallback_provider: "deepseek",
      fallback_model: "deepseek-v4-pro",
      reason: "推理预算耗尽",
      primary_failure_code: "REASONING_BUDGET_EXHAUSTED",
      fallback_failure_code: null,
      confirmation_required: true,
    },
  });
  assert.equal(canConfirmCharacterFallback(confirmable), true);
  assert.equal(canConfirmCharacterFallback(characterTask({status: "FAILED", fallbackConfirmationRequired: false})), false);
  const restoredConfirmable = parseStoredGenerationTasks(serializeGenerationTasks([confirmable]))[0] as CharacterGenerationTask;
  assert.equal(restoredConfirmable.fallbackConfirmationRequired, true);
  assert.equal(restoredConfirmable.failover?.trigger, "REASONING_BUDGET_EXHAUSTED");
  assert.equal(restoredConfirmable.failover?.fallback_model, "deepseek-v4-pro");
  const restored = parseStoredGenerationTasks(serializeGenerationTasks([resumable]))[0] as CharacterGenerationTask;
  assert.equal(restored.failedStage, "planner");
  assert.equal(restored.resumeAvailable, true);
  assert.equal(restored.resumeStage, "planner");
});

test("workspace and proposal links choose persisted records and run-scoped routes", () => {
  const saved = characterTask({status: "SUCCEEDED", saveState: "saved", proposalId: "proposal_abc"});
  assert.equal(taskWorkspaceHref(saved), "/studio");
  assert.equal(taskProposalHref(saved), "/studio?proposal=proposal_abc");
  const edit = characterTask({
    kind: "character_edit_suggestion",
    targetCharacterId: "char_1",
    targetProposalId: "edit_1",
  });
  assert.equal(taskWorkspaceHref(edit), "/studio?canon_character=char_1");
  assert.equal(taskProposalHref(edit), "/studio?proposal=edit_1");
  const skill = skillTask({status: "SUCCEEDED"});
  assert.equal(taskWorkspaceHref(skill), "/skills?character_id=char_1&run_id=run_1&view=review");
  assert.equal(taskProposalHref(skill), "/skills?character_id=char_1&run_id=run_1&view=review");
  const activeSkill = skillTask({status: "RUNNING"});
  assert.equal(taskWorkspaceHref(activeSkill), "/skills?character_id=char_1&run_id=run_1&view=generation");
  assert.equal(taskTitle(saved), "角色生成");
  assert.equal(taskTitle(skill), "技能生成 · 测试角色");
});

test("cleanup removes terminal display records but preserves active and in-progress save tasks", () => {
  const active = characterTask({taskId: "active", status: "RUNNING"});
  const saving = characterTask({
    taskId: "saving",
    status: "SUCCEEDED",
    saveState: "saving",
    requestId: "saving",
  });
  const failed = characterTask({taskId: "failed", status: "FAILED", requestId: "failed"});
  const interrupted = skillTask({taskId: "interrupted", runId: "run_bad", status: "INTERRUPTED_UNKNOWN"});
  const skillRunning = skillTask({taskId: "skill_running", runId: "run_running", status: "RUNNING"});
  assert.equal(isFinishedForCleanup(active), false);
  assert.equal(isFinishedForCleanup(saving), false);
  assert.equal(isFinishedForCleanup(failed), true);
  assert.equal(isFinishedForCleanup(interrupted), true);
  const remaining = removeFinishedTasks([active, saving, failed, interrupted, skillRunning]);
  assert.deepEqual(remaining.map((task) => task.taskId).sort(), ["active", "saving", "skill_running"]);
});
