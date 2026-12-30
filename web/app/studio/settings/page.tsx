"use client";

import {useEffect, useRef, useState} from "react";
import {useUnsavedNavigation} from "../../../lib/use-unsaved-navigation";

import {apiClient, ApiClientError} from "../../../lib/api/client";
import type {
  CharacterGenerationMode,
  FailoverMode,
  FailoverTriggerKey,
  GenerationTimeoutMode,
  GenerationTimeoutStageKey,
  LLMProviderConnectionTestResponse,
  LLMProviderName,
  LLMProviderSettingsResponse,
} from "../../../lib/api/types";
import {
  CHARACTER_TIMEOUT_STAGES,
  DEFAULT_CUSTOM_TOTAL_TIMEOUT_SECONDS,
  DEFAULT_STAGE_TIMEOUT_SECONDS,
  validateGenerationTimeout,
} from "../../../features/character-studio/character-generation-timeouts";

const TRIGGER_OPTIONS: Array<{key: FailoverTriggerKey; label: string; hint?: string}> = [
  {key: "reasoning_budget_exhausted", label: "输出推理预算耗尽", hint: "模型将输出预算全部用于内部推理且未生成正文"},
  {key: "full_attempt_timeout", label: "长时间读取超时", hint: "达到单次等待上限后超时"},
  {key: "rate_limited", label: "HTTP 429 限流", hint: "遵守合法 Retry-After"},
  {key: "server_error", label: "HTTP 5xx 服务异常", hint: "HTTP 500 / 502 / 503 / 504"},
  {key: "connection_failure", label: "网络连接失败", hint: "连接或网络故障"},
  {key: "quota_or_balance", label: "服务额度或余额耗尽（单独授权，默认关闭）", hint: "不会自动绕过额度/余额限制，除非明确授权"},
  {key: "output_truncation", label: "普通正文截断（需备用模型具备不同预算或能力）", hint: "默认关闭；禁止相同预算机械重试"},
  {key: "context_length", label: "上下文长度超限（需确认备用模型容量）", hint: "默认关闭；无法确认容量时不切换"},
];

const DEFAULT_TRIGGERS: Record<FailoverTriggerKey, boolean> = {
  reasoning_budget_exhausted: true,
  full_attempt_timeout: true,
  rate_limited: true,
  server_error: true,
  connection_failure: true,
  quota_or_balance: false,
  output_truncation: false,
  context_length: false,
};

function safeErrorMessage(error: unknown): string {
  if (error instanceof ApiClientError) return error.message;
  return "无法读取模型设置，请确认本机 Studio 服务正在运行。";
}

function selectableProvider(
  value: string | null,
  providers: LLMProviderSettingsResponse["providers"],
): LLMProviderName | "" {
  return providers.some((option) => option.id === value)
    ? value as LLMProviderName
    : "";
}

function effectiveModeLabel(mode: string): string {
  switch (mode) {
    case "disabled": return "关闭额外思考";
    case "enabled": return "开启额外思考";
    case "provider_default": return "服务商默认";
    case "not_applicable": return "普通生成（不支持推理参数）";
    case "unsupported": return "不支持推理参数";
    default: return mode || "未报告";
  }
}

function ReasoningModes({prefix, modes}: {
  prefix: string;
  modes: LLMProviderSettingsResponse["reasoning_modes"];
}) {
  if (!modes || modes.length === 0) return null;
  return (
    <div className="stack" data-testid={`${prefix}-effective-reasoning-modes`}>
      <span className="section-label">当前生成模式的实际参数</span>
      {modes.map((item) => (
        <div className="audit-row" key={item.stage} data-testid={`${prefix}-reasoning-mode-${item.stage}`}>
          <span>{item.label}</span>
          <strong>
            {effectiveModeLabel(item.effective_thinking_mode)}
            {item.effective_reasoning_effort ? ` / ${item.effective_reasoning_effort}` : ""}
            {" · "}{item.effective_max_output_tokens === null
              ? "服务商默认上限"
              : "预算 " + item.effective_max_output_tokens + " tokens"}
            {" · "}{item.note}
          </strong>
        </div>
      ))}
    </div>
  );
}

