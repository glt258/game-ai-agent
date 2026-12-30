"use client";

import {useCallback, useEffect, useMemo, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {
  DamageCalculatorCompareRequest,
  DamageCalculatorCompareResponse,
  DamageCalculatorOptionsResponse,
  DamageCalculatorScenarioInput,
} from "../../lib/api/types";
import styles from "./DamageCalculator.module.css";

type ScenarioValues = Record<keyof DamageCalculatorScenarioInput, string>;
type ScenarioForm = ScenarioValues & {confirmedSkillKey: string; skillLevel: string};

const EMPTY_SCENARIO: ScenarioForm = {
  attack_power: "",
  skill_multiplier_percent: "",
  damage_kind: "skill",
  element_id: "",
  crit_rate_percent: "0",
  crit_damage_percent: "0",
  general_bonus_percent: "0",
  element_bonus_percent: "0",
  skill_bonus_percent: "0",
  condition_bonus_percent: "0",
  timed_bonus_percent: "0",
  reaction_bonus_percent: "0",
  target_defense: "0",
  defense_down_percent: "0",
  flat_defense_reduction: "0",
  defense_penetration_percent: "0",
  target_resistance_percent: "0",
  resistance_modifier_percent: "0",
  confirmedSkillKey: "",
  skillLevel: "1",
};

const SCENARIO_FIELDS: Array<{
  key: keyof DamageCalculatorScenarioInput;
  label: string;
  step?: string;
  min?: string;
  max?: string;
}> = [
  {key: "attack_power", label: "攻击力", step: "any", min: "0"},
  {key: "skill_multiplier_percent", label: "技能倍率 (%)", step: "any", min: "0"},
  {key: "crit_rate_percent", label: "暴击率 (%)", step: "0.1", min: "0", max: "100"},
  {key: "crit_damage_percent", label: "暴击伤害 (%)", step: "0.1", min: "0", max: "500"},
  {key: "general_bonus_percent", label: "通用增伤 (%)", step: "0.1", min: "-100"},
  {key: "element_bonus_percent", label: "属性增伤 (%)", step: "0.1", min: "-100"},
  {key: "skill_bonus_percent", label: "技能增伤 (%)", step: "0.1", min: "-100"},
  {key: "condition_bonus_percent", label: "条件增伤 (%)", step: "0.1", min: "-100"},
  {key: "timed_bonus_percent", label: "限时增伤 (%)", step: "0.1", min: "-100"},
  {key: "reaction_bonus_percent", label: "反应增伤 (%)", step: "0.1", min: "-100"},
  {key: "target_defense", label: "敌方防御", step: "any", min: "0"},
  {key: "defense_down_percent", label: "减防 (%)", step: "0.1", min: "0", max: "100"},
  {key: "flat_defense_reduction", label: "固定减防", step: "any", min: "0"},
  {key: "defense_penetration_percent", label: "防御穿透 (%)", step: "0.1", min: "0", max: "85"},
  {key: "target_resistance_percent", label: "敌方抗性 (%)", step: "0.1", min: "-50", max: "90"},
  {key: "resistance_modifier_percent", label: "减抗 (%)", step: "0.1", min: "-50", max: "90"},
];

const STAGE_FIELDS = [
  ["base_damage", "基础伤害", "number"],
  ["general_bonus", "通用增伤", "percent"],
  ["element_bonus", "属性增伤", "percent"],
  ["skill_bonus", "技能增伤", "percent"],
  ["condition_bonus", "条件增伤", "percent"],
  ["timed_bonus", "限时增伤", "percent"],
  ["reaction_bonus", "反应增伤", "percent"],
  ["damage_bonus_multiplier", "伤害池乘区", "factor"],
  ["effective_defense", "有效防御", "number"],
  ["defense_multiplier", "防御乘区", "factor"],
  ["effective_resistance", "有效抗性", "percent"],
  ["resistance_multiplier", "抗性乘区", "factor"],
  ["expected_crit_multiplier", "暴击期望乘区", "factor"],
  ["minimum_damage_fraction", "最低伤害比例", "percent"],
  ["final_before_target_cap", "最终伤害", "number"],
] as const;

function apiErrorMessage(error: unknown): string {
  if (error instanceof ApiClientError) return error.payload.error.message;
  return "伤害计算器暂时无法读取公式资料，请检查 Studio 服务后重试。";
}

function skillValueKey(value: DamageCalculatorOptionsResponse["confirmed_skill_values"][number]): string {
  return value.character_id + "|" + value.parameter_id;
}

function formatNumber(value: number): string {
  return new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 2}).format(value);
}

