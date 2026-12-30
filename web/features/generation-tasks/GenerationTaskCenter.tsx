"use client";

import Link from "next/link";
import {useCallback, useEffect, useMemo, useRef, useState} from "react";

import {useGenerationTasks} from "./GenerationTaskProvider";
import {
  canCancelTask,
  canConfirmCharacterFallback,
  canResumeCharacterTask,
  canRetryCharacterSave,
  formatTaskElapsed,
  isFinishedForCleanup,
  isTerminalTask,
  skillRegenerateHref,
  taskElapsedMs,
  taskErrorText,
  taskPhaseText,
  taskProposalHref,
  taskStatusLabel,
  taskTitle,
  taskWorkspaceHref,
  taskWorkspaceLabel,
  type GenerationTask,
} from "./generation-task-state";

function TaskWorkspaceLink({href, label, primary, onClick}: {href: string; label: string; primary?: boolean; onClick: () => void}) {
  // The skill editor restores the selected draft and Run at mount. A Next
  // query-only transition can leave the previous editor and its hidden panel mounted.
  const WorkspaceLink = href.endsWith("#generation-failure") ? "a" : Link;
  const linkClass = primary ? "generation-task-action generation-task-action-primary" : "generation-task-action";
  return <WorkspaceLink href={href} className={linkClass} onClick={onClick}>{label}</WorkspaceLink>;
}

function RegenerateSkillLink({href, onClick}: {href?: string | null; onClick: () => void}) {
  if (!href) return null;
  return <a href={href} className="generation-task-action generation-task-action-primary" onClick={onClick}>
    重新生成 · 新一轮 6 次
  </a>;
}

