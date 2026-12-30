import {useEffect, useRef} from "react";

import type {CombatDesignerGenerationRun, CombatProviderBudgetStatus} from "../../lib/api/combat-designer-types";
import {skillOfflineRecovery} from "../generation-tasks/generation-task-state";
import {canOfferGenerationResume, generationRequestBudget} from "./workflow";

type Props = {
  run: CombatDesignerGenerationRun;
  characterName: string;
  provider: CombatProviderBudgetStatus | null;
  blockedReason: string | null;
  busy: boolean;
  onRegenerate: () => void;
  onResume: (reuseSkills?: boolean) => void;
  onReplay?: () => void;
};

/** Only a user confirmation can submit a fresh, separately budgeted request. */
export function FullKitFailureActions({
  run, characterName, provider, blockedReason, busy, onRegenerate, onResume, onReplay,
}: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const limit = provider?.max_transport_attempts ?? 6;
  const previous = generationRequestBudget(run);
  const localStep = run.current_stage === "compile" || run.current_stage === "mechanism_validation";
  const canContinue = canOfferGenerationResume(run) && (localStep || previous.remaining > 0);
  const continueLabel = localStep ? "原任务 · 无需模型请求" : `原任务 · 剩 ${previous.remaining} 次`;
  const timedOut = run.failure_summary?.category === "PROVIDER_TIMEOUT";
  const recovery = skillOfflineRecovery(run);
  const reuse = timedOut && previous.remaining >= 2 ? run.reusable_skills : undefined;
  const resumeLabel = recovery === "repaired" ? "继续数值设计" : "从中断处继续";
  const revision = run.input_authoring_draft?.revision;

  useEffect(() => {
    // The task center links to the confirmation, never to an authorized POST.
    // Consume this fragment once, after restoring the exact failed Run.
    const openFromFragment = () => {
      const url = new URL(window.location.href);
      if (url.hash !== "#regenerate-skill-kit" || url.searchParams.get("run_id") !== run.run_id) return;
      if (url.searchParams.get("character_id") !== run.character_id) return;
      url.hash = "";
      window.history.replaceState(window.history.state, "", url.pathname + url.search);
      if (!dialog.current?.open) dialog.current?.showModal();
    };
    openFromFragment();
    // Reopening the same task after cancelling only changes the fragment.
    window.addEventListener("hashchange", openFromFragment);
    return () => window.removeEventListener("hashchange", openFromFragment);
  }, [run.run_id, run.character_id]);

  const resumeButton = <button type="button" className={recovery === "repaired" ? "button-primary" : "button-secondary"}
    aria-label={resumeLabel} aria-describedby="full-kit-existing-budget"
    disabled={busy || !canContinue || Boolean(blockedReason)} onClick={() => onResume()}>
    {resumeLabel} <span id="full-kit-existing-budget">{continueLabel}</span>
  </button>;

  return <div className="full-kit-recovery" data-testid="full-kit-recovery">
    {reuse && <p>上一轮「{reuse.concept_name}」的技能已通过校验。复用会一起切换核心玩法和技能，直接设计数值和命座。{canContinue && "想保留这轮构思，请选“从中断处继续”。"}</p>}
    <div className="full-kit-recovery-actions">
      {reuse && <button type="button" className="button-primary" disabled={busy || Boolean(blockedReason)}
        onClick={() => onResume(true)} aria-label="复用上次技能继续">
        复用上次技能继续 <span>原任务 · 剩 {previous.remaining} 次</span>
      </button>}
      {recovery === "available" && <button type="button" className="button-primary" disabled={busy || !onReplay} onClick={onReplay}>
        离线修复 · 不耗额度
      </button>}
      {(recovery || reuse) && resumeButton}
      <button type="button" className={recovery || reuse ? "button-secondary" : "button-primary"} aria-label="重新生成" aria-describedby="full-kit-fresh-budget"
        disabled={busy || Boolean(blockedReason)} onClick={() => dialog.current?.showModal()}>
        重新生成 <span id="full-kit-fresh-budget">从零开始 · 新任务 · {limit} 次</span>
      </button>
      {!recovery && !reuse && resumeButton}
    </div>
    {blockedReason && !busy && <p role="status">{onReplay && "需要模型的操作暂不可用。"}{blockedReason}</p>}
    {!run.resume_available && !recovery && !reuse && <p>原任务已无法继续，重新生成会保留原任务记录。</p>}
    <dialog ref={dialog} className="full-kit-restart-dialog" aria-labelledby="full-kit-restart-title">
      <h3 id="full-kit-restart-title">重新生成{characterName}的完整技能组？</h3>
      <p>沿用上次的设计要求{revision ? `和第 ${revision} 版草稿` : ""}，从核心玩法开始，重新生成技能、数值、成长和命座。审核采纳前不会改动草稿。</p>
      <div className="full-kit-budget-comparison">
        <div><span>新任务</span><strong>可用 {limit} 次请求</strong></div>
        <div><span>原任务</span><strong>保留剩余 {previous.remaining} 次</strong></div>
      </div>
      <p>{provider ? `${provider.provider} / ${provider.model}` : "模型服务"} 按实际用量计费，重试和自动纠错也计入这 {limit} 次请求。{timedOut && "上次超时的请求也可能产生费用，请先核对用量。"}</p>
      {blockedReason && <p role="alert">{blockedReason}</p>}
      <footer>
        <button type="button" className="button-secondary" onClick={() => dialog.current?.close()}>取消</button>
        <button type="button" className="button-primary" disabled={busy || Boolean(blockedReason)}
          onClick={() => {
            dialog.current?.close();
            onRegenerate();
          }}>确认重新生成</button>
      </footer>
    </dialog>
  </div>;
}