function formatStageValue(
  value: number | string | boolean | undefined,
  format: "number" | "factor" | "percent",
): string {
  if (typeof value !== "number") return "待定";
  if (format === "factor") return value.toFixed(3) + "×";
  if (format === "percent") return (value * 100).toFixed(1) + "%";
  return formatNumber(value);
}

function rangeIssue(field: typeof SCENARIO_FIELDS[number], value: string): string | null {
  if (!value.trim()) return null;
  if (field.min !== undefined && Number(value) < Number(field.min)) return `不能小于 ${field.min}`;
  if (field.max !== undefined && Number(value) > Number(field.max)) return `不能大于 ${field.max}`;
  return null;
}

function toScenarioInput(values: ScenarioForm): DamageCalculatorScenarioInput | null {
  if (!values.attack_power.trim() || !values.skill_multiplier_percent.trim()) return null;
  for (const field of SCENARIO_FIELDS) {
    if (!Number.isFinite(Number(values[field.key])) || rangeIssue(field, values[field.key])) return null;
  }
  if (!values.element_id) return null;
  return {
    attack_power: Number(values.attack_power),
    skill_multiplier_percent: Number(values.skill_multiplier_percent),
    damage_kind: values.damage_kind,
    element_id: values.element_id,
    crit_rate_percent: Number(values.crit_rate_percent),
    crit_damage_percent: Number(values.crit_damage_percent),
    general_bonus_percent: Number(values.general_bonus_percent),
    element_bonus_percent: Number(values.element_bonus_percent),
    skill_bonus_percent: Number(values.skill_bonus_percent),
    condition_bonus_percent: Number(values.condition_bonus_percent),
    timed_bonus_percent: Number(values.timed_bonus_percent),
    reaction_bonus_percent: Number(values.reaction_bonus_percent),
    target_defense: Number(values.target_defense),
    defense_down_percent: Number(values.defense_down_percent),
    flat_defense_reduction: Number(values.flat_defense_reduction),
    defense_penetration_percent: Number(values.defense_penetration_percent),
    target_resistance_percent: Number(values.target_resistance_percent),
    resistance_modifier_percent: Number(values.resistance_modifier_percent),
  };
}

function buildRequest(
  options: DamageCalculatorOptionsResponse | null,
  formulaId: string,
  defenseModelId: string,
  defenseReference: string,
  minimumDamageFractionPercent: string,
  scenarioA: ScenarioForm,
  scenarioB: ScenarioForm,
): DamageCalculatorCompareRequest | null {
  const first = toScenarioInput(scenarioA);
  const second = toScenarioInput(scenarioB);
  const reference = Number(defenseReference);
  const minimum = Number(minimumDamageFractionPercent);
  if (
    !options || !formulaId || !defenseModelId || !first || !second
    || !Number.isFinite(reference) || reference <= 0
    || !Number.isFinite(minimum) || minimum <= 0 || minimum > 100
  ) return null;
  return {
    formula_id: formulaId,
    defense_model_id: defenseModelId,
    defense_reference: reference,
    minimum_damage_fraction_percent: minimum,
    scenario_a: first,
    scenario_b: second,
  };
}

