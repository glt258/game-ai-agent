"use client";

import Link from "next/link";
import {useMemo, useState} from "react";

import {
  v6B1RevisionApi,
  V6B1RevisionApiError,
  type JsonObject,
  type V6B1Diagnosis,
  type V6B1Handoff,
  type V6B1Revision,
  type V6B1RevisionOperation,
} from "./v6-b1-revision-api";

const DEFAULT_RUN_ID = "23a31aabf872471cb4a88ba63433f3dc";
const SKILL_SLOTS = ["basic_attack", "passive", "e", "q", "support", "r"];
const RECIPIENTS = ["self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "team", "partner"];

type PendingOperation = V6B1RevisionOperation & {approved: boolean};
type RevisionIssueSource = Pick<V6B1Diagnosis, "issues" | "root_cause_groups" | "revision_items">;

function pointerTokens(path: string): string[] {
  return path.slice(1).split("/").map((token) => token.replace(/~1/g, "/").replace(/~0/g, "~"));
}

function readPointer(source: unknown, path: string): unknown {
  let current: unknown = source;
  for (const token of pointerTokens(path)) {
    if (Array.isArray(current)) {
      const index = Number(token);
      if (!Number.isInteger(index) || index < 0 || index >= current.length) return undefined;
      current = current[index];
    } else if (current && typeof current === "object") {
      current = (current as Record<string, unknown>)[token];
    } else {
      return undefined;
    }
  }
  return current;
}

function fieldLabel(path: string): string {
  const last = path.split("/").at(-1) ?? path;
  const labels: Record<string, string> = {
    resource_ref: "资源引用",
    state_ref: "状态引用",
    gap_ref: "Runtime GAP",
    gap: "新增 GAP 说明",
    when: "触发时点",
    alternate_moments: "备选时点",
    mode: "Q 模式",
    reacting_to: "反应目标",
    collaboration: "协同技能槽",
    benefit: "协同收益",
    steps: "操作路径",
    text: "效果说明",
  };
  return labels[last] ?? last;
}

function displayValue(value: unknown, effectName?: (ref: string) => string): string {
  if (value === undefined) return "未填写";
  if (value === null) return "null";
  if (typeof value === "string") return value || "空文本";
  if (Array.isArray(value)) {
    return value.map((item) => {
      if (item && typeof item === "object" && "effect_ref" in item) {
        const ref = String((item as {effect_ref: unknown}).effect_ref);
        return effectName?.(ref) ?? ref;
      }
      return String(item);
    }).join(" → ") || "空列表";
  }
  if (typeof value === "object") return "已填写结构";
  return String(value);
}

const STRUCTURED_FIELD_LABELS: Record<string, string> = {
  effect_ref: "效果引用",
  slot: "技能槽",
  effect: "效果意图",
  status: "状态",
  role_in_loop: "战斗职责",
  duty: "职责说明",
  input_type: "技能输入类型",
  cost: "激活成本模式",
  activation_cost_mode: "激活成本模式",
  modes: "技能模式",
  constraints: "设计约束",
  text: "机制说明",
  recipient: "作用对象",
  when: "触发时点",
  state_ref: "状态",
  resource_ref: "资源",
  resource_id: "资源 ID",
  window_state_ref: "窗口状态",
  gap_ref: "Runtime GAP",
  feature_refs: "Stage A Feature",
  team_synergy_refs: "队伍协同",
  mode: "Q 模式",
  reacting_to: "反应目标",
  benefit: "协同收益",
  collaboration: "协同技能槽",
  choice_ref: "Stage A Choice",
  opportunity_cost_ref: "机会成本绑定",
  action: "操作选择",
  condition: "操作条件",
  risk: "风险与代价",
  consequence: "核心代价",
  steps: "操作顺序",
  lifetime: "State 生命周期",
  state_id: "State ID",
  expires_on: "失效边界",
  purpose: "State 用途",
  name: "名称",
  design_intent: "设计意图",
  gap_id: "Runtime GAP ID",
  missing_capability: "缺失 Runtime 能力",
};

function referenceLabel(
  field: string,
  reference: string,
  diagnosis: V6B1Diagnosis | null,
  intent: V6B1Diagnosis["intent"] | null,
): string {
  if (field === "resource_ref") {
    const resource = diagnosis?.frozen_bindings.resources.find(
      (item) => String(item.resource_ref) === reference,
    );
    return resource ? `${String(resource.name)} (${String(resource.resource_id)})` : reference;
  }
  if (field === "state_ref" || field === "window_state_ref") {
    const state = intent?.states.find((item) => String(item.state_ref) === reference);
    return state ? `${String(state.name)} (${reference})` : reference;
  }
  if (field === "gap_ref") {
    const gap = diagnosis?.frozen_bindings.runtime_gaps.find(
      (item) => String(item.gap_ref) === reference,
    );
    return gap ? `${String(gap.gap_id)} (${reference})` : reference;
  }
  if (field === "feature_refs") {
    const feature = diagnosis?.frozen_bindings.features.find(
      (item) => String(item.feature_ref) === reference,
    );
    return feature ? `${String(feature.feature_id)} (${reference})` : reference;
  }
  if (field === "team_synergy_refs") {
    const synergy = diagnosis?.frozen_bindings.team_synergies.find(
      (item) => String(item.team_synergy_ref) === reference,
    );
    return synergy
      ? `${String(synergy.trigger)}：${String(synergy.effect)} (${reference})`
      : reference;
  }
  return reference;
}

function displayStructuredValue(
  value: unknown,
  effectName: (ref: string) => string,
  diagnosis: V6B1Diagnosis | null,
  intent: V6B1Diagnosis["intent"] | null,
): string {
  if (Array.isArray(value)) {
    return value.map((item) => {
      if (item && typeof item === "object" && "effect_ref" in item) {
        return effectName(String((item as {effect_ref: unknown}).effect_ref));
      }
      return displayStructuredValue(item, effectName, diagnosis, intent);
    }).join(" → ") || "空列表";
  }
  if (!value || typeof value !== "object") return displayValue(value, effectName);

  const details = Object.entries(value as Record<string, unknown>)
    .filter(([key]) => Object.prototype.hasOwnProperty.call(STRUCTURED_FIELD_LABELS, key))
    .map(([key, item]) => {
      const label = STRUCTURED_FIELD_LABELS[key];
      const formatReference = (reference: unknown) => typeof reference === "string"
        ? referenceLabel(key, reference, diagnosis, intent)
        : displayStructuredValue(reference, effectName, diagnosis, intent);
      const formatted = ["resource_ref", "state_ref", "window_state_ref", "gap_ref",
        "feature_refs", "team_synergy_refs"].includes(key)
        ? Array.isArray(item) ? item.map(formatReference).join("、") : formatReference(item)
        : displayStructuredValue(item, effectName, diagnosis, intent);
      return `${label}：${formatted}`;
    });
  return details.length > 0 ? details.join("；") : "包含未展开的结构字段";
}

function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    SCHEMA_INVALID: "结构不合法",
    NEEDS_DECISION: "仍需策划决定",
    READY_FOR_B2_WITH_GAPS: "可交接，保留 Runtime GAP",
    READY_FOR_B2: "可交接，无已登记 GAP",
    PREPARED_FOR_B2_REVIEW: "已准备交接候选",
  };
  return labels[status] ?? status;
}