function TaskItem({
  task,
  now,
  onClosePanel,
  onCancel,
  onResume,
  onConfirmFallback,
  onDismissFallback,
  onRetrySave,
  onRemove,
}: {
  task: GenerationTask;
  now: number;
  onClosePanel: () => void;
  onCancel: (taskId: string) => void;
  onResume: (taskId: string) => void;
  onConfirmFallback: (taskId: string) => void;
  onDismissFallback: (taskId: string) => void;
  onRetrySave: (taskId: string) => void;
  onRemove: (taskId: string) => void;
}) {
  const taskId = task.taskId;
  const workspaceHref = taskWorkspaceHref(task);
  const proposalHref = taskProposalHref(task);
  const phase = taskPhaseText(task);
  const errorText = taskErrorText(task);
  const recovery = task.kind === "skill_generation" && task.status === "FAILED" && task.offlineRecovery;
  const cancellable = canCancelTask(task);
  const resumable = canResumeCharacterTask(task);
  const confirmFallback = canConfirmCharacterFallback(task);
  const retryable = canRetryCharacterSave(task);
  const failover = task.kind !== "skill_generation" ? task.failover ?? null : null;
  const failoverText = failover && failover.state !== "CONFIRMATION_REQUIRED"
    ? failover.state === "FAILED"
      ? `主备模型均失败：${failover.reason ?? failover.trigger_label ?? "已停止，未循环切换"}`
      : failover.state === "COMPLETED"
        ? `已完成故障切换：${failover.trigger_label ?? failover.trigger ?? ""} → ${failover.fallback_provider ?? ""} / ${failover.fallback_model ?? ""}`
        : `主模型 ${failover.primary_provider ?? ""} / ${failover.primary_model ?? ""} 失败（${failover.trigger_label ?? failover.trigger ?? "故障"}），正在切换至备用模型 ${failover.fallback_provider ?? ""} / ${failover.fallback_model ?? ""} 重新执行`
    : null;
  const removable = isFinishedForCleanup(task);
  const elapsed = formatTaskElapsed(taskElapsedMs(task, now));
  const cancelRequested = task.kind === "skill_generation" && task.cancelRequested === true;
  const showProposal = Boolean(proposalHref) && (
    task.kind !== "skill_generation" ? Boolean(task.proposalId || task.targetProposalId) : isTerminalTask(task)
  );
  return (
    <li
      className="generation-task-item"
      data-testid="generation-task-item"
      data-task-id={task.taskId}
      data-task-kind={task.kind}
      data-task-status={task.status}
    >
      <div className="generation-task-item-head">
        <strong>{taskTitle(task)}</strong>
        <span className={`generation-task-status generation-task-status-${recovery || task.status.toLowerCase()}`}>
          {taskStatusLabel(task)}
        </span>
      </div>
      <div className="generation-task-meta">
        {phase && <span>{phase}</span>}
        <span>耗时 {elapsed}</span>
      </div>
      {failoverText && <p className="generation-task-hint" role="note">{failoverText}</p>}
      {confirmFallback && failover && (
        <p className="generation-task-hint" role="note">
          主模型失败（{failover.trigger_label ?? failover.trigger ?? "故障"}）：
          {failover.primary_provider ?? "主模型"} / {failover.primary_model ?? ""} → 备用模型 {failover.fallback_provider ?? ""} / {failover.fallback_model ?? ""}。尚未调用备用模型。
        </p>
      )}
      {errorText && <p className={recovery ? "generation-task-hint" : "generation-task-error"} role="note">{errorText}</p>}
      <div className="generation-task-actions">
        <RegenerateSkillLink href={skillRegenerateHref(task)} onClick={onClosePanel} />
        <TaskWorkspaceLink href={workspaceHref} onClick={onClosePanel} primary={Boolean(recovery)} label={taskWorkspaceLabel(task)} />
        {showProposal && proposalHref && (
          <Link href={proposalHref} className="generation-task-action" onClick={onClosePanel}>
            查看提案
          </Link>
        )}
        {cancellable && (
          <button
            type="button"
            className="generation-task-action generation-task-action-danger"
            onClick={() => onCancel(task.taskId)}
          >
            取消
          </button>
        )}
        {cancelRequested && !cancellable && <span className="generation-task-hint">已请求停止后续阶段</span>}
        {confirmFallback && (
          <>
            <button
              type="button"
              className="generation-task-action"
              onClick={() => onConfirmFallback(task.taskId)}
            >
              使用备用模型继续
            </button>
            <button
              type="button"
              className="generation-task-action generation-task-action-danger"
              onClick={() => onDismissFallback(task.taskId)}
            >
              取消本次生成
            </button>
          </>
        )}
        {resumable && !confirmFallback && (
          <button
            type="button"
            className="generation-task-action"
            onClick={() => onResume(taskId)}
          >
            从失败阶段继续
          </button>
        )}
        {retryable && (
          <button
            type="button"
            className="generation-task-action"
            onClick={() => onRetrySave(task.taskId)}
          >
            重试保存
          </button>
        )}
        {removable && (
          <button
            type="button"
            className="generation-task-action"
            onClick={() => onRemove(task.taskId)}
          >
            清理记录
          </button>
        )}
      </div>
    </li>
  );
}

