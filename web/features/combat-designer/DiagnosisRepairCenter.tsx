"use client";

import {useMemo, useState} from "react";

import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import {DraftAiFill, type DraftFillController} from "./DraftAiFill";
import {
  buildRepairCenterModel,
  issueSection,
  skillLabel,
  type RepairCenterSection,
  type RepairCenterStatus,
  type RepairDiagnostic,
  type CurrentDraftValidation,
} from "./diagnostics";

type RepairEvent = {status: RepairCenterStatus; message: string};

const scopeLabels: Record<RepairDiagnostic["scope"], string> = {
  CURRENT_DRAFT: "当前草稿校验",
  FAILED_PROPOSAL: "生成提案诊断",
  SYSTEM: "系统诊断",
  MECHANISM_GAP: "机制能力状态",
  REPAIR_HISTORY: "本任务历史记录",
};

export function DiagnosisRepairCenter({
  run,
  onClose,
  selectedIssueId,
  onIssueSelected,
  onLocate,
  onManualRepair,
  onAiRepair,
  onOpenDraftRepair,
  draftFill,
  repairEvents,
  capabilityGaps = [],
  gapReadMessage,
  currentDraftValidation = null,
}: {
  run: CombatDesignerGenerationRun;
  onClose: () => void;
  selectedIssueId: string | null;
  onIssueSelected: (issueId: string) => void;
  onLocate: (issue: RepairDiagnostic) => void;
  onManualRepair: (issue: RepairDiagnostic) => void;
  onAiRepair?: (issue: RepairDiagnostic) => void;
  onOpenDraftRepair?: (issue: RepairDiagnostic) => void;
  draftFill: DraftFillController | null;
  repairEvents: Record<string, RepairEvent>;
  capabilityGaps?: Array<Record<string, unknown>>;
  gapReadMessage?: string | null;
  currentDraftValidation?: CurrentDraftValidation | null;
}) {
  const model = useMemo(() => buildRepairCenterModel(run, capabilityGaps, currentDraftValidation), [run, capabilityGaps, currentDraftValidation]);
  const automaticIssues = model.issues.filter((issue) => issue.repairStatus.includes("自动纠错") || ["SUCCEEDED", "IN_PROGRESS"].includes(issue.repairStatus));
  const gapIssues = model.issues.filter((issue) => issueSection(issue) === "gaps");
  const openIssues = model.issues.filter((issue) => issue.scope !== "MECHANISM_GAP" && issue.scope !== "REPAIR_HISTORY"
    && !issue.repairStatus.includes("已尝试并通过阶段校验")
    && issue.repairStatus !== "SUCCEEDED");
  const firstOpenIssue = openIssues[0];
  const focusedIssue = selectedIssueId
    ? [...model.issues, ...model.history].find((issue) => issue.id === selectedIssueId)
    : null;
  const selectionKey = `${run.run_id}:${openIssues.length}:${firstOpenIssue?.id ?? ""}:${selectedIssueId ?? ""}`;
  const defaultSection: RepairCenterSection = focusedIssue ? issueSection(focusedIssue) : "open";
  const defaultSelection = {
    section: defaultSection,
    selectedId: focusedIssue?.id ?? firstOpenIssue?.id ?? "",
    selectedGroupId: focusedIssue
      ? model.groups.find((group) => group.issueIds.includes(focusedIssue.id))?.id ?? null
      : null,
  };
  const [selectionState, setSelectionState] = useState({key: selectionKey, ...defaultSelection});
  const selection = selectionState.key === selectionKey
    ? selectionState
    : {key: selectionKey, ...defaultSelection};
  const {section, selectedId, selectedGroupId} = selection;
  const updateSelection = (patch: Partial<Omit<typeof selection, "key">>) => {
    setSelectionState((current) => {
      const base = current.key === selectionKey ? current : {key: selectionKey, ...defaultSelection};
      return {...base, ...patch};
    });
  };
  const setSection = (value: RepairCenterSection) => updateSelection({section: value});
  const setSelectedId = (value: string) => updateSelection({selectedId: value});
  const setSelectedGroupId = (value: string | null) => updateSelection({selectedGroupId: value});

  const currentGroup = model.groups.find((group) => group.id === selectedGroupId) ?? null;
  const visibleIssues = section === "open"
    ? openIssues
    : section === "automatic"
      ? automaticIssues
      : section === "gaps"
        ? gapIssues
        : model.history;
  const currentIssue = [...model.issues, ...model.history].find((issue) => issue.id === selectedId)
    ?? (section === "history" ? model.history[0] : visibleIssues[0]);
  const groupedIds = new Set(model.groups.flatMap((group) => group.issueIds));
  const draftRepair = currentIssue?.scope === "CURRENT_DRAFT" ? onOpenDraftRepair : undefined;
  const fillIssue = currentIssue?.scope === "CURRENT_DRAFT" && draftFill
    ? draftFill.issues.find(issue => issue.field_path === currentIssue.technicalDetails.field_path
      && issue.rule_code === currentIssue.technicalDetails.rule_code)
    : undefined;
  const suggestSkill = !draftRepair && currentIssue
    && ["FAILED_PROPOSAL", "CURRENT_DRAFT"].includes(currentIssue.scope)
    && ["stage_b", "authoring"].includes(currentIssue.target.source)
    && currentIssue.target.slot
    && currentIssue.repairEligibility !== "SYSTEM_ONLY"
    && currentIssue.repairEligibility !== "NONE" ? onAiRepair : undefined;

  function selectIssue(issue: RepairDiagnostic) {
    setSelectedGroupId(null);
    setSelectedId(issue.id);
    setSection(issueSection(issue));
    onIssueSelected(issue.id);
  }

  function targetLabel(issue: RepairDiagnostic): string {
    if (issue.scope === "CURRENT_DRAFT" && issue.target.kind === "task") {
      return issue.target.fieldPath === "core_concept" ? "核心玩法" : "草稿内容";
    }
    if (issue.target.source === "task") return "任务级问题";
    if (issue.target.slot) {
      const skill = skillLabel(issue.target.slot);
      if (issue.target.kind === "action" && issue.target.index !== undefined) return `${skill} · 第 ${issue.target.index + 1} 个动作`;
      if (issue.target.kind === "condition" && issue.target.index !== undefined) return `${skill} · 第 ${issue.target.index + 1} 个触发条件`;
      return skill;
    }
    if (issue.target.kind === "constellation" && issue.target.index !== undefined) return `C${issue.target.index + 1} 命座`;
    if (issue.target.kind === "number") {
      const growthMatch = /^growth_curve_overrides\[(\d+)\](?:\.anchors(?:\[(\d+)\])?(?:\.factor)?)?/.exec(issue.target.fieldPath ?? "");
      if (growthMatch) {
        const curveNumber = Number(growthMatch[1]) + 1;
        const anchorIndex = growthMatch[2] === undefined ? null : Number(growthMatch[2]);
        const anchorLevel = anchorIndex !== null ? [6, 12, 15][anchorIndex] : undefined;
        return anchorLevel === undefined
          ? `自定义成长曲线 ${curveNumber} · 成长锚点组`
          : `自定义成长曲线 ${curveNumber} · 等级 ${anchorLevel} 锚点系数`;
      }
      return "数值与成长参数";
    }
    return "任务级问题";
  }

  return (
    <aside className="combat-diagnosis-center" aria-label="问题诊断与修复中心" data-testid="combat-diagnosis-center">
      <header className="combat-diagnosis-header">
        <div>
          <p className="section-label">{currentDraftValidation ? "当前草稿与生成记录" : "诊断来源 · 最近一次生成任务"}</p>
          <h2>问题诊断与修复中心</h2>
          <p>{currentDraftValidation
            ? `当前草稿修订 ${currentDraftValidation.revision} 的校验与历史生成任务分开显示。`
            : "这组诊断属于失败提案，不代表当前已保存草稿校验失败。"}</p>
        </div>
        <button className="button-ghost" type="button" aria-label="关闭问题诊断与修复中心" onClick={onClose}>关闭</button>
      </header>

      <div className="combat-diagnosis-layout">
        <nav className="combat-diagnosis-navigation" aria-label="问题分类">
          <button type="button" data-active={section === "open"} onClick={() => {
            setSection("open");
            const issue = openIssues[0];
            setSelectedId(issue?.id ?? "");
            if (issue) onIssueSelected(issue.id);
          }}>
            当前待处理 <span>{openIssues.length}</span>
          </button>
          <button type="button" data-active={section === "automatic"} onClick={() => {
            setSection("automatic");
            const issue = automaticIssues[0];
            setSelectedId(issue?.id ?? "");
            if (issue) onIssueSelected(issue.id);
          }}>
            自动纠错记录 <span>{automaticIssues.length}</span>
          </button>
          <button type="button" data-active={section === "gaps"} onClick={() => {
            setSection("gaps");
            const issue = gapIssues[0];
            setSelectedId(issue?.id ?? "");
            if (issue) onIssueSelected(issue.id);
          }}>
            暂时无法验证 <span>{gapIssues.length}</span>
          </button>
          <button type="button" data-active={section === "history"} onClick={() => {
            setSection("history");
            const issue = model.history[0];
            setSelectedId(issue?.id ?? "");
            if (issue) onIssueSelected(issue.id);
          }}>
            本任务修复历史 <span>{model.history.length}</span>
          </button>

          {section === "open" && model.groups.map((group) => (
            <section className="combat-diagnosis-group" key={group.id}>
              <button type="button" className="combat-diagnosis-group-heading" onClick={() => {
                const first = model.issues.find((issue) => group.issueIds.includes(issue.id));
                if (first) {
                  setSelectedGroupId(group.id);
                  setSelectedId(first.id);
                  setSection("open");
                  onIssueSelected(first.id);
                }
              }}>
                <strong>{group.title}</strong>
                <span>{group.summary}</span>
              </button>
              <ul aria-label={`${group.title}的字段问题`}>
                {model.issues.filter((issue) => group.issueIds.includes(issue.id)).map((issue) => (
                  <li key={issue.id}>
                    <button type="button" data-active={selectedId === issue.id} onClick={() => selectIssue(issue)}>
                      <span>{issue.target.slot ? skillLabel(issue.target.slot) : issue.target.kind === "task" ? "任务诊断" : issue.title}</span>
                      <small>{issue.title}</small>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}

          <ul className="combat-diagnosis-issue-list" aria-label={section === "history" ? "本任务历史记录" : "问题列表"}>
            {visibleIssues.filter((issue) => !groupedIds.has(issue.id) || section !== "open").map((issue) => (
              <li key={issue.id}>
                <button type="button" data-active={selectedId === issue.id} onClick={() => selectIssue(issue)}>
                  <span>{issue.scope === "CURRENT_DRAFT" ? targetLabel(issue) : issue.target.slot ? skillLabel(issue.target.slot) : issue.target.kind === "task" ? "任务诊断" : issue.title}</span>
                  <small>{issue.title}</small>
                </button>
              </li>
            ))}
          </ul>
          {visibleIssues.length === 0 && <p className="combat-diagnosis-empty">{section === "open" ? "当前草稿没有待修复的结构问题。历史失败记录可在“本任务修复历史”中查看。" : "当前分类没有记录。"}</p>}
        </nav>

        <section className="combat-diagnosis-detail" aria-label="当前问题详情">
          {draftFill && (fillIssue || draftFill.outcome || draftFill.working) && <DraftAiFill
            controller={draftFill} issues={fillIssue ? [fillIssue] : []}
          />}
          {currentGroup && <section className="combat-diagnosis-root-cause" data-testid="diagnostic-root-cause-group">
            <p className="section-label">根因归组 · 疑似判断</p>
            <h3>{currentGroup.title}</h3>
            <p>{currentGroup.summary}</p>
            <h4>可能原因</h4>
            <p>{currentGroup.possibleCause}</p>
            <p>以下关联字段仍可逐项展开；分组不会删除或覆盖任何原始诊断。</p>
          </section>}
          {gapReadMessage && section !== "open" && <p className="combat-diagnosis-repair-event" role="status">{gapReadMessage}</p>}
          {currentIssue ? <>
            <div className="combat-diagnosis-title-row">
              <div>
                <p className="section-label">{scopeLabels[currentIssue.scope]}</p>
                <h3>{currentIssue.title}</h3>
                <span className="combat-diagnosis-target">{targetLabel(currentIssue)}</span>
              </div>
              <span className="combat-diagnosis-severity" data-severity={currentIssue.severity}>
                {currentIssue.severity === "ERROR" ? "需要处理" : currentIssue.severity === "GAP" ? "能力限制 · 未验证" : "历史状态"}
              </span>
            </div>

            <section className="combat-diagnosis-copy">
              <h4>发生了什么</h4>
              <p>{currentIssue.explanation}</p>
            </section>
            <section className="combat-diagnosis-copy">
              <h4>可能原因</h4>
              <p>{currentIssue.possibleCause}</p>
            </section>
            <section className="combat-diagnosis-copy">
              <h4>对草稿的影响</h4>
              <p>{currentIssue.draftImpact}</p>
            </section>
            <section className="combat-diagnosis-copy" data-testid="diagnostic-auto-repair-status">
              <h4>{currentIssue.scope === "CURRENT_DRAFT" ? "校验状态" : "自动修复"}</h4>
              <p><strong>{currentIssue.repairStatus}</strong></p>
              <p>{currentIssue.autoRepairReason}</p>
            </section>
            <section className="combat-diagnosis-copy">
              <h4>建议处理方式</h4>
              <ul>{currentIssue.suggestedActions.map((action) => <li key={action}>{action}</li>)}</ul>
            </section>
            {repairEvents[currentIssue.id] && <p className="combat-diagnosis-repair-event" role="status" data-repair-status={repairEvents[currentIssue.id].status}>
              {repairEvents[currentIssue.id].message}
            </p>}

            <div className="combat-diagnosis-actions">
              <button className="button-secondary" type="button" onClick={() => onLocate(currentIssue)}>定位到问题</button>
              {currentIssue.repairEligibility === "MANUAL_STAGE_B" && <button className="button-secondary" type="button" onClick={() => onManualRepair(currentIssue)}>打开可视化技能修复</button>}
              {currentIssue.repairEligibility === "MANUAL_AUTHORING" && <button className="button-secondary" type="button" onClick={() => onManualRepair(currentIssue)}>打开可视化创作草稿</button>}
              {currentIssue.repairEligibility === "MANUAL_STAGE_C" && <button className="button-secondary" type="button" onClick={() => onManualRepair(currentIssue)}>打开数值与命座修复</button>}
              {draftRepair && <button className="button-secondary" type="button" onClick={() => draftRepair(currentIssue)}>
                查看其他修复方式（可能计费）
              </button>}
              {suggestSkill && <button className="button-primary" type="button" onClick={() => suggestSkill(currentIssue)}>
                AI 生成此技能的修复建议
              </button>}
            </div>
            {suggestSkill && <p className="combat-diagnosis-cost-note">确认后最多调用模型 2 次，包含一次初始请求和一次自动纠错。采纳前不会更改草稿。</p>}

            <details className="combat-diagnosis-technical">
              <summary>查看开发者技术详情</summary>
              <dl>
                <dt>原始字段路径</dt><dd>{String(currentIssue.technicalDetails.field_path ?? "未记录；这是任务级诊断")}</dd>
                <dt>错误类型 / 规则</dt><dd>{String(currentIssue.technicalDetails.error_type ?? "未记录")} · {String(currentIssue.technicalDetails.rule_code ?? "未分类")}</dd>
                <dt>响应契约</dt><dd>{String(currentIssue.technicalDetails.response_contract ?? "未记录")}</dd>
                {currentIssue.scope === "CURRENT_DRAFT"
                  ? <><dt>草稿修订</dt><dd>{currentDraftValidation?.revision}</dd></>
                  : <><dt>任务阶段</dt><dd>{run.error?.stage ?? run.current_stage}</dd></>}
                {typeof currentIssue.technicalDetails.expected_type === "string" && <><dt>期望</dt><dd>{currentIssue.technicalDetails.expected_type}</dd></>}
                {typeof currentIssue.technicalDetails.actual_type === "string" && <><dt>实际</dt><dd>{currentIssue.technicalDetails.actual_type}</dd></>}
                {typeof currentIssue.technicalDetails.error_code === "string" && <><dt>错误码</dt><dd>{currentIssue.technicalDetails.error_code}</dd></>}
                {typeof currentIssue.technicalDetails.reason_code === "string" && <><dt>内部原因码</dt><dd>{currentIssue.technicalDetails.reason_code}</dd></>}
                <dt>任务编号</dt><dd>{run.run_id}</dd>
              </dl>
            </details>
          </> : <p className="combat-diagnosis-empty">{section === "open"
            ? "当前草稿没有待修复的结构问题。暂时无法验证的机制会单独展示，不会阻止继续创作。"
            : "选择左侧问题查看解释和可执行操作。"}</p>}
        </section>
      </div>
    </aside>
  );
}