function ScenarioResult({
  title,
  result,
}: {
  title: string;
  result: DamageCalculatorCompareResponse["scenario_a"] | null;
}) {
  if (!result) return <article className={styles.resultCard}><h3>{title}</h3><p>填写攻击力、倍率与防御参考值后开始实时计算。</p></article>;
  return (
    <article className={styles.resultCard}>
      <h3>{title}</h3>
      <div className={styles.damageNumbers}>
        <div><span>非暴击</span><strong>{formatNumber(result.non_critical_damage)}</strong></div>
        <div><span>暴击</span><strong>{formatNumber(result.critical_damage)}</strong></div>
        <div className={styles.expectedDamage}><span>期望伤害</span><strong>{formatNumber(result.expected_damage)}</strong></div>
      </div>
      <div className={styles.stageList} aria-label={title + "计算乘区"}>
        {STAGE_FIELDS.map(([key, label, format]) => {
          const value = result.stages[key];
          if (typeof value !== "number") return null;
          return <div className={styles.stageRow} key={key}><span>{label}</span><strong>{formatStageValue(value, format)}</strong></div>;
        })}
      </div>
    </article>
  );
}

function ScenarioEditor({
  title,
  values,
  options,
  onChange,
  onSkillSelect,
  onSkillLevelChange,
}: {
  title: string;
  values: ScenarioForm;
  options: DamageCalculatorOptionsResponse | null;
  onChange: (key: keyof DamageCalculatorScenarioInput, value: string) => void;
  onSkillSelect: (key: string) => void;
  onSkillLevelChange: (level: string) => void;
}) {
  const selectedSkillValue = options?.confirmed_skill_values.find(
    (value) => skillValueKey(value) === values.confirmedSkillKey,
  );
  const hasLevels = (selectedSkillValue?.level_values.length ?? 0) > 1;
  const damageKind = options?.damage_kinds.find((kind) => kind.id === values.damage_kind);

  return (
    <section className={styles.scenarioEditor} aria-label={title + "参数"}>
      <div className={styles.scenarioHeading}><span>{title}</span><small>方案参数</small></div>
      <div className={styles.fieldsGrid}>
        <label className={styles.field}>
          <span>选择已确认角色倍率</span>
          <select aria-label={title + "读取已确认角色倍率"} value={values.confirmedSkillKey} onChange={(event) => onSkillSelect(event.target.value)}>
            <option value="">手动输入倍率</option>
            {options?.confirmed_skill_values.map((value) => (
              <option value={skillValueKey(value)} key={skillValueKey(value)}>
                {value.character_name} · {value.skill_name} · {value.parameter_label}
              </option>
            ))}
          </select>
        </label>
        {hasLevels && selectedSkillValue && (
          <label className={styles.field}>
            <span>技能等级</span>
            <select aria-label={title + "技能等级"} value={values.skillLevel} onChange={(event) => onSkillLevelChange(event.target.value)}>
              {selectedSkillValue.level_values.map((_value, index) => <option value={String(index + 1)} key={index + 1}>{index + 1} 级</option>)}
            </select>
          </label>
        )}
      </div>
      {selectedSkillValue && (
        <p className={styles.skillSourceNote}>
          Canon 已确认角色设计倍率。当前角色 Runtime 尚未完成验证，填入的倍率只用于下方实验公式。
        </p>
      )}
      <div className={styles.fieldsGrid}>
        <label className={styles.field}>
          <span>伤害类型</span>
          <select aria-label={title + "伤害类型"} value={values.damage_kind} onChange={(event) => onChange("damage_kind", event.target.value)}>
            {(options?.damage_kinds ?? []).map((kind) => <option key={kind.id} value={kind.id}>{kind.name}</option>)}
          </select>
        </label>
        <label className={styles.field}>
          <span>属性标记</span>
          <select aria-label={title + "属性标记"} value={values.element_id} onChange={(event) => onChange("element_id", event.target.value)}>
            {(options?.attributes ?? []).map((attribute) => <option key={attribute.id} value={attribute.id}>{attribute.name}</option>)}
          </select>
        </label>
        {SCENARIO_FIELDS.map((field) => {
          const issue = rangeIssue(field, values[field.key]);
          return (
            <label className={styles.field} key={field.key}>
              <span>{field.label}</span>
              <input
                type="number"
                inputMode="decimal"
                aria-label={title + field.label}
                aria-invalid={Boolean(issue)}
                min={field.min}
                max={field.max}
                step={field.step ?? "0.1"}
                value={values[field.key]}
                onChange={(event) => onChange(field.key, event.target.value)}
              />
              {issue && <small role="alert">{issue}</small>}
            </label>
          );
        })}
      </div>
      {damageKind && (!damageKind.critical_allowed || !damageKind.uses_defense || !damageKind.uses_resistance) && (
        <p className={styles.policyNote}>
          当前事件策略：{!damageKind.critical_allowed ? "不计算暴击" : "允许暴击"}；
          {!damageKind.uses_defense ? "不计算防御" : "计算防御"}；
          {!damageKind.uses_resistance ? "不计算抗性" : "计算抗性"}。
        </p>
      )}
    </section>
  );
}