export function GenerationTaskCenter() {
  const {
    tasks,
    toasts,
    cancelTask,
    resumeCharacterTask,
    confirmCharacterFallback,
    dismissCharacterFallback,
    retryTaskProposalSave,
    removeTask,
    clearFinishedTasks,
    dismissToast,
  } = useGenerationTasks();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const [now, setNow] = useState(() => Date.now());
  const hasActive = useMemo(() => tasks.some((task) => !isTerminalTask(task)), [tasks]);
  const finishedCount = useMemo(() => tasks.filter(isFinishedForCleanup).length, [tasks]);
  const closePanel = useCallback(() => {
    setOpen(false);
    trigger.current?.focus();
  }, []);

  useEffect(() => {
    if (!open && !hasActive) return;
    const interval = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(interval);
  }, [hasActive, open]);

  useEffect(() => {
    if (!open) return;
    closeButton.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") closePanel();
    };
    // The task panel is nonmodal. Let the next control keep focus when leaving it.
    const dismissOutside = (event: Event) => {
      if (!(event.target instanceof Node)) return;
      if (panel.current?.contains(event.target) || trigger.current?.contains(event.target)) return;
      setOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", dismissOutside);
    document.addEventListener("focusin", dismissOutside);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", dismissOutside);
      document.removeEventListener("focusin", dismissOutside);
    };
  }, [closePanel, open]);

  const handleCancel = (taskId: string) => {
    void cancelTask(taskId);
  };

  const handleRetrySave = (taskId: string) => {
    void retryTaskProposalSave(taskId);
  };

  const handleResume = (taskId: string) => {
    void resumeCharacterTask(taskId);
  };

  const handleConfirmFallback = (taskId: string) => {
    void confirmCharacterFallback(taskId);
  };

  const handleDismissFallback = (taskId: string) => {
    void dismissCharacterFallback(taskId);
  };

  return (
    <>
      <div className="sidebar-top">
        <div className="sidebar-brand">沿街 <span>Studio</span></div>
        <button
          ref={trigger}
          type="button"
          className={`generation-task-trigger${hasActive ? " is-active" : ""}`}
          aria-label="生成任务"
          aria-expanded={open}
          aria-controls="generation-task-panel"
          onClick={() => setOpen((value) => !value)}
        >
          <span className="generation-task-bracket" aria-hidden="true">[</span>生成任务 <span className="generation-task-count">{tasks.length}</span><span className="generation-task-bracket" aria-hidden="true">]</span>
        </button>
      </div>
      {open && (
        <section
          id="generation-task-panel"
          ref={panel}
          className="generation-task-panel"
          role="dialog"
          aria-label="生成任务中心"
          data-testid="generation-task-center"
        >
          <header className="generation-task-panel-head">
            <h2>生成任务</h2>
            <button ref={closeButton} type="button" className="button-ghost" onClick={closePanel} aria-label="关闭生成任务中心">
              关闭
            </button>
          </header>
          <div className="generation-task-panel-toolbar">
            <span>{tasks.length === 0 ? "当前没有生成任务。" : `共 ${tasks.length} 项任务`}</span>
            {finishedCount > 0 && (
              <button type="button" className="button-secondary" onClick={clearFinishedTasks}>
                清理已完成
              </button>
            )}
          </div>
          {tasks.length === 0 ? (
            <p className="generation-task-empty">提交生成请求后，可在这里查看进度和结果。</p>
          ) : (
            <ul className="generation-task-list">
              {tasks.map((task) => (
                <TaskItem
                  key={task.taskId}
                  task={task}
                  now={now}
                  onClosePanel={() => setOpen(false)}
                  onCancel={handleCancel}
                  onResume={handleResume}
                  onConfirmFallback={handleConfirmFallback}
                  onDismissFallback={handleDismissFallback}
                  onRetrySave={handleRetrySave}
                  onRemove={removeTask}
                />
              ))}
            </ul>
          )}
        </section>
      )}
      {toasts.length > 0 && (
        <div className="generation-task-toasts" aria-live="polite">
          {toasts.map((toast) => (
            <div
              key={toast.id}
              className={`generation-task-toast generation-task-toast-${toast.tone}`}
              role="status"
              data-testid="generation-task-toast"
            >
              <p>{toast.message}</p>
              <div className="generation-task-toast-actions">
                <RegenerateSkillLink href={toast.regenerateHref} onClick={() => dismissToast(toast.id)} />
                {toast.href && toast.actionLabel && (
                  <TaskWorkspaceLink href={toast.href} label={toast.actionLabel} onClick={() => dismissToast(toast.id)} />
                )}
                <button
                  type="button"
                  className="generation-task-action"
                  onClick={() => dismissToast(toast.id)}
                  aria-label="关闭通知"
                >
                  关闭
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
