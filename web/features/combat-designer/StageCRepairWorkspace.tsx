"use client";

import {useCallback, useEffect, useRef, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {
  CombatSkillKitStageCRepairWorkspace,
} from "../../lib/api/types";
import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import {describeDiagnosticPath, type DiagnosticTarget, type RepairCenterStatus} from "./diagnostics";

type JsonObject = Record<string, unknown>;

function asObject(value: unknown): JsonObject | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as JsonObject
    : null;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function growthAnchorTargetPath(path: string, proposal: JsonObject | null): string | null {
  const match = /^growth_curve_overrides\[(\d+)\]\.anchors(?:\[(\d+)\](?:\.factor)?)?$/.exec(path);
  if (!match) return null;

  const curveIndex = Number(match[1]);
  const curve = asArray(proposal?.growth_curve_overrides)
    .map((item) => asObject(item) ?? {})[curveIndex];
  if (!curve) return null;

  const anchors = asArray(curve.anchors).map((item) => asObject(item) ?? {});
  const requestedAnchorIndex = match[2] === undefined ? null : Number(match[2]);
  if (requestedAnchorIndex !== null && anchors[requestedAnchorIndex]) {
    const requestedAnchor = anchors[requestedAnchorIndex];
    const requestedLevel = requestedAnchor.level;
    if (![6, 12, 15].includes(Number(requestedLevel))) {
      return `growth_curve_overrides[${curveIndex}].anchors[${requestedAnchorIndex}]`;
    }
    if (anchors.findIndex((anchor) => anchor.level === requestedLevel) !== requestedAnchorIndex) {
      return `growth_curve_overrides[${curveIndex}].anchors[${requestedAnchorIndex}]`;
    }
    return `growth_curve_overrides[${curveIndex}].anchors[${requestedAnchorIndex}].factor`;
  }

  const expectedLevels = [6, 12, 15];
  const targetLevel = expectedLevels.find((level) =>
    anchors.filter((anchor) => anchor.level === level).length !== 1,
  ) ?? 6;
  const existingIndex = anchors.findIndex((anchor) => anchor.level === targetLevel);
  const anchorIndex = existingIndex >= 0 ? existingIndex : expectedLevels.indexOf(targetLevel);
  return `growth_curve_overrides[${curveIndex}].anchors[${anchorIndex}].factor`;
}

function growthAnchorRepairMessage(
  path: string,
  proposal: JsonObject | null,
  targets: CombatSkillKitStageCRepairWorkspace["targets"],
): string | null {
  const match = /^growth_curve_overrides\[(\d+)\]\.anchors(?:\[(\d+)\](?:\.factor)?)?$/.exec(path);
  if (!match) return null;

  const curveIndex = Number(match[1]);
  const curve = asArray(proposal?.growth_curve_overrides)
    .map((item) => asObject(item) ?? {})[curveIndex];
  if (!curve) return null;

  const anchors = asArray(curve.anchors).map((item) => asObject(item) ?? {});
  const counts = new Map([6, 12, 15].map((level) => [level, 0]));
  for (const anchor of anchors) {
    if (typeof anchor.level === "number" && counts.has(anchor.level)) {
      counts.set(anchor.level, (counts.get(anchor.level) ?? 0) + 1);
    }
  }
  const missingLevels = [6, 12, 15].filter((level) => counts.get(level) === 0);
  const duplicateLevels = [6, 12, 15].filter((level) => (counts.get(level) ?? 0) > 1);
  const curveTargets = asArray(curve.target_ids).filter((value): value is string => typeof value === "string");
  const targetLabels = curveTargets.map((targetId) => {
    const targetIndex = targets.findIndex((target) => target.key === targetId);
    const target = targets[targetIndex];
    return target
      ? `${numericTargetLabel(targetId, targetIndex)}（${target.purpose}）`
      : numericTargetLabel(targetId, curveIndex);
  });
  const appliesTo = targetLabels.length > 0 ? `，用于${targetLabels.join("、")}` : "";
  if (missingLevels.length > 0) {
    return `自定义曲线 ${curveIndex + 1}${appliesTo}缺少等级 ${missingLevels.join("、")} 成长锚点。请填写对应等级系数后保存并重新校验。`;
  }
  if (duplicateLevels.length > 0) {
    return `自定义曲线 ${curveIndex + 1}${appliesTo}重复配置了等级 ${duplicateLevels.join("、")} 锚点。请删除多余锚点后保存并重新校验。`;
  }

  const anchorIndex = match[2] === undefined ? null : Number(match[2]);
  const anchor = anchorIndex === null ? null : anchors[anchorIndex];
  const level = typeof anchor?.level === "number" ? anchor.level : null;
  return level !== null
    ? `自定义曲线 ${curveIndex + 1}${appliesTo}的等级 ${level} 锚点系数无效。请填写有限正数后保存并重新校验。`
    : `自定义曲线 ${curveIndex + 1}${appliesTo}的成长锚点需要检查。请分别配置等级 6、12、15 后保存并重新校验。`;
}

function formatValue(value: unknown, limit = 600): string {
  const json = JSON.stringify(value, null, 2) ?? "（空）";
  return json.length > limit ? `${json.slice(0, limit)}…` : json;
}

function numericTargetLabel(key: string, index: number): string {
  if (key.startsWith("damage_basic_attack_")) return `普通攻击伤害 ${index + 1}`;
  if (key.startsWith("damage_passive_")) return `被动伤害 ${index + 1}`;
  if (key.startsWith("damage_e_")) return `E 技能伤害 ${index + 1}`;
  if (key.startsWith("damage_q_")) return `Q 技能伤害 ${index + 1}`;
  if (key.startsWith("damage_support_")) return `Support 伤害 ${index + 1}`;
  if (key.startsWith("damage_r_")) return `R 技能伤害 ${index + 1}`;
  if (key.startsWith("resource_")) return `资源参数 ${index + 1}`;
  if (key.startsWith("state_")) return `状态参数 ${index + 1}`;
  if (key.includes("cooldown")) return `冷却时间 ${index + 1}`;
  return `技能数值 ${index + 1}`;
}

export function StageCRepairWorkspace({
  run,
  onApplied,
  focusTarget,
  onDiagnosticStatus,
}: {
  run: CombatDesignerGenerationRun;
  onApplied: (run: CombatDesignerGenerationRun) => void;
  focusTarget: DiagnosticTarget | null;
  onDiagnosticStatus?: (status: RepairCenterStatus, message: string) => void;
}) {
  const [workspace, setWorkspace] = useState<CombatSkillKitStageCRepairWorkspace | null>(null);
  const [workingProposal, setWorkingProposal] = useState<JsonObject | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const setFromWorkspace = useCallback((next: CombatSkillKitStageCRepairWorkspace) => {
    setWorkspace(next);
    setWorkingProposal(structuredClone(next.working_proposal));
    setConfirmed(false);
  }, []);

  const loadWorkspace = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setFromWorkspace(await apiClient.getCombatSkillKitStageCRepairWorkspace(run.run_id));
    } catch (reason) {
      setError(reason instanceof ApiClientError ? reason.message : "无法读取本机加密 Stage C 响应。");
    } finally {
      setLoading(false);
    }
  }, [run.run_id, setFromWorkspace]);

  useEffect(() => {
    let active = true;
    queueMicrotask(() => {
      if (active) void loadWorkspace();
    });
    return () => { active = false; };
  }, [loadWorkspace]);

  useEffect(() => {
    const targetPath = focusTarget?.fieldPath ?? workspace?.validation.field_errors[0]?.field_path;
    if (!workspace || !targetPath) return;
    const fields = Array.from(document.querySelectorAll<HTMLElement>("[data-diagnostic-path]"));
    const exact = fields.find((candidate) => candidate.dataset.diagnosticPath === targetPath);
    const growthPath = exact ? null : growthAnchorTargetPath(targetPath, workingProposal);
    const element = exact ?? (growthPath
      ? fields.find((candidate) => candidate.dataset.diagnosticPath === growthPath)
      : undefined) ?? fields.find((candidate) => candidate.dataset.diagnosticPath === targetPath);
    if (!element) return;
    const editable = element.matches("input, select, textarea, button")
      ? element
      : element.querySelector<HTMLElement>("input, select, textarea, button") ?? element;
    const details = editable.closest("details");
    if (details instanceof HTMLDetailsElement) details.open = true;
    editable.scrollIntoView({behavior: "smooth", block: "center"});
    editable.classList.add("combat-diagnostic-highlight");
    window.setTimeout(() => editable.classList.remove("combat-diagnostic-highlight"), 2200);
    if (editable instanceof HTMLInputElement || editable instanceof HTMLTextAreaElement || editable instanceof HTMLSelectElement || editable instanceof HTMLButtonElement) {
      editable.focus({preventScroll: true});
    }
  }, [focusTarget?.fieldPath, workspace, workingProposal]);

  const values = asObject(workingProposal?.values) ?? {};
  const growthOverrides = Array.isArray(workingProposal?.growth_curve_overrides)
    ? workingProposal.growth_curve_overrides.map((item) => asObject(item) ?? {})
    : [];
  const constellations = Array.isArray(workingProposal?.constellations)
    ? workingProposal.constellations.map((item) => asObject(item) ?? {})
    : [];
  const changed = Boolean(workspace && workingProposal
    && JSON.stringify(workspace.working_proposal) !== JSON.stringify(workingProposal));
  const reportedChange = useRef(false);

  useEffect(() => {
    if (changed && !reportedChange.current) {
      reportedChange.current = true;
      onDiagnosticStatus?.("STALE", "数值修复副本已有未保存修改；原始诊断保留为历史，当前状态尚未重新校验。");
    } else if (!changed) {
      reportedChange.current = false;
    }
  }, [changed, onDiagnosticStatus]);

  const updateValue = (key: string, value: string) => {
    if (!workingProposal) return;
    const next = structuredClone(workingProposal);
    const nextValues = {...(asObject(next.values) ?? {})};
    if (value.trim() === "") delete nextValues[key];
    else nextValues[key] = value.trim();
    next.values = nextValues;
    setWorkingProposal(next);
    setNotice(null);
  };

  const updateGrowthCurve = (index: number, patch: JsonObject) => {
    if (!workingProposal) return;
    const next = structuredClone(workingProposal);
    const curves = Array.isArray(next.growth_curve_overrides) ? next.growth_curve_overrides.map((item) => asObject(item) ?? {}) : [];
    if (curves[index]) curves[index] = {...curves[index], ...patch};
    next.growth_curve_overrides = curves;
    setWorkingProposal(next);
    setNotice(null);
  };

  const updateGrowthAnchor = (curveIndex: number, level: number, value: string) => {
    if (!workingProposal) return;
    const next = structuredClone(workingProposal);
    const curves = Array.isArray(next.growth_curve_overrides) ? next.growth_curve_overrides.map((item) => asObject(item) ?? {}) : [];
    const curve = curves[curveIndex];
    const anchors = Array.isArray(curve?.anchors) ? curve.anchors.map((item) => asObject(item) ?? {}) : [];
    const anchorIndex = anchors.findIndex((item) => item.level === level);
    if (anchorIndex >= 0) anchors[anchorIndex] = {...anchors[anchorIndex], factor: value};
    else anchors.push({level, factor: value});
    if (curve) curve.anchors = anchors;
    next.growth_curve_overrides = curves;
    setWorkingProposal(next);
    setNotice(null);
  };

  const removeGrowthAnchor = (curveIndex: number, anchorIndex: number) => {
    if (!workingProposal) return;
    const next = structuredClone(workingProposal);
    const curves = Array.isArray(next.growth_curve_overrides)
      ? next.growth_curve_overrides.map((item) => asObject(item) ?? {})
      : [];
    const curve = curves[curveIndex];
    const anchors = Array.isArray(curve?.anchors) ? [...curve.anchors] : [];
    anchors.splice(anchorIndex, 1);
    if (curve) curve.anchors = anchors;
    next.growth_curve_overrides = curves;
    setWorkingProposal(next);
    setNotice(null);
  };

  const updateConstellation = (id: string, patch: JsonObject) => {
    if (!workingProposal) return;
    const next = structuredClone(workingProposal);
    const values = Array.isArray(next.constellations) ? next.constellations.map((item) => asObject(item) ?? {}) : [];
    const index = values.findIndex((item) => item.id === id);
    if (index >= 0) values[index] = {...values[index], ...patch};
    else values.push({id, name: "", effect: "", ...patch});
    next.constellations = values;
    setWorkingProposal(next);
    setNotice(null);
  };

  const updateModeOverride = (constellationId: string, overrideIndex: number, patch: JsonObject) => {
    if (!workingProposal) return;
    const next = structuredClone(workingProposal);
    const values = Array.isArray(next.constellations) ? next.constellations.map((item) => asObject(item) ?? {}) : [];
    let constellationIndex = values.findIndex((item) => item.id === constellationId);
    if (constellationIndex < 0) {
      values.push({id: constellationId, name: "", effect: "", q_mode_overrides: []});
      constellationIndex = values.length - 1;
    }
    const constellation = values[constellationIndex];
    const overrides = Array.isArray(constellation?.q_mode_overrides) ? constellation.q_mode_overrides.map((item) => asObject(item) ?? {}) : [];
    if (overrides[overrideIndex]) overrides[overrideIndex] = {...overrides[overrideIndex], ...patch};
    if (constellation) constellation.q_mode_overrides = overrides;
    next.constellations = values;
    setWorkingProposal(next);
    setNotice(null);
  };

  const qSkill = asObject(asObject(run.skill_proposal)?.skills)?.q;
  const qModeNames = asArray(asObject(qSkill)?.modes).flatMap((item) => {
    const mode = asObject(item);
    const name = typeof mode?.mode_name === "string" ? mode.mode_name : typeof mode?.name === "string" ? mode.name : "";
    return name ? [name] : [];
  });
  const constellationCards = Array.from({length: 6}, (_, index) => {
    const id = `C${index + 1}`;
    return constellations.find((item) => item.id === id) ?? {id, name: "", effect: ""};
  });

  const addGrowthCurve = () => {
    if (!workingProposal) return;
    const next = structuredClone(workingProposal);
    const current = Array.isArray(next.growth_curve_overrides) ? [...next.growth_curve_overrides] : [];
    current.push({
      curve_id: `custom_curve_${Date.now()}`,
      target_ids: [],
      anchors: [{level: 6, factor: ""}, {level: 12, factor: ""}, {level: 15, factor: ""}],
    });
    next.growth_curve_overrides = current;
    setWorkingProposal(next);
    setNotice(null);
  };

  const addModeOverride = (constellationId: string) => {
    if (!workingProposal) return;
    const next = structuredClone(workingProposal);
    const values = Array.isArray(next.constellations) ? next.constellations.map((item) => asObject(item) ?? {}) : [];
    let index = values.findIndex((item) => item.id === constellationId);
    if (index < 0) {
      values.push({id: constellationId, name: "", effect: "", q_mode_overrides: []});
      index = values.length - 1;
    }
    const item = values[index];
    const overrides = Array.isArray(item.q_mode_overrides) ? [...item.q_mode_overrides] : [];
    overrides.push({
      mode_name: "",
      action_time_seconds: null,
      axis_duration_seconds: null,
      first_beat_window_seconds: null,
      maximum_gap_after_first_beat_seconds: null,
      second_beat_gap_bonus_seconds: null,
    });
    values[index] = {...item, q_mode_overrides: overrides};
    next.constellations = values;
    setWorkingProposal(next);
    setNotice(null);
  };

  const addAxisFollowup = (constellationId: string) => {
    updateConstellation(constellationId, {
      axis_followup: {source_target_id: "", ratio: "", condition: "legal_reaction_and_second_beat", maximum_triggers_per_axis: 1},
    });
  };

  const save = async () => {
    if (!workspace || !workingProposal) return;
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.saveCombatSkillKitStageCRepairWorkspace(run.run_id, {
        expected_run_revision: workspace.run_revision,
        expected_repair_revision: workspace.repair_revision,
        source_digest: workspace.source_digest,
        base_digest: workspace.base_digest,
        working_proposal: workingProposal,
      });
      setFromWorkspace(result);
      setNotice("数值修复已保存为独立加密修订；Stage A、B 与当前草稿未改变。");
      onDiagnosticStatus?.("STALE", "数值修复修订已保存；仍需重新运行 Stage C 严格校验。");
    } catch (reason) {
      setError(reason instanceof ApiClientError ? reason.message : "保存数值修复副本失败。");
      onDiagnosticStatus?.("REVALIDATION_FAILED", "数值修复副本保存失败；原始诊断和草稿状态未改变。");
    } finally {
      setBusy(false);
    }
  };

  const validate = async () => {
    if (!workspace || changed || workspace.status === "NOT_SAVED") return;
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.validateCombatSkillKitStageCRepairWorkspace(run.run_id, {
        run_revision: workspace.run_revision,
        repair_revision: workspace.repair_revision,
        working_digest: workspace.working_digest,
      });
      setWorkspace(result);
      setNotice(result.validation.status === "STRUCTURE_VALIDATED"
        ? "Stage C 数值目标与六命座严格校验通过；下一步仅运行确定性编译。"
        : "Stage C 校验未通过；请按字段错误继续补充。没有调用模型。");
      onDiagnosticStatus?.(result.validation.status === "STRUCTURE_VALIDATED" ? "REVALIDATED" : "REVALIDATION_FAILED", result.validation.status === "STRUCTURE_VALIDATED"
        ? "Stage C 数值与命座已通过严格结构复核；确定性编译和机制执行尚未运行。"
        : "Stage C 严格校验仍未通过；旧诊断保留，尚未标记为已解决。");
    } catch (reason) {
      setError(reason instanceof ApiClientError ? reason.message : "Stage C 离线校验失败。");
      onDiagnosticStatus?.("REVALIDATION_FAILED", "Stage C 严格结构复核未完成；问题仍保持未解决状态。");
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!workspace || changed || !confirmed || workspace.validation.status !== "STRUCTURE_VALIDATED") return;
    setBusy(true);
    setError(null);
    try {
      const result = await apiClient.applyCombatSkillKitStageCRepairWorkspace(run.run_id, {
        confirmed: true,
        expected_run_revision: workspace.run_revision,
        expected_repair_revision: workspace.repair_revision,
        working_digest: workspace.working_digest,
      });
      onApplied(result);
      setNotice("数值提案已确认；现在只排队运行确定性编译，不会调用 Provider。");
      onDiagnosticStatus?.("APPLIED", "数值与命座修复已应用，确定性编译已排队；最终状态仍待返回。");
    } catch (reason) {
      setError(reason instanceof ApiClientError ? reason.message : "应用数值修复失败；任务保持原状态。");
      onDiagnosticStatus?.("REVALIDATION_FAILED", "修复应用失败或修订冲突；原任务和草稿保持不变。");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="field-card full combat-stage-b-repair" aria-label="Stage C 数值人工修复工作区" data-testid="stage-c-repair-workspace">
      <header className="combat-stage-b-repair-heading"><div><p className="section-label">Stage C 数值补充 · 离线操作</p><strong>只编辑数值提案，不修改 Stage A、Stage B、当前草稿或 Canon</strong></div><button className="button-secondary" disabled={busy || loading} onClick={() => void loadWorkspace()}>重新读取</button></header>
      {loading && <p>正在读取本机加密 Stage C 工件…</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
      {notice && <p className="status-notice" role="status">{notice}</p>}
      {workspace && workingProposal && <>
        <p>修订 {workspace.repair_revision} · 加密状态 {workspace.status} · Provider 调用 0</p>
        <section className="combat-stage-b-repair-section" aria-label="Stage C 数值目标">
          <h3>数值目标</h3>
          <p>只填写明确列出的目标。空值保持缺失；没有默认数值。成长曲线仍使用已有标准曲线或明确的自定义锚点。</p>
          <div className="combat-numeric-repair-targets">
          {workspace.targets.map((target, index) => <label className="skill-field" key={target.key} data-diagnostic-path={`values.${target.key}`}>
              <span>{numericTargetLabel(target.key, index)} · {target.unit === "percent_atk" ? "攻击力百分比" : target.unit === "flat" ? "固定数值" : target.unit}</span>
              <small>{target.purpose}</small>
            <input inputMode="decimal" aria-label={`数值 ${numericTargetLabel(target.key, index)}`} value={typeof values[target.key] === "string" || typeof values[target.key] === "number" ? String(values[target.key]) : ""} onChange={(event) => updateValue(target.key, event.target.value)} placeholder="缺失时留空，填写后由校验器检查" />
            </label>)}
          </div>
        </section>
        <section className="combat-stage-b-repair-section" aria-label="自定义成长曲线可视化编辑">
          <div className="combat-repair-actions-heading"><h3>自定义成长曲线</h3><button className="button-secondary" type="button" disabled={busy || growthOverrides.length >= 16} onClick={addGrowthCurve}>添加成长曲线</button></div>
          <p>曲线只能关联上方已定义的数值参数；6、12、15 级锚点系数必须由你依据设计填写，不会自动补造。</p>
          {growthOverrides.length === 0 && <p>当前没有自定义曲线；校验仍会使用已有标准曲线规则。</p>}
          {growthOverrides.map((curve, index) => {
            const curveTargets = asArray(curve.target_ids).filter((value): value is string => typeof value === "string");
            const curveTargetLabels = curveTargets.map((targetId) => {
              const targetIndex = workspace.targets.findIndex((target) => target.key === targetId);
              const target = workspace.targets[targetIndex];
              return target
                ? `${numericTargetLabel(targetId, targetIndex)}（${target.purpose}）`
                : numericTargetLabel(targetId, index);
            });
            const anchors = asArray(curve.anchors).map((item) => asObject(item) ?? {});
            const seenLevels = new Set<number>();
            const extraAnchors = anchors.flatMap((anchor, anchorIndex) => {
              const level = typeof anchor.level === "number" ? anchor.level : null;
              if (level !== null && [6, 12, 15].includes(level) && !seenLevels.has(level)) {
                seenLevels.add(level);
                return [];
              }
              return [{anchorIndex, level}];
            });
            return <article className="combat-growth-repair-card" key={`${String(curve.curve_id)}-${index}`} data-diagnostic-path={`growth_curve_overrides[${index}]`}>
              <h4>自定义曲线 {index + 1}</h4>
              <p>当前关联数值：{curveTargetLabels.join("、") || "尚未选择"}</p>
              <label className="skill-field"><span>应用到数值参数</span><select
                multiple
                aria-label={`成长曲线 ${index + 1}关联的数值参数`}
                value={curveTargets}
                onChange={(event) => updateGrowthCurve(index, {target_ids: Array.from(event.currentTarget.selectedOptions, (option) => option.value)})}
              >{workspace.targets.map((target, targetIndex) => <option key={target.key} value={target.key}>{numericTargetLabel(target.key, targetIndex)} · {target.purpose}</option>)}</select></label>
              <div className="combat-repair-grid">
                {[6, 12, 15].map((level) => {
                  const anchorIndex = anchors.findIndex((anchor) => anchor.level === level);
                  const factor = anchorIndex >= 0 ? String(anchors[anchorIndex].factor ?? "") : "";
                  return <label className="skill-field" key={level} data-diagnostic-path={`growth_curve_overrides[${index}].anchors[${anchorIndex >= 0 ? anchorIndex : level === 6 ? 0 : level === 12 ? 1 : 2}].factor`}>
                    <span>{level} 级成长系数</span>
                    <input inputMode="decimal" aria-label={`成长曲线 ${index + 1} ${level}级系数`} value={factor} onChange={(event) => updateGrowthAnchor(index, level, event.target.value)} />
                  </label>;
                })}
              </div>
              {extraAnchors.length > 0 && <ul className="combat-repair-errors" aria-label={`成长曲线 ${index + 1} 多余锚点`}>
                {extraAnchors.map(({anchorIndex, level}) => <li key={`${index}-${anchorIndex}`} data-diagnostic-path={`growth_curve_overrides[${index}].anchors[${anchorIndex}]`}>
                  <strong>{level === null ? `第 ${anchorIndex + 1} 条锚点无法识别` : `等级 ${level} 锚点重复或不受支持`}</strong>
                  <button className="button-secondary" type="button" disabled={busy} onClick={() => removeGrowthAnchor(index, anchorIndex)}>删除此条锚点</button>
                </li>)}
              </ul>}
              <details className="combat-repair-readonly-details"><summary>查看曲线技术引用</summary><code>{String(curve.curve_id ?? "未命名曲线")}</code><p>原始目标标识：{curveTargets.join("、") || "未选择"}</p></details>
            </article>;
          })}
        </section>
        <section className="combat-stage-b-repair-section" aria-label="六命座可视化编辑">
          <h3>六命座</h3>
          <p>每个命座分别编辑名称和效果。结构化机制修饰由系统校验；无法理解的字段保留在开发者详情中。</p>
          <div className="combat-constellation-repair-grid">
            {constellationCards.map((constellation, index) => {
              const id = String(constellation.id);
              const modeOverrides = asArray(constellation.q_mode_overrides).map((item) => asObject(item) ?? {});
              const followup = asObject(constellation.axis_followup);
              const modifierList = asArray(constellation.mechanic_modifiers);
              return <article className="combat-constellation-repair-card" key={id} data-diagnostic-path={`constellations[${index}]`}>
                <h4>{id}</h4>
                <label className="skill-field" data-diagnostic-path={`constellations[${index}].name`}><span>命座名称</span><input aria-label={`${id}命座名称`} value={String(constellation.name ?? "")} onChange={(event) => updateConstellation(id, {name: event.target.value})} /></label>
                <label className="skill-field" data-diagnostic-path={`constellations[${index}].effect`}><span>命座效果</span><textarea aria-label={`${id}命座效果`} rows={3} value={String(constellation.effect ?? "")} onChange={(event) => updateConstellation(id, {effect: event.target.value})} /></label>
                {id === "C2" && <label className="combat-repair-toggle"><input type="checkbox" checked={constellation.target_reassignment_on_invalidation === true} onChange={(event) => updateConstellation(id, {target_reassignment_on_invalidation: event.target.checked})} />目标失效后重新分配目标</label>}
                {(["C1", "C5"].includes(id) && (modeOverrides.length > 0 || qModeNames.length > 0)) && <div className="combat-constellation-mode-repair">
                  <div className="combat-repair-actions-heading"><strong>Q 技能模式时间调整</strong>{qModeNames.length > 0 && <button className="button-secondary" type="button" disabled={busy || modeOverrides.length >= 2} onClick={() => addModeOverride(id)}>添加模式调整</button>}</div>
                  {modeOverrides.map((override, overrideIndex) => <article className="combat-growth-repair-card" key={`${id}-mode-${overrideIndex}`}>
                    <label className="skill-field"><span>Q 技能模式</span><select aria-label={`${id}模式调整 ${overrideIndex + 1}`} value={String(override.mode_name ?? "")} onChange={(event) => updateModeOverride(id, overrideIndex, {mode_name: event.target.value})}><option value="">请选择现有模式</option>{qModeNames.map((name) => <option key={name} value={name}>{name}</option>)}</select></label>
                    <div className="combat-repair-grid">
                      {[
                        ["action_time_seconds", "动作耗时（秒）"],
                        ["axis_duration_seconds", "轴持续时间（秒）"],
                        ["first_beat_window_seconds", "首拍窗口（秒）"],
                        ["maximum_gap_after_first_beat_seconds", "首拍后的最大间隔（秒）"],
                        ...(id === "C1" ? [["second_beat_gap_bonus_seconds", "第二拍间隔加成（秒）"]] : []),
                      ].map(([field, label]) => <label className="skill-field" key={field}><span>{label}</span><input inputMode="decimal" aria-label={`${id} ${label}`} value={override[field] == null ? "" : String(override[field])} onChange={(event) => updateModeOverride(id, overrideIndex, {[field]: event.target.value || null})} /></label>)}
                    </div>
                  </article>)}
                </div>}
                {id === "C6" && <div className="combat-constellation-mode-repair">
                  <strong>C6 轴后追击</strong>
                  {followup
                    ? <div className="combat-repair-grid">
                      <label className="skill-field"><span>追击数值来源</span><select aria-label="C6追击数值来源" value={String(followup.source_target_id ?? "")} onChange={(event) => updateConstellation(id, {axis_followup: {...followup, source_target_id: event.target.value}})}><option value="">请选择已定义数值</option>{workspace.targets.map((target, targetIndex) => <option key={target.key} value={target.key}>{numericTargetLabel(target.key, targetIndex)} · {target.purpose}</option>)}</select></label>
                      <label className="skill-field"><span>追击倍率</span><input aria-label="C6追击倍率" inputMode="decimal" value={String(followup.ratio ?? "")} onChange={(event) => updateConstellation(id, {axis_followup: {...followup, ratio: event.target.value}})} /></label>
                      <p>触发条件：合法反应且稳轴第二拍；每次轴最多触发一次。</p>
                    </div>
                    : <button className="button-secondary" type="button" disabled={busy} onClick={() => addAxisFollowup(id)}>添加 C6 追击效果</button>}
                </div>}
                {modifierList.length > 0 && <details className="combat-repair-readonly-details"><summary>查看机制修饰技术详情（只读）</summary><pre>{formatValue(modifierList)}</pre></details>}
              </article>;
            })}
          </div>
        </section>
        <section className="combat-stage-b-repair-section">
          <h3>修复前后差异</h3>
          {workspace.diff.length === 0 ? <p>尚无修改。</p> : <ul className="combat-repair-diff">{workspace.diff.map((item) => <li key={item.field_path}><strong>{describeDiagnosticPath(item.field_path, run)}</strong><div className="combat-ai-scope-diff"><article><span>修复前</span><pre>{formatValue(item.before)}</pre></article><article><span>建议内容</span><pre>{formatValue(item.after)}</pre></article></div><details><summary>查看技术字段路径</summary><code>{item.field_path}</code></details></li>)}</ul>}
          {workspace.normalization_operations.length > 0 && <small>已执行保义归一化：{workspace.normalization_operations.join("、")}</small>}
          {workspace.validation.field_errors.length > 0
            ? <ul className="combat-repair-errors">{workspace.validation.field_errors.map((item, index) => <li key={`${item.field_path}-${index}`}><strong>{describeDiagnosticPath(item.field_path, run)}</strong><span>{growthAnchorRepairMessage(item.field_path, workingProposal, workspace.targets) ?? item.message ?? "此项仍未通过结构校验，请继续修复。"}</span><details><summary>查看开发者诊断</summary><code>{item.field_path} · {item.rule_code} · {item.error_type}</code></details></li>)}</ul>
            : workspace.validation.status === "STRUCTURE_VALIDATED" && <p className="status-notice">数值目标与六命座校验通过；确定性编译尚未运行。</p>}
          <div className="combat-repair-actions"><button className="button-secondary" disabled={busy || !changed} onClick={() => void save()}>保存加密数值修订</button><button className="button-secondary" disabled={busy || changed || workspace.status === "NOT_SAVED"} onClick={() => void validate()}>离线重新校验</button></div>
          <label className="combat-repair-confirm"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />我已检查数值与命座差异，确认应用后仅运行确定性编译。</label>
          <button className="button-primary" disabled={busy || changed || !confirmed || workspace.validation.status !== "STRUCTURE_VALIDATED" || workspace.status === "NOT_SAVED"} onClick={() => void apply()}>确认应用并运行离线编译</button>
        </section>
      </>}
    </section>
  );
}