export function V6B1RevisionWorkspace() {
  const [runId, setRunId] = useState(DEFAULT_RUN_ID);
  const [diagnosis, setDiagnosis] = useState<V6B1Diagnosis | null>(null);
  const [activeRevision, setActiveRevision] = useState<V6B1Revision | null>(null);
  const [revisionList, setRevisionList] = useState<V6B1Diagnosis["revisions"]>([]);
  const [pendingOperations, setPendingOperations] = useState<PendingOperation[]>([]);
  const [selectedPath, setSelectedPath] = useState("");
  const [editedField, setEditedField] = useState<{path: string; value: unknown} | null>(null);
  const [stepToAdd, setStepToAdd] = useState("");
  const [spendEffect, setSpendEffect] = useState({
    effect_ref: "",
    slot: "",
    resource_ref: "",
    when: "",
    recipient: "",
    text: "",
  });
  const [revisionConfirmed, setRevisionConfirmed] = useState(false);
  const [handoffConfirmed, setHandoffConfirmed] = useState(false);
  const [handoff, setHandoff] = useState<V6B1Handoff | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const intent = activeRevision?.intent ?? diagnosis?.intent ?? null;
  const issueSource: RevisionIssueSource | null = activeRevision?.validation
    ? activeRevision.validation
    : diagnosis;
  const revisionBaseId = activeRevision?.revision_id ?? null;
  const revisionBaseSha = activeRevision?.candidate_sha256
    ?? diagnosis?.source_identity.response_sha256
    ?? "";
  const readyForHandoff = activeRevision?.b2_handoff_eligible === true;
  const authorizedSpendSlots = diagnosis?.frozen_bindings.resources
    .find((item) => item.resource_ref === spendEffect.resource_ref)?.spent_by_slots;
  const spendSlots = Array.isArray(authorizedSpendSlots)
    ? authorizedSpendSlots.map(String)
    : [];
  const effectRows = useMemo(() => {
    const existing = intent?.effects ?? [];
    const added = pendingOperations
      .filter((item) => item.path === "/effects/-" && item.op === "add")
      .map((item) => item.value)
      .filter((value): value is JsonObject => Boolean(value && typeof value === "object"));
    return [...existing, ...added];
  }, [intent, pendingOperations]);
  const effectLabel = (ref: string) => {
    const effect = effectRows.find((row) => row.effect_ref === ref);
    return effect ? String(effect.slot) + " · " + String(effect.text) : "未找到效果 " + ref;
  };
  const currentValue = selectedPath && intent ? readPointer(intent, selectedPath) : undefined;
  const fieldValue = editedField?.path === selectedPath
    ? editedField.value
    : currentValue === undefined ? "" : currentValue;
  const setFieldValue = (value: unknown) => {
    if (selectedPath) setEditedField({path: selectedPath, value});
  };
  const allowedChoiceSteps = selectedPath.endsWith("/steps");
  const definedSlots = SKILL_SLOTS.filter((slot) => {
    const role = intent?.roles[slot];
    return role !== null && role !== undefined;
  });

  const readWorkspace = async () => {
    const normalizedRunId = runId.trim();
    if (!normalizedRunId) {
      setError("请输入隔离 B1 Run ID。");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    setActiveRevision(null);
    setHandoff(null);
    setHandoffConfirmed(false);
    setPendingOperations([]);
    setRevisionConfirmed(false);
    setSelectedPath("");
    setEditedField(null);
    setStepToAdd("");
    try {
      const [nextDiagnosis, revisions] = await Promise.all([
        v6B1RevisionApi.diagnosis(normalizedRunId),
        v6B1RevisionApi.revisions(normalizedRunId),
      ]);
      setDiagnosis(nextDiagnosis);
      setRevisionList(revisions.revisions);
      setNotice("已读取 " + nextDiagnosis.issues.length + " 条发现、"
        + nextDiagnosis.root_cause_groups.length + " 个根因组。原始 Artifact 保持只读。");
    } catch (reason) {
      setDiagnosis(null);
      setRevisionList([]);
      setError(reason instanceof V6B1RevisionApiError ? reason.message : "读取隔离 B1 诊断失败。");
    } finally {
      setBusy(false);
    }
  };

  const openRevision = async (revisionId: string) => {
    setBusy(true);
    setError(null);
    setPendingOperations([]);
    setRevisionConfirmed(false);
    setEditedField(null);
    setStepToAdd("");
    setHandoff(null);
    setHandoffConfirmed(false);
    try {
      const revision = await v6B1RevisionApi.revision(runId, revisionId);
      setActiveRevision(revision);
      setNotice("已重新读取修订 V" + revision.version + "，完整复验状态："
        + statusLabel(revision.validation.status) + "。");
    } catch (reason) {
      setError(reason instanceof V6B1RevisionApiError ? reason.message : "重新读取修订版本失败。");
    } finally {
      setBusy(false);
    }
  };

  const queueOperation = (operation: V6B1RevisionOperation) => {
    setRevisionConfirmed(false);
    setHandoffConfirmed(false);
    setPendingOperations((previous) => {
      const existing = previous.findIndex((item) => item.path === operation.path);
      const queued: PendingOperation = {...operation, approved: false};
      if (existing < 0) return [...previous, queued];
      return previous.map((item, index) => index === existing ? queued : item);
    });
    setNotice("修改已加入本地修订草稿。逐条勾选批准路径后才能提交。");
  };

  const queueFieldChange = () => {
    if (!selectedPath || !intent) return;
    const exists = currentValue !== undefined;
    if (JSON.stringify(currentValue) === JSON.stringify(fieldValue)) {
      setError("当前值没有变化。");
      return;
    }
    queueOperation({
      op: exists ? "replace" : "add",
      path: selectedPath,
      expected: exists ? currentValue : null,
      value: fieldValue,
    });
    setError(null);
  };

  const addSpendEffect = () => {
    const reference = spendEffect.effect_ref.trim();
    const text = spendEffect.text.trim();
    if (!reference || !text || !spendEffect.slot || !spendEffect.resource_ref
      || !spendEffect.when || !spendEffect.recipient) {
      setError("新增 Resource spend 需要人工填写 effect_ref、技能槽、资源、时点、目标和说明。");
      return;
    }
    if (effectRows.some((effect) => effect.effect_ref === reference)) {
      setError("该 effect_ref 已存在，请人工选择另一个本地引用名。");
      return;
    }
    queueOperation({
      op: "add",
      path: "/effects/-",
      expected: null,
      value: {
        effect_ref: reference,
        slot: spendEffect.slot,
        effect: "spend",
        text,
        recipient: spendEffect.recipient,
        when: spendEffect.when,
        resource_ref: spendEffect.resource_ref,
      },
    });
    setError(null);
  };

  const saveRevision = async () => {
    if (!diagnosis || !intent || pendingOperations.length === 0) return;
    if (pendingOperations.some((operation) => !operation.approved) || !revisionConfirmed) {
      setError("请逐项批准每个变化路径，并确认本次修订内容。");
      return;
    }
    if (pendingOperations.length > 32) {
      setError("单个修订最多包含 32 个字段操作。");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const revision = await v6B1RevisionApi.saveRevision(runId, {
        source_identity: diagnosis.source_identity,
        base_revision_id: revisionBaseId,
        base_candidate_sha256: revisionBaseSha,
        approved_paths: pendingOperations.map((operation) => operation.path),
        operations: pendingOperations.map((item) => {
          const operation: V6B1RevisionOperation = {
            op: item.op,
            path: item.path,
            expected: item.expected,
          };
          if (Object.prototype.hasOwnProperty.call(item, "value")) {
            operation.value = item.value;
          }
          return operation;
        }),
        human_confirmed: true,
      });
      setActiveRevision(revision);
      setPendingOperations([]);
      setRevisionConfirmed(false);
      setEditedField(null);
      setStepToAdd("");
      setHandoff(null);
      setHandoffConfirmed(false);
      const revisions = await v6B1RevisionApi.revisions(runId);
      setRevisionList(revisions.revisions);
      setNotice("修订 V" + revision.version + " 已独立保存并完整复验："
        + statusLabel(revision.validation.status) + "。");
    } catch (reason) {
      setError(reason instanceof V6B1RevisionApiError ? reason.message : "保存局部修订失败。");
    } finally {
      setBusy(false);
    }
  };

  const prepareHandoff = async () => {
    if (!activeRevision || !readyForHandoff || !handoffConfirmed) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const prepared = await v6B1RevisionApi.prepareHandoff(runId, {
        revision_id: activeRevision.revision_id,
        candidate_sha256: activeRevision.candidate_sha256,
        human_confirmed: true,
      });
      setHandoff(prepared);
      const revisions = await v6B1RevisionApi.revisions(runId);
      setRevisionList(revisions.revisions);
      setNotice("B2 交接候选已独立保存；没有启动 B2 或调用 Provider。");
    } catch (reason) {
      setError(reason instanceof V6B1RevisionApiError ? reason.message : "准备 B2 交接候选失败。");
    } finally {
      setBusy(false);
    }
  };

  const renderValueEditor = () => {
    if (!selectedPath || !intent || !diagnosis) return <p className="v6-b1-muted">先选择一个根因建议的字段。</p>;
    if (allowedChoiceSteps) {
      const steps = Array.isArray(fieldValue)
        ? fieldValue.filter((item): item is JsonObject => Boolean(item && typeof item === "object"))
        : [];
      const stepRefs = steps.map((step) => String(step.effect_ref ?? ""));
      const selectableEffects = effectRows.filter((effect) => !stepRefs.includes(String(effect.effect_ref)));
      return <div className="v6-b1-choice-steps">
        <p>此列表就是该分支的执行顺序。新增、移除和移动步骤都由策划明确选择。</p>
        {steps.map((step, index) => {
          const ref = String(step.effect_ref ?? "");
          return <div className="v6-b1-step-row" key={ref + "-" + index}>
            <span>{index + 1}. {effectLabel(ref)}</span>
            <div>
              <button className="button-secondary" type="button" aria-label={"上移步骤 " + (index + 1)} disabled={index === 0} onClick={() => {
                const next = [...steps];
                [next[index - 1], next[index]] = [next[index], next[index - 1]];
                setFieldValue(next);
              }}>上移</button>
              <button className="button-secondary" type="button" aria-label={"下移步骤 " + (index + 1)} disabled={index === steps.length - 1} onClick={() => {
                const next = [...steps];
                [next[index + 1], next[index]] = [next[index], next[index + 1]];
                setFieldValue(next);
              }}>下移</button>
              <button className="button-secondary" type="button" aria-label={"移除步骤 " + (index + 1)} onClick={() => setFieldValue(steps.filter((_, itemIndex) => itemIndex !== index))}>移除</button>
            </div>
          </div>;
        })}
        <div className="v6-b1-add-step">
          <select value={stepToAdd} onChange={(event) => setStepToAdd(event.target.value)}>
            <option value="">选择一个效果加入路径</option>
            {selectableEffects.map((effect) => <option key={String(effect.effect_ref)} value={String(effect.effect_ref)}>{effectLabel(String(effect.effect_ref))}</option>)}
          </select>
          <button className="button-secondary" type="button" disabled={!stepToAdd} onClick={() => {
            setFieldValue([...steps, {effect_ref: stepToAdd}]);
            setStepToAdd("");
          }}>加入末尾</button>
        </div>
      </div>;
    }
    const pathEnd = selectedPath.split("/").at(-1) ?? "";
    const frozen = diagnosis.frozen_bindings;
    const selectOptions: string[] | null = pathEnd === "resource_ref"
      ? frozen.resources.map((row) => String(row.resource_ref))
      : pathEnd === "state_ref" || pathEnd === "window_state_ref"
        ? intent.states.map((row) => String(row.state_ref))
        : pathEnd === "gap_ref"
          ? frozen.runtime_gaps.map((row) => String(row.gap_ref))
          : pathEnd === "mode"
            ? diagnosis.q_modes.map((row) => row.name)
            : pathEnd === "collaboration"
              ? definedSlots
              : pathEnd === "when"
                ? diagnosis.allowed_moments
                : pathEnd === "recipient"
                  ? RECIPIENTS
                  : null;

    if (selectOptions) {
      return <label className="v6-b1-field">
        <span>{fieldLabel(selectedPath)}</span>
        <select
          value={fieldValue == null ? "" : String(fieldValue)}
          onChange={(event) => setFieldValue(event.target.value || null)}
        >
          <option value="">未选择 / null</option>
          {selectOptions.map((option) => <option key={option} value={option}>{option}</option>)}
        </select>
      </label>;
    }
    if (pathEnd === "reacting_to" || pathEnd === "team_synergy_refs" || pathEnd === "alternate_moments") {
      const options = pathEnd === "team_synergy_refs"
        ? frozen.team_synergies.map((row) => String(row.team_synergy_ref))
        : pathEnd === "alternate_moments"
          ? diagnosis.allowed_moments
          : definedSlots;
      const selected = new Set(Array.isArray(fieldValue) ? fieldValue.map(String) : []);
      return <fieldset className="v6-b1-multi-select">
        <legend>{fieldLabel(selectedPath)}</legend>
        {options.map((option) => <label key={option}>
          <input
            type="checkbox"
            checked={selected.has(option)}
            onChange={(event) => {
              const next = new Set(selected);
              if (event.target.checked) next.add(option);
              else next.delete(option);
              setFieldValue([...next]);
            }}
          />
          {option}
        </label>)}
      </fieldset>;
    }
    const textValue = typeof fieldValue === "string" ? fieldValue : "";
    return <label className="v6-b1-field">
      <span>{fieldLabel(selectedPath)}</span>
      <textarea rows={3} value={textValue} onChange={(event) => setFieldValue(event.target.value)} />
    </label>;
  };

  return <main className="v6-b1-revision-page">
    <header className="v6-b1-revision-header">
      <div>
        <p className="section-label">隔离 Stage B · 无 Provider</p>
        <h1>机制意图诊断与人工修订</h1>
        <p>原 Run 和加密 Artifact 只读。每次修订独立编号；只有完整 V2 Schema 与 Mapper 通过并经你确认，才会准备 B2 交接候选。</p>
      </div>
      <Link className="button-secondary" href="/skills">返回 Combat Designer</Link>
    </header>

    <section className="v6-b1-run-picker" aria-label="选择隔离 B1 Run">
      <label className="v6-b1-field">
        <span>隔离 B1 Run ID</span>
        <input value={runId} onChange={(event) => setRunId(event.target.value)} spellCheck={false} />
      </label>
      <button className="button-primary" type="button" disabled={busy} onClick={() => void readWorkspace()}>
        {busy ? "处理中…" : "读取原始诊断"}
      </button>
    </section>

    {error && <p className="v6-b1-message error-text" role="alert">{error}</p>}
    {notice && <p className="v6-b1-message" role="status">{notice}</p>}

    {diagnosis && <div className="v6-b1-workspace">
      <section className="v6-b1-source-card">
        <h2>来源与校验</h2>
        <dl>
          <dt>Run</dt><dd>{diagnosis.source_run.run_id} · {diagnosis.source_run.status}</dd>
          <dt>Stage A</dt><dd>{diagnosis.source_identity.source_stage_a_run_id}</dd>
          <dt>Stage A 指纹</dt><dd><code>{diagnosis.source_identity.stage_a_sha256}</code></dd>
          <dt>Artifact</dt><dd>{diagnosis.artifact.status} · {diagnosis.artifact.response_contract}</dd>
          <dt>当前候选</dt><dd>{statusLabel(activeRevision?.validation.status ?? diagnosis.validation_status)}</dd>
          <dt>修订版本</dt><dd>{activeRevision ? "V" + activeRevision.version : "原始响应"}</dd>
          <dt>Provider 请求</dt><dd>0</dd>
        </dl>
      </section>

      <section className="v6-b1-root-causes" aria-label="根因分组">
        <header>
          <div><h2>根因诊断</h2><p>{issueSource?.issues.length ?? 0} 条发现，{issueSource?.root_cause_groups.length ?? 0} 个根因组</p></div>
          {activeRevision && <button className="button-secondary" type="button" onClick={() => {
            setActiveRevision(null);
            setPendingOperations([]);
            setRevisionConfirmed(false);
            setHandoff(null);
            setHandoffConfirmed(false);
            setNotice("已切回只读原始响应。");
          }}>查看原始版本</button>}
        </header>
        {(issueSource?.root_cause_groups ?? []).map((group) => {
          const item = issueSource?.revision_items.find((candidate) => candidate.root_cause_id === group.root_cause_id);
          return <details className="v6-b1-root-cause" key={group.root_cause_id}>
            <summary>
              <strong>{group.issue_codes.join(" · ")}</strong>
              <span>{group.field_paths.join("、")}</span>
            </summary>
            <ul>{group.issue_codes.map((code) => <li key={code}>{code}</li>)}</ul>
            {item ? <>
              <p><strong>原因：</strong>{typeof item.cause === "string" ? item.cause : displayStructuredValue(item.cause, effectLabel, diagnosis, intent)}</p>
              <p><strong>需要策划决定：</strong>{item.required_design_information}</p>
              <p><strong>依赖影响：</strong>{item.dependency_impact}</p>
              <dl>{item.source_paths.map((path) => <div key={path}>
                <dt>{path}</dt><dd>{displayStructuredValue(item.original_values[path], effectLabel, diagnosis, intent)}</dd>
              </div>)}</dl>
            </> : <p className="v6-b1-muted">该项依赖未通过的整份结构或无法从已保存信息可靠判定，保持 UNVERIFIED。</p>}
          </details>;
        })}
      </section>

      <section className="v6-b1-editor" aria-label="受限字段人工修订">
        <header><h2>人工局部修订</h2><p>只显示诊断项允许的字段。字段批准、旧值和来源指纹会在提交时再次校验。</p></header>
        <label className="v6-b1-field">
          <span>选择诊断建议的字段</span>
          <select value={selectedPath} onChange={(event) => {
            setSelectedPath(event.target.value);
            setEditedField(null);
            setStepToAdd("");
          }}>
            <option value="">请选择字段</option>
            {(issueSource?.revision_items ?? []).flatMap((item) => item.suggested_change_scope)
              .filter((path, index, paths) => path !== "/effects/-" && paths.indexOf(path) === index)
              .map((path) => <option key={path} value={path}>{fieldLabel(path)} · {path}</option>)}
          </select>
        </label>
        {selectedPath && <section className="v6-b1-edit-card">
          <p><strong>当前值：</strong>{displayStructuredValue(currentValue, effectLabel, diagnosis, intent)}</p>
          {renderValueEditor()}
          <button className="button-secondary" type="button" onClick={queueFieldChange}>加入字段修订</button>
        </section>}

        <details className="v6-b1-add-effect">
          <summary>人工新增一个独立 Resource spend</summary>
          <p>这里只构造你明确填写的 Resource 操作，不会自动拆分 State consume、选择时点或选择技能槽。</p>
          <div className="v6-b1-form-grid">
            <label className="v6-b1-field"><span>本地 effect_ref</span><input value={spendEffect.effect_ref} onChange={(event) => setSpendEffect({...spendEffect, effect_ref: event.target.value})} /></label>
            <label className="v6-b1-field"><span>Stage A 授权资源</span><select value={spendEffect.resource_ref} onChange={(event) => {
              const resource_ref = event.target.value;
              setSpendEffect({...spendEffect, resource_ref, slot: ""});
            }}><option value="">请选择</option>{diagnosis.frozen_bindings.resources.map((item) => <option key={String(item.resource_ref)} value={String(item.resource_ref)}>{String(item.name)} · {String(item.resource_id)}</option>)}</select></label>
            <label className="v6-b1-field"><span>消费技能槽（由你决定）</span><select value={spendEffect.slot} onChange={(event) => setSpendEffect({...spendEffect, slot: event.target.value})}><option value="">请选择授权槽</option>{spendSlots.map((slot) => <option key={slot} value={slot}>{slot}</option>)}</select></label>
            <label className="v6-b1-field"><span>消费时点</span><select value={spendEffect.when} onChange={(event) => setSpendEffect({...spendEffect, when: event.target.value})}><option value="">请选择</option>{diagnosis.allowed_moments.map((moment) => <option key={moment} value={moment}>{moment}</option>)}</select></label>
            <label className="v6-b1-field"><span>作用对象</span><select value={spendEffect.recipient} onChange={(event) => setSpendEffect({...spendEffect, recipient: event.target.value})}><option value="">请选择</option>{RECIPIENTS.map((recipient) => <option key={recipient} value={recipient}>{recipient}</option>)}</select></label>
            <label className="v6-b1-field v6-b1-wide"><span>机制说明</span><textarea rows={2} value={spendEffect.text} onChange={(event) => setSpendEffect({...spendEffect, text: event.target.value})} /></label>
          </div>
          <p className="v6-b1-muted">新增事件不会自动加入 Choice。请用上方操作路径编辑器明确排列该效果。</p>
          <button className="button-secondary" type="button" onClick={addSpendEffect}>加入独立消费事件</button>
        </details>

        {pendingOperations.length > 0 && <section className="v6-b1-pending">
          <h3>待提交修订 · {pendingOperations.length} 项</h3>
          {pendingOperations.map((operation, index) => <div className="v6-b1-approval-row" key={operation.path + "-" + index}>
            <label className="v6-b1-approval">
              <input type="checkbox" checked={operation.approved} onChange={(event) => {
                setRevisionConfirmed(false);
                setPendingOperations((current) => current.map((item, itemIndex) => itemIndex === index ? {...item, approved: event.target.checked} : item));
              }} />
              <span><strong>{operation.path}</strong><small>预期旧值：{displayStructuredValue(operation.expected, effectLabel, diagnosis, intent)} · 新值：{displayStructuredValue(operation.value, effectLabel, diagnosis, intent)}</small></span>
            </label>
            <button className="button-secondary" type="button" disabled={busy} onClick={() => {
              setRevisionConfirmed(false);
              setPendingOperations((current) => current.filter((_, itemIndex) => itemIndex !== index));
            }}>移除此项</button>
          </div>)}
          <label className="v6-b1-approval">
            <input type="checkbox" checked={revisionConfirmed} onChange={(event) => setRevisionConfirmed(event.target.checked)} />
            <span>我确认本次修订内容和所选字段变化均由我决定。</span>
          </label>
          <button className="button-primary" type="button" disabled={busy || !revisionConfirmed || pendingOperations.some((item) => !item.approved)} onClick={() => void saveRevision()}>
            保存为独立修订并完整复验
          </button>
        </section>}
      </section>

      <section className="v6-b1-history" aria-label="修订版本历史">
        <h2>修订版本与交接记录</h2>
        {revisionList.length === 0 && <p className="v6-b1-muted">尚无修订版本。原始 Artifact 不会被修改。</p>}
        {revisionList.map((revision) => <article key={revision.revision_id}>
          <div><strong>V{revision.version}</strong><span>{statusLabel(revision.validation_status)}</span><code>{revision.candidate_sha256.slice(0, 16)}…</code></div>
          <button className="button-secondary" type="button" disabled={busy} onClick={() => void openRevision(revision.revision_id)}>重新读取审核</button>
        </article>)}
        {(diagnosis.handoffs ?? []).map((item) => <article key={item.handoff_id}>
          <div><strong>B2 交接候选</strong><span>{item.handoff_status}</span><code>{item.candidate_sha256.slice(0, 16)}…</code></div>
          <button className="button-secondary" type="button" disabled={busy} onClick={() => void v6B1RevisionApi.handoff(runId, item.handoff_id).then(setHandoff).catch((reason) => setError(reason instanceof Error ? reason.message : "读取交接候选失败。"))}>重新读取</button>
        </article>)}
      </section>

      {activeRevision && <section className="v6-b1-handoff">
        <h2>机制规划审核</h2>
        <p>当前状态：<strong>{statusLabel(activeRevision.validation.status)}</strong></p>
        {activeRevision.validation.status === "NEEDS_DECISION" && <p>未解决的 Choice、Q、Support 或 Runtime GAP 绑定仍阻断交接。继续修订后需要重新完整校验。</p>}
        <label className="v6-b1-approval">
          <input type="checkbox" checked={handoffConfirmed} onChange={(event) => setHandoffConfirmed(event.target.checked)} disabled={!readyForHandoff || busy} />
          <span>我确认以该版本准备独立 B2 交接候选；此操作不会调用模型。</span>
        </label>
        <button className="button-primary" type="button" disabled={!readyForHandoff || !handoffConfirmed || busy} onClick={() => void prepareHandoff()}>
          准备 B2 交接候选
        </button>
      </section>}

      {handoff && <section className="v6-b1-handoff-result" role="status">
        <h2>交接候选已准备</h2>
        <p>{handoff.handoff_status} · 修订 {handoff.payload.source_revision_version} · B2 {handoff.payload.b2_dispatch_status}</p>
        <p>Runtime GAP 来源：{handoff.payload.runtime_gap_provenance.map((item) => String(item.gap_id)).join("、") || "无"}</p>
      </section>}
    </div>}
  </main>;
}