export function DamageCalculator() {
  const [options, setOptions] = useState<DamageCalculatorOptionsResponse | null>(null);
  const [scenarioA, setScenarioA] = useState<ScenarioForm>(EMPTY_SCENARIO);
  const [scenarioB, setScenarioB] = useState<ScenarioForm>(EMPTY_SCENARIO);
  const [formulaId, setFormulaId] = useState("");
  const [defenseModelId, setDefenseModelId] = useState("");
  const [defenseReference, setDefenseReference] = useState("");
  const [minimumDamageFractionPercent, setMinimumDamageFractionPercent] = useState("10");
  const [calculation, setCalculation] = useState<{
    requestKey: string;
    result: DamageCalculatorCompareResponse;
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [optionsAttempt, setOptionsAttempt] = useState(0);
  const [calculationFailure, setCalculationFailure] = useState<{
    requestKey: string;
    message: string;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void apiClient.getDamageCalculatorOptions(controller.signal).then((loaded) => {
      setOptions(loaded);
      setFormulaId(loaded.formulas[0]?.id ?? "");
      setDefenseModelId(loaded.defense_models[0]?.id ?? "");
      const firstAttribute = loaded.attributes[0]?.id ?? "";
      setScenarioA((current) => ({
        ...current,
        element_id: firstAttribute,
        damage_kind: loaded.damage_kinds.find((kind) => kind.id === "skill")?.id ?? loaded.damage_kinds[0]?.id ?? "",
      }));
      setScenarioB((current) => ({
        ...current,
        element_id: firstAttribute,
        damage_kind: loaded.damage_kinds.find((kind) => kind.id === "skill")?.id ?? loaded.damage_kinds[0]?.id ?? "",
      }));
      setLoadError(null);
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setLoadError(apiErrorMessage(error));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [optionsAttempt]);

  const request = useMemo(
    () => buildRequest(
      options,
      formulaId,
      defenseModelId,
      defenseReference,
      minimumDamageFractionPercent,
      scenarioA,
      scenarioB,
    ),
    [options, formulaId, defenseModelId, defenseReference, minimumDamageFractionPercent, scenarioA, scenarioB],
  );
  const requestKey = request ? JSON.stringify(request) : "";
  const result = calculation?.requestKey === requestKey ? calculation.result : null;
  const calculationError = calculationFailure?.requestKey === requestKey
    ? calculationFailure.message
    : null;

  useEffect(() => {
    if (!request || !requestKey) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void apiClient.compareDamageScenarios(request, controller.signal).then((calculated) => {
        setCalculation({requestKey, result: calculated});
        setCalculationFailure(null);
      }).catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setCalculationFailure({requestKey, message: apiErrorMessage(error)});
        }
      });
    }, 180);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [request, requestKey]);

  const reset = useCallback(() => {
    setScenarioA({...EMPTY_SCENARIO, element_id: options?.attributes[0]?.id ?? ""});
    setScenarioB({...EMPTY_SCENARIO, element_id: options?.attributes[0]?.id ?? ""});
    setFormulaId(options?.formulas[0]?.id ?? "");
    setDefenseModelId(options?.defense_models[0]?.id ?? "");
    setDefenseReference("");
    setMinimumDamageFractionPercent("10");
    setCalculation(null);
    setCalculationFailure(null);
  }, [options]);

  const updateScenario = (
    setter: typeof setScenarioA,
    key: keyof DamageCalculatorScenarioInput,
    value: string,
  ) => setter((current) => ({
    ...current,
    [key]: value,
    ...(key === "skill_multiplier_percent" ? {confirmedSkillKey: ""} : {}),
  }));

  const selectSkillValue = (
    setter: typeof setScenarioA,
    key: string,
  ) => {
    const selected = options?.confirmed_skill_values.find((item) => skillValueKey(item) === key);
    setter((current) => ({
      ...current,
      confirmedSkillKey: key,
      skillLevel: "1",
      ...(selected ? {skill_multiplier_percent: String(selected.level_values[0] ?? selected.value)} : {}),
    }));
  };

  const changeSkillLevel = (setter: typeof setScenarioA, current: ScenarioForm, level: string) => {
    const selected = options?.confirmed_skill_values.find(
      (item) => skillValueKey(item) === current.confirmedSkillKey,
    );
    const levelValue = selected?.level_values[Number(level) - 1] ?? selected?.value;
    setter((value) => ({
      ...value,
      skillLevel: level,
      ...(levelValue === undefined ? {} : {skill_multiplier_percent: String(levelValue)}),
    }));
  };

  const delta = result?.expected_damage_change_percent;

  return (
    <main className={styles.calculatorShell}>
      <header className={styles.pageHeader}>
        <div>
          <p className={styles.kicker}>战斗百科 · DAMAGE LAB</p>
          <h1>战斗伤害计算器</h1>
          <p>并排调整两组参数，实时查看伤害阶段与期望变化。</p>
        </div>
        <button className={styles.resetButton} type="button" onClick={reset}>重置参数</button>
      </header>

      <aside className={styles.formulaNotice} aria-label="公式状态">
        <span className={styles.noticeMark} aria-hidden="true">✦</span>
        <div>
          <strong>实验模拟 · 不是正式战斗规则</strong>
          <p>当前项目尚无生产伤害结算公式。本页调用 V0.4 候选公式，防御模型与最低伤害比例均需按实验假设设置。</p>
          <small>公式来源：{options?.formula_source ?? "experiments/combat_balance_sim/v0_4/formulas.py"}</small>
        </div>
      </aside>

      {loading && <p className={styles.stateMessage}>正在读取属性与已确认角色数值……</p>}
      {loadError && <div className={styles.errorMessage} role="alert">
        <p>{loadError}</p>
        <button className={styles.resetButton} type="button" onClick={() => {
          setLoadError(null);
          setLoading(true);
          setOptionsAttempt((attempt) => attempt + 1);
        }}>重新读取计算参数</button>
      </div>}

      <div className={styles.calculatorLayout}>
        <section className={styles.inputPanel} aria-labelledby="calculator-input-title">
          <div className={styles.sectionHeading}>
            <div><span>参数配置</span><h2 id="calculator-input-title">计算条件</h2></div>
          </div>
          <div className={styles.sharedFields}>
            <label className={styles.field}>
              <span>伤害池公式 · 候选</span>
              <select aria-label="伤害池公式" value={formulaId} onChange={(event) => setFormulaId(event.target.value)}>
                {options?.formulas.map((formula) => <option value={formula.id} key={formula.id}>{formula.name}</option>)}
              </select>
            </label>
            <label className={styles.field}>
              <span>防御模型 · 候选</span>
              <select aria-label="防御模型" value={defenseModelId} onChange={(event) => setDefenseModelId(event.target.value)}>
                {options?.defense_models.map((model) => <option value={model.id} key={model.id}>{model.name}</option>)}
              </select>
            </label>
            <label className={styles.field}>
              <span>防御参考值</span>
              <input aria-label="防御参考值" type="number" inputMode="decimal" min="0.01" step="any" value={defenseReference} onChange={(event) => setDefenseReference(event.target.value)} placeholder="请按实验假设填写" />
              {defenseReference && Number(defenseReference) <= 0 && <small role="alert">防御参考值必须大于 0</small>}
            </label>
            <label className={styles.field}>
              <span>最低伤害比例 (%)</span>
              <input aria-label="最低伤害比例" type="number" inputMode="decimal" min="0.01" max="100" step="0.1" value={minimumDamageFractionPercent} onChange={(event) => setMinimumDamageFractionPercent(event.target.value)} />
              {minimumDamageFractionPercent && (Number(minimumDamageFractionPercent) <= 0 || Number(minimumDamageFractionPercent) > 100) && <small role="alert">比例必须大于 0 且不超过 100</small>}
            </label>
          </div>
          <p className={styles.sharedNote}>最低伤害比例的初始值取自 V0.4 公式默认值；可在此修改。所有数值仅用于当前页面计算，不会保存。</p>

          <div className={styles.scenarioGrid}>
            <ScenarioEditor
              title="方案 A"
              values={scenarioA}
              options={options}
              onChange={(key, value) => updateScenario(setScenarioA, key, value)}
              onSkillSelect={(key) => selectSkillValue(setScenarioA, key)}
              onSkillLevelChange={(level) => changeSkillLevel(setScenarioA, scenarioA, level)}
            />
            <ScenarioEditor
              title="方案 B"
              values={scenarioB}
              options={options}
              onChange={(key, value) => updateScenario(setScenarioB, key, value)}
              onSkillSelect={(key) => selectSkillValue(setScenarioB, key)}
              onSkillLevelChange={(level) => changeSkillLevel(setScenarioB, scenarioB, level)}
            />
          </div>
        </section>

        <section className={styles.resultPanel} aria-labelledby="calculator-result-title">
          <div className={styles.sectionHeading}>
            <div><span>实时结果</span><h2 id="calculator-result-title">伤害对照</h2></div>
            {result && <span className={styles.calculating}>实验结果已更新</span>}
          </div>
          {!options?.confirmed_skill_values.length && (
            <p className={styles.noValuesNote}>没有可复用的已确认伤害倍率；角色与技能参数请手动填写。</p>
          )}
          <div className={styles.resultsGrid}>
            <ScenarioResult title="方案 A" result={result?.scenario_a ?? null} />
            <ScenarioResult title="方案 B" result={result?.scenario_b ?? null} />
          </div>
          <article className={styles.comparisonCard}>
            <div><span>期望伤害变化 · B 对比 A</span><strong>{result ? formatNumber(result.expected_damage_difference) : "—"}</strong></div>
            <div className={delta === null ? styles.neutralDelta : delta !== undefined && delta >= 0 ? styles.positiveDelta : styles.negativeDelta}>
              {delta === null ? "基准伤害为 0" : delta === undefined ? "等待完整参数" : (delta > 0 ? "+" : "") + delta.toFixed(2) + "%"}
            </div>
          </article>
          {calculationError && <p className={styles.errorMessage} role="alert">{calculationError}</p>}
          <div className={styles.formulaFootnote}>
            <strong>计算顺序</strong>
            <p>攻击力 × 技能倍率 → 增伤池 → 防御 → 抗性 → 暴击。具体乘区按所选 V0.4 候选公式执行。</p>
            <p>属性标记用于记录方案所选属性；当前通用公式不会按属性自动推导抗性或额外规则。</p>
            <p>反应/持续伤害等事件的暴击资格与乘区由现有实验事件策略决定。</p>
          </div>
        </section>
      </div>
    </main>
  );
}
