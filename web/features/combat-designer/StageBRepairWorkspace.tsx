"use client";

import {useEffect, useMemo, useRef, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {
  CombatSkillKitStageBRepairWorkspace,
} from "../../lib/api/types";
import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import {describeDiagnosticPath, type DiagnosticTarget, type RepairCenterStatus} from "./diagnostics";
import {SKILL_SLOT_LABELS, STRUCTURED_EVENT_LABELS} from "./combat-labels";

type JsonObject = Record<string, unknown>;

const ACTION_KINDS = [
  "damage", "heal", "shield", "resource_gain", "resource_spend",
  "state_apply", "state_consume", "state_clear", "team_followup", "interrupt", "trigger",
] as const;
const MACHINE_EVENTS = [
  "on_use", "direct_hit", "legal_support_switch", "state_consumed",
  "next_actor_legal_direct_hit", "target_invalidated", "axis_first_beat_bonus", "axis_second_beat_bonus",
] as const;
const ACTION_TARGETS = ["self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "team", "partner"] as const;
const STATE_OPERATIONS = ["create", "create_if_marked_target_exists", "create_after_direct_hit", "create_after_legal_hit", "consume_on_direct_hit", "consume_then_refresh", "clear"] as const;
const REPAIR_SKILLS = (["basic_attack", "passive", "e", "q", "support", "r"] as const).map((id) => ({id, label: SKILL_SLOT_LABELS[id]}));
const ACTION_LABELS: Record<string, string> = {
  damage: "造成伤害", heal: "治疗", shield: "护盾",
  resource_gain: "获取资源", resource_spend: "消耗资源",
  state_apply: "施加状态", state_consume: "消耗状态", state_clear: "清除状态",
  team_followup: "队伍追击", interrupt: "打断", trigger: "触发效果",
};
const MACHINE_EVENT_LABELS: Record<string, string> = {
  on_use: "技能使用时", direct_hit: "直接命中时", legal_support_switch: "合法支援切入时",
  state_consumed: "状态被消耗时", next_actor_legal_direct_hit: "下一位行动者合法命中时",
  target_invalidated: "目标失效时", axis_first_beat_bonus: "抢轴首拍加成时", axis_second_beat_bonus: "稳轴二拍加成时",
};
const TARGET_LABELS: Record<string, string> = {
  self: "自身", enemy: "敌方目标", selected_enemy: "选中敌人", all_enemies: "所有敌人",
  ally: "队友", next_ally: "下一位队友", team: "全队", partner: "协同角色",
};
const INPUT_LABELS: Record<string, string> = {
  support_switch: "合法支援切入", direct_action: "直接动作", passive_trigger: "被动触发", reaction: "反应触发",
};
const ROLE_LABELS: Record<string, string> = {
  setup: "铺垫", build: "积累", payoff: "兑现", bridge: "衔接", follow_up: "追击",
  support: "支援", utility: "功能", defense: "防护", control: "控制", resource: "资源管理",
};
const STATE_OPERATION_LABELS: Record<string, string> = {
  create: "创建状态", create_if_marked_target_exists: "标记目标存在时创建", create_after_direct_hit: "直接命中后创建",
  create_after_legal_hit: "合法命中后创建", consume_on_direct_hit: "直接命中时消耗", consume_then_refresh: "消耗后刷新", clear: "清除状态",
};

function asObject(value: unknown): JsonObject | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as JsonObject
    : null;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function formatValue(value: unknown, limit = 420): string {
  const encoded = JSON.stringify(value, null, 2) ?? "（空）";
  return encoded.length > limit ? `${encoded.slice(0, limit)}…` : encoded;
}

function updateAtPath(source: JsonObject, update: (proposal: JsonObject) => void): JsonObject {
  const copy = structuredClone(source);
  update(copy);
  return copy;
}

export function StageBRepairWorkspace({
  run,
  coreProposal,
  onApplied,
  focusTarget,
  onDiagnosticStatus,
}: {
  run: CombatDesignerGenerationRun;
  coreProposal: JsonObject | null;
  onApplied: (run: CombatDesignerGenerationRun) => void;
  focusTarget: DiagnosticTarget | null;
  onDiagnosticStatus?: (status: RepairCenterStatus, message: string) => void;
}) {
  const [workspace, setWorkspace] = useState<CombatSkillKitStageBRepairWorkspace | null>(null);
  const [workingProposal, setWorkingProposal] = useState<JsonObject | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [selectedSlot, setSelectedSlot] = useState<string>("support");
  const [lastFocusedSlot, setLastFocusedSlot] = useState<string | null>(null);
  if (focusTarget?.slot && focusTarget.slot !== lastFocusedSlot) {
    setLastFocusedSlot(focusTarget.slot);
    setSelectedSlot(focusTarget.slot);
  } else if (!focusTarget?.slot && lastFocusedSlot !== null) {
    setLastFocusedSlot(null);
  }

  useEffect(() => {
    let active = true;
    void apiClient.getCombatSkillKitStageBRepairWorkspace(run.run_id).then((response) => {
      if (!active) return;
      setWorkspace(response);
      setWorkingProposal(structuredClone(response.working_proposal));
      setConfirmed(false);
      setNotice(null);
    }).catch((reason: unknown) => {
      if (!active) return;
      setError(reason instanceof ApiClientError ? reason.message : "无法读取加密修复工作副本。");
    }).finally(() => {
      if (!active) return;
      setLoading(false);
    });
    return () => { active = false; };
  }, [run.run_id]);

  const loadWorkspace = () => {
    setLoading(true);
    setError(null);
    return apiClient.getCombatSkillKitStageBRepairWorkspace(run.run_id).then((response) => {
      setWorkspace(response);
      setWorkingProposal(structuredClone(response.working_proposal));
      setConfirmed(false);
      setNotice(null);
    }).catch((reason: unknown) => {
      setError(reason instanceof ApiClientError ? reason.message : "无法读取加密修复工作副本。");
    }).finally(() => setLoading(false));
  };

  const skill = useMemo(() => {
    if (!workingProposal) return {};
    const skills = asObject(workingProposal.skills);
    return asObject(skills?.[selectedSlot]) ?? {};
  }, [selectedSlot, workingProposal]);
  const actions = asArray(skill.actions).map((item) => asObject(item) ?? {});
  const modes = asArray(skill.modes).map((item) => asObject(item) ?? {});
  const resources = asArray(coreProposal?.resources).map((item) => asObject(item));
  const resourceIds = asArray(coreProposal?.resources)
    .map((item) => text(asObject(item)?.resource_id))
    .filter(Boolean);
  const stateIds = asArray(workingProposal?.states)
    .map((item) => text(asObject(item)?.state_id))
    .filter(Boolean);
  const program = asObject(workingProposal?.mechanic_program);
  const rules = asArray(program?.rules).map((item) => asObject(item) ?? {});
  const bindings = asArray(program?.feature_bindings).map((item) => asObject(item) ?? {});
  const claims = new Map<string, number>();
  for (const binding of bindings) {
    const ruleId = text(binding.rule_id);
    for (const operationId of asArray(binding.operation_ids).map(text)) {
      const key = `${ruleId}:${operationId}`;
      claims.set(key, (claims.get(key) ?? 0) + 1);
    }
  }
  const supportHasLegalSwitch = actions.some((action) => action.machine_event === "legal_support_switch")
    || modes.some((mode) => asArray(mode.actions).some((item) => asObject(item)?.machine_event === "legal_support_switch"));
  const supportHasMechanic = actions.length > 0
    || modes.some((mode) => asArray(mode.actions).length > 0);
  const changed = Boolean(workspace && workingProposal
    && JSON.stringify(workingProposal) !== JSON.stringify(workspace.working_proposal));
  const reportedChange = useRef(false);

  useEffect(() => {
    if (changed && !reportedChange.current) {
      reportedChange.current = true;
      onDiagnosticStatus?.("STALE", "修复副本已有未保存修改；原始诊断保留为历史，当前状态尚未重新校验。");
    } else if (!changed) {
      reportedChange.current = false;
    }
  }, [changed, onDiagnosticStatus]);

  const updateSkill = (patch: Record<string, unknown>) => {
    if (!workingProposal) return;
    setWorkingProposal(updateAtPath(workingProposal, (proposal) => {
      const skills = asObject(proposal.skills);
      const current = asObject(skills?.[selectedSlot]) ?? {};
      if (skills) skills[selectedSlot] = {...current, ...patch};
    }));
    setNotice(null);
  };

  const updateAction = (index: number, patch: Record<string, unknown>) => {
    if (!workingProposal) return;
    setWorkingProposal(updateAtPath(workingProposal, (proposal) => {
      const skills = asObject(proposal.skills);
      const current = asObject(skills?.[selectedSlot]);
      const nextActions = asArray(current?.actions).map((item) => asObject(item) ?? {});
      if (nextActions[index]) nextActions[index] = {...nextActions[index], ...patch};
      if (current) current.actions = nextActions;
    }));
    setNotice(null);
  };

  const changeActionKind = (index: number, kind: string) => {
    const current = actions[index] ?? {};
    const next: JsonObject = {
      trigger_text: text(current.trigger_text),
      machine_event: current.machine_event ?? null,
      target: current.target ?? "team",
      detail: text(current.detail),
      kind,
    };
    if (["damage", "heal", "shield"].includes(kind)) next.unit = current.unit ?? "percent_atk";
    if (["resource_gain", "resource_spend"].includes(kind)) next.reference_id = current.reference_id ?? "";
    if (["state_apply", "state_consume", "state_clear"].includes(kind)) {
      next.reference_id = current.reference_id ?? "";
      next.state_operation = kind === "state_clear" ? "clear" : kind === "state_consume" ? "consume_on_direct_hit" : "create";
    }
    updateAction(index, next);
  };

  const save = async () => {
    if (!workspace || !workingProposal) return;
    setBusy(true);
    setError(null);
    try {
      const response = await apiClient.saveCombatSkillKitStageBRepairWorkspace(run.run_id, {
        expected_run_revision: workspace.run_revision,
        expected_repair_revision: workspace.repair_revision,
        source_digest: workspace.source_digest,
        base_digest: workspace.base_digest,
        working_proposal: workingProposal,
      });
      setWorkspace(response);
      setWorkingProposal(structuredClone(response.working_proposal));
      setConfirmed(false);
      setNotice("修复内容已保存为新的本机加密修订；原始响应与当前草稿未改变。");
      onDiagnosticStatus?.("STALE", "修复修订已保存；对应问题仍等待严格结构复核，机制执行状态没有改变。");
    } catch (reason) {
      setError(reason instanceof ApiClientError ? reason.message : "保存修复副本失败。");
      onDiagnosticStatus?.("REVALIDATION_FAILED", "修复副本保存失败；诊断状态没有改变，原始响应仍保留。");
    } finally {
      setBusy(false);
    }
  };

  const validate = async () => {
    if (!workspace || changed || workspace.status === "NOT_SAVED") return;
    setBusy(true);
    setError(null);
    try {
      const response = await apiClient.validateCombatSkillKitStageBRepairWorkspace(run.run_id, {
        run_revision: workspace.run_revision,
        repair_revision: workspace.repair_revision,
        working_digest: workspace.working_digest,
      });
      setWorkspace(response);
      setNotice(response.validation.status === "STRUCTURE_VALIDATED"
        ? "离线结构校验通过。机制执行和 Feature 事件覆盖仍未运行。"
        : "离线校验未通过；请按字段错误继续修复。没有调用模型。");
      onDiagnosticStatus?.(response.validation.status === "STRUCTURE_VALIDATED" ? "REVALIDATED" : "REVALIDATION_FAILED", response.validation.status === "STRUCTURE_VALIDATED"
        ? "修复副本已通过 Stage B 严格结构复核；机制执行仍未运行，GAP 保持独立。"
        : "修复副本仍未通过 Stage B 严格结构校验；旧诊断保留，尚未标记为已解决。");
    } catch (reason) {
      setError(reason instanceof ApiClientError ? reason.message : "离线校验失败。");
      onDiagnosticStatus?.("REVALIDATION_FAILED", "Stage B 严格结构复核未完成；问题仍保持未解决状态。");
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!workspace || changed || workspace.validation.status !== "STRUCTURE_VALIDATED" || !confirmed) return;
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.applyCombatSkillKitStageBRepairWorkspace(run.run_id, {
        confirmed: true,
        expected_run_revision: workspace.run_revision,
        expected_repair_revision: workspace.repair_revision,
        working_digest: workspace.working_digest,
      });
      onApplied(result);
      setNotice("Stage B 已应用到原生成任务；Stage C 仍未开始。当前草稿和正式 Canon 未改变。");
      onDiagnosticStatus?.("APPLIED", "修复已应用到该生成任务；Stage C 与机制执行仍未通过，旧字段诊断保留历史。");
    } catch (reason) {
      setError(reason instanceof ApiClientError ? reason.message : "应用修复失败；原任务保持不变。");
      onDiagnosticStatus?.("REVALIDATION_FAILED", "修复应用失败或修订冲突；原生成任务与草稿保持不变。");
    } finally {
      setBusy(false);
    }
  };

  const validation = workspace?.validation;
  const supportReady = skill.input_type === "support_switch" && supportHasLegalSwitch;

  return (
    <section className="field-card full combat-stage-b-repair" aria-label="Stage B 人工修复工作区" data-testid="stage-b-repair-workspace">
      <header className="combat-stage-b-repair-heading">
        <div>
          <p className="section-label">失败提案修复 · 离线操作</p>
          <strong>只修改独立工作副本，不覆盖原始模型响应或当前草稿</strong>
        </div>
        <button className="button-secondary" disabled={busy || loading} onClick={() => void loadWorkspace()}>重新读取</button>
      </header>
      {loading && <p>正在读取本机加密 Stage B 工件…</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
      {notice && <p className="status-notice" role="status">{notice}</p>}
      {workspace && workingProposal && <>
        <div className="combat-stage-b-repair-meta">
          <span>工作副本：{workspace.status} · 修订 {workspace.repair_revision}</span>
          <span>离线归一化：{workspace.normalization_operations.length} 项</span>
          <span>Provider 调用：0</span>
        </div>

        <section className="combat-stage-b-repair-section" aria-label="技能动作可视化修复">
          <h3>技能与动作 · 可视化修复</h3>
          <p>只修改独立加密副本。原始模型响应、当前技能草稿和正式 Canon 保持不变。</p>
          <div className="combat-repair-skill-picker" role="group" aria-label="选择要修复的技能">
            {REPAIR_SKILLS.map((item) => <button
              className="button-secondary"
              type="button"
              key={item.id}
              aria-pressed={selectedSlot === item.id}
              data-diagnostic-slot={item.id}
              onClick={() => setSelectedSlot(item.id)}
            >{item.label}</button>)}
          </div>
          <h4>{REPAIR_SKILLS.find((item) => item.id === selectedSlot)?.label ?? "技能"}</h4>
          {selectedSlot === "support" && !supportHasMechanic
            ? <p className="combat-repair-inline-warning">Support 已声明，但还没有可执行动作或模式；请根据角色实际设计补全，不会自动套入模板。</p>
            : <p>编辑名称、触发条件和动作。只填写能够由原设计支持的内容。</p>}
          <div className="combat-repair-grid">
            <label className="skill-field"><span>技能名称</span><input data-diagnostic-path={`skills.${selectedSlot}.name`} value={text(skill.name)} onChange={(event) => updateSkill({name: event.target.value})} /></label>
            <label className="skill-field"><span>动作输入方式</span><select data-diagnostic-path={`skills.${selectedSlot}.input_type`} value={text(skill.input_type)} onChange={(event) => updateSkill({input_type: event.target.value || null})}>
              <option value="">请选择</option>{Object.entries(INPUT_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select></label>
            <label className="skill-field"><span>循环职责</span><select data-diagnostic-path={`skills.${selectedSlot}.role_in_loop`} value={text(skill.role_in_loop)} onChange={(event) => updateSkill({role_in_loop: event.target.value || null})}>
              <option value="">请选择</option>{Object.entries(ROLE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select></label>
            <label className="skill-field"><span>触发条件</span><input data-diagnostic-path={`skills.${selectedSlot}.trigger`} maxLength={64} value={text(skill.trigger)} onChange={(event) => updateSkill({trigger: event.target.value})} placeholder="描述实际触发时机" /></label>
          </div>
          <label className="skill-field"><span>技能描述</span><textarea data-diagnostic-path={`skills.${selectedSlot}.description`} rows={2} maxLength={120} value={text(skill.description)} onChange={(event) => updateSkill({description: event.target.value})} /></label>
          {selectedSlot === "support" && <div className="combat-repair-evidence" data-status={supportReady ? "READY_FOR_STRUCTURE_CHECK" : "GAP"}>
            <strong>支援触发边界：{supportReady ? "已声明合法支援切入" : "尚未确认合法支援切入"}</strong>
            <p>普通换人不等价于合法支援切入；反应资格也不会自动作为 Support 触发器。机制轨迹仍需单独验证。</p>
          </div>}

          <div className="combat-repair-actions">
            <div className="combat-repair-actions-heading">
              <strong>技能动作</strong>
              <button className="button-secondary" type="button" disabled={busy || actions.length >= 8} onClick={() => updateSkill({actions: [...actions, {kind: "trigger", machine_event: null, trigger_text: "", target: "team", detail: ""}]})}>添加动作</button>
            </div>
            {actions.map((action, index) => {
              const actionPath = `skills.${selectedSlot}.actions[${index}]`;
              const actionKind = text(action.kind);
              const currentEvent = text(action.machine_event);
              const resourceReference = text(action.reference_id);
              const stateReference = text(action.reference_id);
              return <article
                className="combat-repair-action"
                key={`${selectedSlot}-action-${index}`}
                data-diagnostic-slot={selectedSlot}
                data-diagnostic-index={index}
                data-diagnostic-path={actionPath}
              >
                <h5>第 {index + 1} 个动作</h5>
                <div className="combat-repair-grid">
                  <label className="skill-field"><span>动作效果</span><select data-diagnostic-path={`${actionPath}.kind`} value={actionKind} onChange={(event) => changeActionKind(index, event.target.value)}>{ACTION_KINDS.map((kind) => <option key={kind} value={kind}>{ACTION_LABELS[kind] ?? "其他动作"}</option>)}</select></label>
                  <label className="skill-field"><span>触发时机</span>
                    <select data-diagnostic-path={`${actionPath}.machine_event`} value={currentEvent} onChange={(event) => updateAction(index, {machine_event: event.target.value || null})}>
                      <option value="">未指定</option>
                      {(currentEvent === "combat_start" || currentEvent === "second_hit") &&
                        <option value={currentEvent} disabled>{STRUCTURED_EVENT_LABELS[currentEvent]}</option>}
                      {MACHINE_EVENTS.map((kind) => <option key={kind} value={kind}>{MACHINE_EVENT_LABELS[kind] ?? "其他已支持时机"}</option>)}
                    </select>
                  </label>
                  <label className="skill-field"><span>作用目标</span><select data-diagnostic-path={`${actionPath}.target`} value={text(action.target)} onChange={(event) => updateAction(index, {target: event.target.value})}>{ACTION_TARGETS.map((target) => <option key={target} value={target}>{TARGET_LABELS[target] ?? "目标"}</option>)}</select></label>
                  <label className="skill-field"><span>动作触发条件</span><input data-diagnostic-path={`${actionPath}.trigger_text`} maxLength={64} value={text(action.trigger_text)} onChange={(event) => updateAction(index, {trigger_text: event.target.value})} /></label>
                  <label className="skill-field"><span>效果说明</span><input data-diagnostic-path={`${actionPath}.detail`} maxLength={120} value={text(action.detail)} onChange={(event) => updateAction(index, {detail: event.target.value})} /></label>
                  {["damage", "heal", "shield"].includes(actionKind) && <label className="skill-field"><span>数值单位</span><select data-diagnostic-path={`${actionPath}.unit`} value={text(action.unit)} onChange={(event) => updateAction(index, {unit: event.target.value})}><option value="percent_atk">攻击力百分比</option><option value="flat">固定数值</option></select></label>}
                  {["resource_gain", "resource_spend"].includes(actionKind) && <label className="skill-field"><span>{actionKind === "resource_gain" ? "获取的资源" : "消耗的资源"}</span><select
                    data-diagnostic-path={`${actionPath}.${actionKind}.kind_ref`}
                    value={resourceReference}
                    onChange={(event) => updateAction(index, {reference_id: event.target.value})}
                  >
                    <option value="">请选择角色已定义的资源</option>
                    {resourceReference && !resourceIds.includes(resourceReference) && <option value={resourceReference} disabled>当前引用未匹配</option>}
                    {resources.map((resource, resourceIndex) => {
                      const id = text(resource?.resource_id);
                      return id ? <option key={`${id}-${resourceIndex}`} value={id}>{text(resource?.name) || "已定义资源"}{text(resource?.purpose) ? ` · ${text(resource?.purpose)}` : ""}</option> : null;
                    })}
                  </select></label>}
                  {["state_apply", "state_consume", "state_clear"].includes(actionKind) && <>
                    <label className="skill-field"><span>关联的状态</span><select data-diagnostic-path={`${actionPath}.reference_id`} value={stateReference} onChange={(event) => updateAction(index, {reference_id: event.target.value})}>
                      <option value="">请选择角色已定义的状态</option>
                      {stateReference && !stateIds.includes(stateReference) && <option value={stateReference} disabled>当前引用未匹配</option>}
                      {stateIds.map((id) => <option key={id} value={id}>已定义状态 {stateIds.indexOf(id) + 1}</option>)}
                    </select></label>
                    {actionKind !== "state_clear" && <label className="skill-field"><span>状态变化方式</span><select data-diagnostic-path={`${actionPath}.state_operation`} value={text(action.state_operation)} onChange={(event) => updateAction(index, {state_operation: event.target.value})}>{STATE_OPERATIONS.filter((operation) => actionKind === "state_apply" ? operation.startsWith("create") : operation.startsWith("consume")).map((operation) => <option key={operation} value={operation}>{STATE_OPERATION_LABELS[operation] ?? "状态变化"}</option>)}</select></label>}
                  </>}
                </div>
                <button className="button-secondary" type="button" disabled={busy} onClick={() => updateSkill({actions: actions.filter((_, actionIndex) => actionIndex !== index)})}>删除此动作</button>
              </article>;
            })}
            {actions.length === 0 && <p>尚无动作。请依据角色原设计手动添加；系统不会自动填入伤害、资源或机制效果。</p>}
          </div>
          {modes.length > 0 && <details className="combat-repair-readonly-details">
            <summary>已有 {modes.length} 个技能模式（保留，只读）</summary>
            <p>模式结构由生成契约管理；此处不要求你编辑 JSON 或内部结构。若错误来自模式结构，请使用 AI 提案或查看技术详情。</p>
            {modes.map((mode, index) => <p key={index}>模式 {index + 1} · {asArray(mode.actions).length} 个动作</p>)}
          </details>}
          <small>可选资源 {resourceIds.length} 项 · 可选状态 {stateIds.length} 项。资源或状态引用只能从该角色已定义项目中选择。</small>
        </section>

        <section className="combat-stage-b-repair-section" aria-label="机制验证状态">
          <h3>机制验证状态</h3>
          <p>机制关联和验收证据由系统根据结构与实际轨迹管理；这里不要求用户编辑 Feature Binding 或其他内部映射。</p>
          <p data-status={validation?.feature_coverage_status ?? "NOT_RUN"}>
            Feature 覆盖：{validation?.feature_coverage_status === "GAP" ? "GAP · 仍有能力缺口" : "尚未运行"}；机制执行：未运行。
          </p>
          {asArray(validation?.capability_gaps).map((gap, index) => {
            const item = asObject(gap);
            return <p className="combat-repair-gap" key={index} role="status">保留的机制 GAP · {text(item?.description) || "当前能力尚不能验证此行为，不能因结构修复而删除该机制。"}</p>;
          })}
          <details className="combat-repair-readonly-details">
            <summary>查看开发者机制关联详情</summary>
            {bindings.map((binding, index) => {
              const ruleId = text(binding.rule_id);
              const rule = rules.find((item) => item.rule_id === ruleId);
              const operations = asArray(binding.operation_ids).map(text);
              const isShared = operations.some((operationId) => (claims.get(`${ruleId}:${operationId}`) ?? 0) > 1);
              return <article className="combat-repair-rule-evidence" key={`${text(binding.feature_id)}-${index}`}>
                <strong>{text(binding.feature_id) || "未分类机制"} · {operations.length} 项关联操作</strong>
                <span>事件轨迹证据：{isShared ? "GAP · 需要独立行为与不同轨迹" : "NOT_RUN · 尚未运行机制场景"}</span>
                <details><summary>查看内部规则详情</summary><pre>{formatValue({rule_id: ruleId, conditions: rule?.conditions ?? [], operations: asArray(rule?.operations).filter((item) => operations.includes(text(asObject(item)?.operation_id)))}, 1200)}</pre></details>
              </article>;
            })}
          </details>
        </section>

        <section className="combat-stage-b-repair-section" aria-label="修复差异和校验">
          <h3>修复前后差异</h3>
          {workspace.diff.length === 0 ? <p>尚无修改。</p> : <ul className="combat-repair-diff">{workspace.diff.map((item) => <li key={item.field_path}>
            <strong>{describeDiagnosticPath(item.field_path, run)}</strong>
            <div className="combat-ai-scope-diff"><article><span>修复前</span><pre>{formatValue(item.before)}</pre></article><article><span>建议内容</span><pre>{formatValue(item.after)}</pre></article></div>
            <details><summary>查看技术字段路径</summary><code>{item.field_path}</code></details>
          </li>)}</ul>}
          {workspace.normalization_operations.length > 0 && <details><summary>查看已执行的保义规范化（{workspace.normalization_operations.length} 项）</summary><pre className="combat-proposal-json">{formatValue(workspace.normalization_operations, 5000)}</pre></details>}
          {workspace.change_history.length > 0 && <details><summary>查看修订记录（{workspace.change_history.length} 项）</summary><pre className="combat-proposal-json">{formatValue(workspace.change_history, 5000)}</pre></details>}
          {validation?.field_errors.length ? <ul className="combat-repair-errors" aria-label="字段校验错误">{validation.field_errors.map((item, index) => <li key={`${item.field_path}-${index}`}>
            <strong>{describeDiagnosticPath(item.field_path, run)}</strong>
            <span>{item.message ?? "此项仍未通过结构校验；请按中文定位修改后重试。"}</span>
            <details><summary>查看技术详情</summary><code>{item.field_path} · {item.rule_code} · {item.error_type}</code></details>
          </li>)}</ul> : validation?.status === "STRUCTURE_VALIDATED" && <p className="status-notice">Stage B 严格结构校验通过。机制执行仍未运行；Feature 覆盖：{validation.feature_coverage_status}。</p>}
          <div className="combat-proposal-actions">
            <button className="button-secondary" disabled={busy || loading || !changed} onClick={() => void save()}>保存加密修复修订</button>
            <button className="button-secondary" disabled={busy || changed || workspace.status === "NOT_SAVED"} onClick={() => void validate()}>离线重新校验</button>
          </div>
          <label className="combat-repair-confirm"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />我已检查差异，并确认将此人工修复作为原任务的 Stage B 成果；这不会运行 Stage C。</label>
          <button className="button-primary" disabled={busy || changed || !confirmed || validation?.status !== "STRUCTURE_VALIDATED" || workspace.status === "NOT_SAVED"} onClick={() => void apply()}>确认应用 Stage B 修复</button>
          <small>应用后，Stage C 仍是 NOT_STARTED；之后必须另行点击“授权并继续 Stage C”才会发起最多一次 Provider 调用。当前生成草稿与正式 Canon 不会被改写。</small>
        </section>
      </>}
    </section>
  );
}