export default function LLMProviderSettingsPage() {
  const [settings, setSettings] = useState<LLMProviderSettingsResponse | null>(null);
  const [provider, setProvider] = useState<LLMProviderName | "">("");
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [clearApiKey, setClearApiKey] = useState(false);
  const [generationMode, setGenerationMode] = useState<CharacterGenerationMode>("balanced");
  const [fallbackEnabled, setFallbackEnabled] = useState(false);
  const [fallbackProvider, setFallbackProvider] = useState<LLMProviderName | "">("");
  const [fallbackModel, setFallbackModel] = useState("");
  const [fallbackBaseUrl, setFallbackBaseUrl] = useState("");
  const [fallbackApiKey, setFallbackApiKey] = useState("");
  const [fallbackClearApiKey, setFallbackClearApiKey] = useState(false);
  const [fallbackGenerationMode, setFallbackGenerationMode] = useState<CharacterGenerationMode>("balanced");
  const [failoverMode, setFailoverMode] = useState<FailoverMode>("off");
  const [failoverTriggers, setFailoverTriggers] = useState<Record<FailoverTriggerKey, boolean>>(DEFAULT_TRIGGERS);
  const [timeoutMode, setTimeoutMode] = useState<GenerationTimeoutMode>("default");
  const [stageTimeouts, setStageTimeouts] = useState<Record<GenerationTimeoutStageKey, string>>({
    concept_search: String(DEFAULT_STAGE_TIMEOUT_SECONDS.concept_search),
    concept_selector: String(DEFAULT_STAGE_TIMEOUT_SECONDS.concept_selector),
    planner: String(DEFAULT_STAGE_TIMEOUT_SECONDS.planner),
    generator: String(DEFAULT_STAGE_TIMEOUT_SECONDS.generator),
  });
  const [totalTimeout, setTotalTimeout] = useState(String(DEFAULT_CUSTOM_TOTAL_TIMEOUT_SECONDS));
  const [loading, setLoading] = useState(true);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [edited, setEdited] = useState(false);
  const [saved, setSaved] = useState(false);
  const fields = useRef<HTMLFieldSetElement>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testingFallback, setTestingFallback] = useState(false);
  const [resettingCooldown, setResettingCooldown] = useState(false);
  const [pageError, setPageError] = useState<string | null>(null);
  const [connectionResult, setConnectionResult] = useState<LLMProviderConnectionTestResponse | null>(null);
  const [fallbackConnectionResult, setFallbackConnectionResult] = useState<LLMProviderConnectionTestResponse | null>(null);
  const busy = saving || testing || testingFallback || resettingCooldown;
  const selectedProvider = settings?.providers.find((item) => item.id === provider);
  const selectedFallbackProvider = settings?.providers.find((item) => item.id === fallbackProvider);
  useUnsavedNavigation(edited, "模型设置尚未保存。放弃本次修改并离开吗？");

  function markEdited() {
    setEdited(true);
    setSaved(false);
    setPageError(null);
    setConnectionResult(null);
    setFallbackConnectionResult(null);
  }

  function showInvalidField(message: string, selector: string) {
    setPageError(message);
    const field = fields.current?.querySelector<HTMLElement>(selector);
    if (!field) return;
    const group = field.closest("details");
    if (group) group.open = true;
    field.focus({preventScroll: true});
    field.scrollIntoView({block: "center"});
  }

  function validRoute(fallback: boolean): boolean {
    const prefix = fallback ? "备用" : "";
    if (!(fallback ? fallbackProvider : provider)) {
      showInvalidField(`请选择${prefix}服务商。`, fallback ? '[aria-label="备用服务商"]' : '[aria-label="API 服务商"]');
      return false;
    }
    if (!(fallback ? fallbackModel : model).trim()) {
      showInvalidField(`请填写${prefix}模型 ID。`, `[aria-label="${prefix}模型 ID"]`);
      return false;
    }
    const option = fallback ? selectedFallbackProvider : selectedProvider;
    if (option?.requires_base_url && !(fallback ? fallbackBaseUrl : baseUrl).trim()) {
      showInvalidField(`请填写${prefix}服务商的 Base URL。`, fallback ? '[aria-label="备用 Base URL"]' : '[aria-label="Base URL"]');
      return false;
    }
    return true;
  }

  function applySettings(value: LLMProviderSettingsResponse): void {
    setSettings(value);
    setProvider(selectableProvider(value.provider, value.providers));
    setModel(value.model ?? "");
    setBaseUrl(value.base_url ?? "");
    setGenerationMode(value.generation_mode ?? "balanced");
    setFallbackEnabled(value.fallback_enabled === true);
    setFallbackProvider(selectableProvider(value.fallback_provider ?? null, value.providers));
    setFallbackModel(value.fallback_model ?? "");
    setFallbackBaseUrl(value.fallback_base_url ?? "");
    setFallbackGenerationMode(value.fallback_generation_mode ?? "balanced");
    setFailoverMode(value.failover_mode ?? "off");
    setFailoverTriggers({...DEFAULT_TRIGGERS, ...(value.failover_triggers ?? {})});
    setTimeoutMode(value.generation_timeout_mode ?? "default");
    setStageTimeouts({
      concept_search: String(
        value.generation_timeout_stage_seconds?.concept_search
        ?? DEFAULT_STAGE_TIMEOUT_SECONDS.concept_search,
      ),
      concept_selector: String(
        value.generation_timeout_stage_seconds?.concept_selector
        ?? DEFAULT_STAGE_TIMEOUT_SECONDS.concept_selector,
      ),
      planner: String(
        value.generation_timeout_stage_seconds?.planner
        ?? DEFAULT_STAGE_TIMEOUT_SECONDS.planner,
      ),
      generator: String(
        value.generation_timeout_stage_seconds?.generator
        ?? DEFAULT_STAGE_TIMEOUT_SECONDS.generator,
      ),
    });
    setTotalTimeout(String(
      value.generation_timeout_total_seconds
      ?? DEFAULT_CUSTOM_TOTAL_TIMEOUT_SECONDS,
    ));
    setApiKey("");
    setClearApiKey(false);
    setFallbackApiKey("");
    setFallbackClearApiKey(false);
  }

  useEffect(() => {
    let active = true;
    void apiClient.getLLMProviderSettings()
      .then((value) => {
        if (active) applySettings(value);
      })
      .catch((error: unknown) => {
        if (active) setPageError(safeErrorMessage(error));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [loadAttempt]);

  async function testConnection(): Promise<void> {
    if (!validRoute(false) || !provider) return;
    setTesting(true);
    setPageError(null);
    setConnectionResult(null);
    try {
      const result = await apiClient.testLLMProviderConnection({
        provider,
        model: model.trim(),
        base_url: baseUrl.trim() || null,
        target: "primary",
        ...(apiKey.trim() ? {api_key: apiKey} : {}),
      });
      setConnectionResult(result);
    } catch (error) {
      setPageError(safeErrorMessage(error));
    } finally {
      setTesting(false);
    }
  }

  async function testFallbackConnection(): Promise<void> {
    if (!validRoute(true) || !fallbackProvider) return;
    setTestingFallback(true);
    setPageError(null);
    setFallbackConnectionResult(null);
    try {
      const result = await apiClient.testLLMProviderConnection({
        provider: fallbackProvider,
        model: fallbackModel.trim(),
        base_url: fallbackBaseUrl.trim() || null,
        target: "fallback",
        ...(fallbackApiKey.trim() ? {api_key: fallbackApiKey} : {}),
      });
      setFallbackConnectionResult(result);
    } catch (error) {
      setPageError(safeErrorMessage(error));
    } finally {
      setTestingFallback(false);
    }
  }

  async function saveSettings(): Promise<void> {
    if (!validRoute(false) || !provider || (fallbackEnabled && !validRoute(true))) return;
    const timeoutValidation = validateGenerationTimeout({
      mode: timeoutMode,
      stageSeconds: stageTimeouts,
      totalSeconds: totalTimeout,
    });
    if (timeoutValidation.error || !timeoutValidation.parsed) {
      showInvalidField(timeoutValidation.error ?? "角色生成等待时间配置无效。", 'input[type="number"]:invalid');
      return;
    }
    setSaving(true);
    setPageError(null);
    try {
      const value = await apiClient.saveLLMProviderSettings({
        provider,
        model: model.trim(),
        base_url: baseUrl.trim() || null,
        ...(apiKey.trim() ? {api_key: apiKey} : {}),
        clear_api_key: clearApiKey,
        generation_mode: generationMode,
        fallback_enabled: fallbackEnabled,
        ...(fallbackProvider ? {fallback_provider: fallbackProvider} : {}),
        ...(fallbackModel.trim() ? {fallback_model: fallbackModel.trim()} : {}),
        fallback_base_url: fallbackBaseUrl.trim() || null,
        ...(fallbackApiKey.trim() ? {fallback_api_key: fallbackApiKey} : {}),
        fallback_clear_api_key: fallbackClearApiKey,
        fallback_generation_mode: fallbackGenerationMode,
        failover_mode: fallbackEnabled ? failoverMode : "off",
        failover_triggers: failoverTriggers,
        generation_timeout_mode: timeoutValidation.parsed.mode,
        generation_timeout_stage_seconds: timeoutValidation.parsed.stageSeconds,
        generation_timeout_total_seconds: timeoutValidation.parsed.totalSeconds,
      });
      applySettings(value);
      setEdited(false);
      setSaved(true);
      setConnectionResult(null);
      setFallbackConnectionResult(null);
    } catch (error) {
      setPageError(safeErrorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  async function resetCooldown(): Promise<void> {
    setResettingCooldown(true);
    setPageError(null);
    try {
      const value = await apiClient.resetLLMProviderCooldown("all");
      // A cooldown refresh must not reset unsaved routing or credential inputs.
      setSettings(value);
    } catch (error) {
      setPageError(safeErrorMessage(error));
    } finally {
      setResettingCooldown(false);
    }
  }

  const costNotice = settings?.failover_cost_notice
    || "启用自动切换后，主模型失败产生的费用可能仍然存在，备用模型会产生额外调用费用。";

  return (
    <main className="settings-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">游戏 AI 工作台</span>
          <span className="brand-context">/ 模型与 API</span>
        </div>
      </header>

      <section className="settings-content" aria-labelledby="llm-settings-title">
        <div className="settings-heading">
          <div>
            <p className="workspace-kicker">本机模型路由</p>
            <h1 id="llm-settings-title">模型 / API 设置</h1>
            <p className="column-subtitle">
              设置会由本机 FastAPI 后端保存并用于后续 Live 角色生成。离线示例仍可独立使用。
            </p>
          </div>
          {settings && <span className={`dirty-indicator ${settings.configuration_status === "ready" ? "settings-ready" : ""}`}>
            {settings.configuration_status === "ready" ? "已配置 · 尚未验证" : settings.configuration_status === "invalid" ? "配置需要检查" : "尚未配置"}
          </span>}
        </div>

        {loading && <p role="status" className="settings-notice">正在读取本机配置…</p>}
        {!settings && pageError && <div className="settings-error" role="alert">
          {pageError}
          <button type="button" className="button-secondary" onClick={() => {
            setLoading(true);
            setPageError(null);
            setLoadAttempt((attempt) => attempt + 1);
          }}>重新读取设置</button>
        </div>}

        {settings && (
          <>
            <section className="settings-status-card" aria-label="当前配置状态">
              <div><span>当前来源</span><strong>{settings.configuration_source === "user_settings" ? "本机已保存" : settings.configuration_source === "environment" ? "环境托管" : "未配置"}</strong></div>
              <div><span>当前路由</span><strong>{settings.provider ?? "—"}{settings.model ? ` / ${settings.model}` : ""}</strong></div>
              <div><span>凭据状态</span><strong>{settings.api_key_configured ? `${settings.api_key_masked} · ${settings.credential_source === "user_settings" ? "本机密钥库" : "环境变量"}` : "未配置"}</strong></div>
              {settings.error_code && <div><span>状态码</span><strong>{settings.error_code}</strong></div>}
              <div style={{gridColumn: "1 / -1"}} data-testid="unified-character-model-note">
                <span>主模型统一用于角色构思、方向筛选、角色规划与正文生成。</span>
                <strong>当前实际生效：{settings.provider ?? "未配置"}{settings.model ? ` / ${settings.model}` : ""}</strong>
              </div>
              {settings.fallback_enabled && (
                <div style={{gridColumn: "1 / -1"}} data-testid="fallback-route-summary">
                  <span>备用模型：{settings.fallback_provider ?? "未配置"} / {settings.fallback_model ?? "未配置"} · 故障切换模式 {settings.failover_mode === "auto" ? "AUTO（自动切换）" : settings.failover_mode === "confirm" ? "CONFIRM（失败后确认）" : "OFF（关闭）"}</span>
                  <strong>{settings.fallback_api_key_configured ? `凭据已配置（${settings.fallback_api_key_masked}）` : "备用凭据未配置"}</strong>
                </div>
              )}
              {settings.configuration_source === "environment" && <p>保存本机设置后，本机设置将优先于环境托管路由。</p>}
              {settings.error_code === "LLM_PROVIDER_UNSUPPORTED" && <p role="status">已保存的服务商已退役，系统不会使用该路由发起请求。请选择当前可用的服务商并保存新设置。</p>}
            </section>

            <fieldset ref={fields} className="settings-fields" disabled={busy} onChange={markEdited} aria-label="编辑模型设置">
            {(settings.primary_cooldown || settings.fallback_cooldown) && (
              <section className="settings-card" aria-label="故障冷却状态" data-testid="provider-cooldown-status">
                <span className="section-label">短期故障冷却</span>
                {settings.primary_cooldown && <p>主模型冷却中：{settings.primary_cooldown.label}</p>}
                {settings.fallback_cooldown && <p>备用模型冷却中：{settings.fallback_cooldown.label}</p>}
                <p>冷却只影响进程内的下一轮自动路由，不修改你保存的主模型设置，也不会创建额外付费健康检查。</p>
                <div className="settings-actions">
                  <button className="button-secondary" disabled={resettingCooldown} onClick={() => void resetCooldown()}>
                    {resettingCooldown ? "正在重新评估…" : "重新评估冷却状态（可重新尝试主模型）"}
                  </button>
                </div>
              </section>
            )}

            <section className="settings-card" aria-label="主模型配置">
              <span className="section-label">主模型</span>
              <label className="skill-field">
                <span className="section-label">API 服务商</span>
                <select aria-label="API 服务商" value={provider} onChange={(event) => {
                  setProvider(event.target.value as LLMProviderName | "");
                  setConnectionResult(null);
                }}>
                  <option value="">请选择服务商</option>
                  {settings.providers.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
                </select>
              </label>

              <label className="skill-field">
                <span className="section-label">模型 ID</span>
                <input className="draft-input" aria-label="模型 ID" value={model} onChange={(event) => {
                  setModel(event.target.value);
                  setConnectionResult(null);
                }} maxLength={200} placeholder="填写服务商提供的模型 ID" />
                {selectedProvider?.known_transport_models.length ? <small>当前适配器已验证传输方式的模型：{selectedProvider.known_transport_models.join("、")}。模型是否可用仍需实际连接测试。</small> : <small>模型 ID 不会根据示例推定为有效；请使用服务商给出的 ID 并测试连接。</small>}
              </label>

              <label className="skill-field">
                <span className="section-label">Base URL（{selectedProvider?.requires_base_url ? "必填" : "可选"}）</span>
                <input className="draft-input" aria-label="Base URL" value={baseUrl} onChange={(event) => {
                  setBaseUrl(event.target.value);
                  setConnectionResult(null);
                }} maxLength={2048} placeholder={selectedProvider?.requires_base_url ? "OpenAI Compatible 端点，例如 https://host/v1" : "留空使用服务商默认地址"} />
                <small>{selectedProvider?.requires_base_url ? "当前服务商需要填写 Base URL。地址不得包含用户名、密码、查询参数或片段。" : "自定义地址必须使用 HTTPS；只有本机回环地址可以使用 HTTP。"}</small>
              </label>

              {provider === "opencode_go" && (
                <p className="settings-notice" data-testid="opencode-go-reasoning-notice" role="note">
                  OpenCode Go 当前未确认推理参数控制；快速、均衡和深度模式都会保持服务商默认行为，不会显示虚假的“已关闭思考”。如需要受控推理，可将支持推理控制的模型设为备用模型。
                </p>
              )}

              <label className="skill-field">
                <span className="section-label">角色生成模式</span>
                <select
                  aria-label="角色生成模式"
                  data-testid="character-generation-mode"
                  value={generationMode}
                  onChange={(event) => {
                    setGenerationMode(event.target.value as CharacterGenerationMode);
                    setConnectionResult(null);
                  }}
                >
                  <option value="fast">快速模式 — 关闭额外思考，优先缩短耗时</option>
                  <option value="balanced">均衡模式（默认）— 控制推理预算与输出长度</option>
                  <option value="deep">深度模式 — 构思与规划允许更深推理</option>
                </select>
                <small>
                  模型选择与推理强度相互独立；若服务商或模型不支持相应参数，系统会保持其默认行为并在下方显示实际采用的模式。
                </small>
              </label>

              <ReasoningModes prefix="primary" modes={settings.reasoning_modes} />

              <label className="skill-field">
                <span className="section-label">API Key</span>
                <input className="draft-input" aria-label="API Key" type="password" autoComplete="new-password" value={apiKey} onChange={(event) => {
                  setApiKey(event.target.value);
                  if (event.target.value) setClearApiKey(false);
                }} placeholder={settings.api_key_configured ? "留空保留当前 Key；输入新 Key 后替换" : "输入 API Key"} />
                <small>Key 只发送到本机后端；读取配置时后端不返回原文。主备 Key 分别加密保存并与各自服务商/Origin 绑定，不会跨供应商复用。</small>
              </label>

              {settings.configuration_source === "user_settings" && settings.api_key_configured && (
                <label className="settings-checkbox">
                  <input type="checkbox" checked={clearApiKey} onChange={(event) => setClearApiKey(event.target.checked)} />
                  删除本机保存的 Key（环境托管凭据仍按当前路由规则可用）
                </label>
              )}

              <div className="settings-actions">
                <button className="button-secondary" disabled={loading || saving || testing} onClick={() => void testConnection()}>
                  {testing ? "正在测试…" : "测试主模型连接"}
                </button>
              </div>
              <p className="settings-footnote">连接测试不会保存配置、创建角色或写入 Canon；保存后只影响后续选择「AI 生成」的请求。</p>
              {connectionResult && (
                <section className={`settings-test-result ${connectionResult.outcome === "SUCCEEDED" ? "success" : "failure"}`} aria-live="polite" aria-label="主模型连接测试结果">
                  <strong>主模型连接{connectionResult.outcome === "SUCCEEDED" ? "成功" : "失败"} · {connectionResult.code}</strong>
                  <p>{connectionResult.message}</p>
                  <p>{connectionResult.provider} / {connectionResult.model} · {Math.round(connectionResult.elapsed_ms)} ms</p>
                  {connectionResult.request_id && <p>请求 ID：{connectionResult.request_id}</p>}
                  {connectionResult.total_tokens !== null && <p>Token 用量：{connectionResult.input_tokens ?? "?"} in / {connectionResult.output_tokens ?? "?"} out / {connectionResult.total_tokens} total</p>}
                </section>
              )}
            </section>

            <section className="settings-card" aria-label="备用模型配置" data-testid="fallback-provider-settings">
              <span className="section-label">备用模型</span>
              <label className="settings-checkbox">
                <input
                  type="checkbox"
                  data-testid="fallback-enabled"
                  checked={fallbackEnabled}
                  onChange={(event) => {
                    const enabled = event.target.checked;
                    setFallbackEnabled(enabled);
                    if (!enabled) setFailoverMode("off");
                    setFallbackConnectionResult(null);
                  }}
                />
                启用备用模型
              </label>
              <small>默认关闭；不会自动替你配置或启用付费备用模型。主备不能解析到完全相同的实际路由。</small>

              <label className="skill-field">
                <span className="section-label">备用服务商</span>
                <select aria-label="备用服务商" data-testid="fallback-provider" value={fallbackProvider} onChange={(event) => {
                  setFallbackProvider(event.target.value as LLMProviderName | "");
                  setFallbackConnectionResult(null);
                }}>
                  <option value="">请选择备用服务商</option>
                  {settings.providers.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
                </select>
              </label>

              <label className="skill-field">
                <span className="section-label">备用模型 ID</span>
                <input className="draft-input" aria-label="备用模型 ID" data-testid="fallback-model" value={fallbackModel} onChange={(event) => {
                  setFallbackModel(event.target.value);
                  setFallbackConnectionResult(null);
                }} maxLength={200} placeholder="填写备用服务商提供的模型 ID" />
              </label>

              <label className="skill-field">
                <span className="section-label">备用 Base URL（{selectedFallbackProvider?.requires_base_url ? "必填" : "可选"}）</span>
                <input className="draft-input" aria-label="备用 Base URL" value={fallbackBaseUrl} onChange={(event) => {
                  setFallbackBaseUrl(event.target.value);
                  setFallbackConnectionResult(null);
                }} maxLength={2048} placeholder={selectedFallbackProvider?.requires_base_url ? "OpenAI Compatible 端点，例如 https://host/v1" : "留空使用备用服务商默认地址"} />
              </label>

              {fallbackProvider === "opencode_go" && (
                <p className="settings-notice" role="note">备用模型选择了 OpenCode Go：该服务商当前未确认推理参数控制，备用调用会保持服务商默认行为。</p>
              )}

              <label className="skill-field">
                <span className="section-label">备用模型推理模式</span>
                <select
                  aria-label="备用模型推理模式"
                  data-testid="fallback-generation-mode"
                  value={fallbackGenerationMode}
                  onChange={(event) => {
                    setFallbackGenerationMode(event.target.value as CharacterGenerationMode);
                    setFallbackConnectionResult(null);
                  }}
                >
                  <option value="fast">快速模式 — 关闭额外思考，优先缩短耗时</option>
                  <option value="balanced">均衡模式（默认）— 控制推理预算与输出长度</option>
                  <option value="deep">深度模式 — 构思与规划允许更深推理</option>
                </select>
                <small>切换后会按备用模型自身能力重新计算思考模式、推理强度、输出预算与请求参数，不会原样复制主模型专属参数。</small>
              </label>

              <ReasoningModes prefix="fallback" modes={settings.fallback_reasoning_modes} />

              <label className="skill-field">
                <span className="section-label">备用 API Key</span>
                <input className="draft-input" aria-label="备用 API Key" data-testid="fallback-api-key" type="password" autoComplete="new-password" value={fallbackApiKey} onChange={(event) => {
                  setFallbackApiKey(event.target.value);
                  if (event.target.value) setFallbackClearApiKey(false);
                }} placeholder={settings.fallback_api_key_configured ? "留空保留已保存的备用 Key；输入新 Key 后替换" : "输入备用 API Key"} />
                <small>备用 Key 独立加密保存并绑定备用服务商与 Origin；不会复用主模型 Key，也不会在浏览器存储中保存。</small>
              </label>

              {settings.fallback_api_key_configured && (
                <label className="settings-checkbox">
                  <input type="checkbox" checked={fallbackClearApiKey} onChange={(event) => setFallbackClearApiKey(event.target.checked)} />
                  删除本机保存的备用 API Key
                </label>
              )}

              <div className="settings-actions">
                <button className="button-secondary" disabled={loading || saving || testingFallback} onClick={() => void testFallbackConnection()}>
                  {testingFallback ? "正在测试备用连接…" : "测试备用模型连接"}
                </button>
              </div>
              {settings.fallback_error_code && <p role="status">备用模型配置状态码：{settings.fallback_error_code}</p>}
              {fallbackConnectionResult && (
                <section className={`settings-test-result ${fallbackConnectionResult.outcome === "SUCCEEDED" ? "success" : "failure"}`} aria-live="polite" aria-label="备用模型连接测试结果">
                  <strong>备用模型连接{fallbackConnectionResult.outcome === "SUCCEEDED" ? "成功" : "失败"} · {fallbackConnectionResult.code}</strong>
                  <p>{fallbackConnectionResult.message}</p>
                  <p>{fallbackConnectionResult.provider} / {fallbackConnectionResult.model} · {Math.round(fallbackConnectionResult.elapsed_ms)} ms</p>
                  {fallbackConnectionResult.request_id && <p>请求 ID：{fallbackConnectionResult.request_id}</p>}
                  {fallbackConnectionResult.total_tokens !== null && <p>Token 用量：{fallbackConnectionResult.input_tokens ?? "?"} in / {fallbackConnectionResult.output_tokens ?? "?"} out / {fallbackConnectionResult.total_tokens} total</p>}
                </section>
              )}
            </section>

            <section className="settings-card" aria-label="故障切换设置" data-testid="failover-settings">
              <span className="section-label">故障切换设置</span>
              <label className="skill-field">
                <span className="section-label">故障切换模式</span>
                <select
                  aria-label="故障切换模式"
                  data-testid="failover-mode"
                  value={failoverMode}
                  disabled={!fallbackEnabled}
                  onChange={(event) => setFailoverMode(event.target.value as FailoverMode)}
                >
                  <option value="off">OFF — 不启用备用模型切换</option>
                  <option value="auto">AUTO — 符合已授权条件时自动切换</option>
                  <option value="confirm">CONFIRM — 失败后由你确认再切换</option>
                </select>
                <small>同一任务最多切换一次；切换成功后剩余阶段持续使用备用模型，不会在阶段之间来回切换。</small>
              </label>

              <div className="stack" data-testid="failover-triggers">
                <span className="section-label">自动切换触发项</span>
                {TRIGGER_OPTIONS.map((option) => (
                  <label className="settings-checkbox" key={option.key}>
                    <input
                      type="checkbox"
                      data-testid={`failover-trigger-${option.key}`}
                      checked={failoverTriggers[option.key] === true}
                      onChange={(event) => setFailoverTriggers((current) => ({
                        ...current,
                        [option.key]: event.target.checked,
                      }))}
                    />
                    {option.label}
                    {option.hint && <small>{option.hint}</small>}
                  </label>
                ))}
              </div>

              <p className="settings-notice" data-testid="failover-cost-notice" role="note">{costNotice}</p>
              <p className="settings-footnote">
                取消、总截止时间耗尽、401/403、400 参数错误、Schema/Canon/Frozen Spec/业务规则错误、TasteGuard 告警、内容安全拒绝与超出费用/调用预算不会触发自动切换；不会通过备用模型绕过安全或权限限制。
              </p>
            </section>

            <details className="settings-card" data-testid="generation-timeout-settings">
              <summary>
                角色生成等待时间 · {timeoutMode === "custom" ? "自定义" : "使用默认策略"}
              </summary>
              <p className="settings-footnote">
                等待上限决定客户端最多等待多久；模型实际生成速度由服务商、实际调用和推理预算决定。
              </p>
              <label className="skill-field">
                <span className="section-label">等待时间策略</span>
                <select
                  aria-label="角色生成等待时间策略"
                  data-testid="generation-timeout-mode"
                  value={timeoutMode}
                  onChange={(event) => {
                    setTimeoutMode(event.target.value as GenerationTimeoutMode);
                  }}
                >
                  <option value="default">使用默认策略</option>
                  <option value="custom">自定义</option>
                </select>
              </label>
              {timeoutMode === "default" && (
                <div className="stack" data-testid="generation-timeout-default-note">
                  <p>{settings.generation_timeout_default_note
                    ?? "默认策略保留现有阶段等待窗口，以及 OpenCode Go DeepSeek V4.1 Flash / GLM 5.3 Flash 首次角色构思的延长窗口。"}</p>
                  <p className="settings-footnote">默认模式不会让各阶段共享或重置同一个等待窗口；整轮任务继续使用 Studio 现有任务时限。</p>
                </div>
              )}
              {timeoutMode === "custom" && (
                <>
                  <div style={{display: "grid", gap: "10px", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))"}}>
                    {CHARACTER_TIMEOUT_STAGES.map((stage) => (
                      <label className="skill-field" key={stage.key}>
                        <span className="section-label">{stage.label}（秒）</span>
                        <input
                          className="draft-input"
                          aria-label={`${stage.label}等待上限`}
                          data-testid={`generation-timeout-${stage.key}`}
                          type="number"
                          required
                          min={1}
                          max={300}
                          step={1}
                          value={stageTimeouts[stage.key]}
                          onChange={(event) => {
                            const value = event.target.value;
                            setStageTimeouts((current) => ({
                              ...current,
                              [stage.key]: value,
                            }));
                          }}
                        />
                      </label>
                    ))}
                    <label className="skill-field">
                      <span className="section-label">整轮任务上限（秒）</span>
                      <input
                        className="draft-input"
                        aria-label="整轮任务等待上限"
                        data-testid="generation-timeout-total"
                        type="number"
                        required
                        min={1}
                        max={600}
                        step={1}
                        value={totalTimeout}
                        onChange={(event) => setTotalTimeout(event.target.value)}
                      />
                    </label>
                  </div>
                  <p className="settings-footnote">
                    每个阶段允许 1–300 秒，整轮允许 1–600 秒；传输硬上限 300 秒，正文生成阶段还受现有 240 秒阶段预算约束。
                  </p>
                  <p className="settings-notice">
                    {settings.generation_timeout_overflow_note
                      ?? "四个阶段的上限可以相加超过整轮任务上限；后续阶段只能使用整轮剩余时间。"}
                  </p>
                  <div className="settings-actions">
                    <button
                      type="button"
                      className="button-secondary"
                      data-testid="generation-timeout-reset"
                      onClick={() => {
                        markEdited();
                        setTimeoutMode("default");
                        setStageTimeouts({
                          concept_search: String(DEFAULT_STAGE_TIMEOUT_SECONDS.concept_search),
                          concept_selector: String(DEFAULT_STAGE_TIMEOUT_SECONDS.concept_selector),
                          planner: String(DEFAULT_STAGE_TIMEOUT_SECONDS.planner),
                          generator: String(DEFAULT_STAGE_TIMEOUT_SECONDS.generator),
                        });
                        setTotalTimeout(String(DEFAULT_CUSTOM_TOTAL_TIMEOUT_SECONDS));
                      }}
                    >
                      恢复默认
                    </button>
                  </div>
                </>
              )}
              <p className="settings-footnote">
                保存后对下一次生成或展开未生成方向生效；运行中的任务沿用受理时的配置。已保存或已缓存的方向仍直接打开。
              </p>
            </details>

            </fieldset>
            <footer className="settings-save-bar">
              {pageError
                ? <div className="settings-error" role="alert">{pageError}</div>
                : <span role="status">{saved ? "设置已保存，下次生成生效" : edited ? "有未保存的修改" : "保存主模型、备用模型与等待时间"}</span>}
              <button type="button" className="button-primary" disabled={busy} onClick={() => void saveSettings()}>
                {saving ? "正在保存…" : "保存设置"}
              </button>
            </footer>
          </>
        )}
      </section>
    </main>
  );
}
