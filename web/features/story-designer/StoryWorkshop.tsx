"use client";

import Link from "next/link";
import {useEffect, useState} from "react";

import {
  assembleDraftFromWorkshop,
  storyGenerationApi,
  storyGenerationError,
  type StoryBlueprint,
  type StoryBriefContract,
  type StoryConceptCandidate,
  type StoryGenerationMeta,
  type StoryGenerationMode,
  type StoryQuestType,
  type StorySceneResponse,
} from "./story-generation-api";
import type {StoryDraft} from "./story-model";
import styles from "./StoryWorkshop.module.css";

type Props = {
  visible: boolean;
  hasExistingDraft: boolean;
  onApplyDraft: (draft: StoryDraft, asNew: boolean) => void;
};

type CastRole = "none" | "featured" | "support" | "forbidden";

const QUEST_TYPE_LABELS: Record<StoryQuestType, string> = {
  commission_side: "地区委托支线",
  main_story: "主线任务",
  character_quest: "角色个人任务",
  event_quest: "版本活动任务",
  hub_daily: "事务所轻量日常",
};

const DEFAULT_BRIEF: StoryBriefContract = {
  brief_id: "studio_story_brief_001",
  title_hint: null,
  quest_type: "commission_side",
  premise_prompt: "",
  district_or_setting: "新河区",
  featured_character_ids: ["char_launch_003", "char_launch_002"],
  support_character_ids: ["char_launch_001"],
  forbidden_character_ids: ["char_launch_004", "char_launch_005"],
  faction_ids: [],
  include_player_protagonist: true,
  require_anomaly: true,
  require_bias_mechanics: true,
  no_canon_ship_pairing: true,
  max_in_world_timespan: "同一连续现场，不超过半天",
  target_scene_count: 4,
  target_playtime_minutes: 8,
  tone_keywords: ["都市奇幻", "高张力动作任务", "利落反差"],
  immutable_constraints: [],
  custom_notes: "",
};

function castRoleOf(brief: StoryBriefContract, id: string): CastRole {
  if (brief.featured_character_ids.includes(id)) return "featured";
  if (brief.support_character_ids.includes(id)) return "support";
  if (brief.forbidden_character_ids.includes(id)) return "forbidden";
  return "none";
}

function cycleCastRole(brief: StoryBriefContract, id: string): StoryBriefContract {
  const current = castRoleOf(brief, id);
  const next: CastRole =
    current === "none"
      ? "featured"
      : current === "featured"
        ? "support"
        : current === "support"
          ? "forbidden"
          : "none";

  const featured = brief.featured_character_ids.filter((item) => item !== id);
  const support = brief.support_character_ids.filter((item) => item !== id);
  const forbidden = brief.forbidden_character_ids.filter((item) => item !== id);

  if (next === "featured" && featured.length < 5) featured.push(id);
  else if (next === "support" && support.length < 4) support.push(id);
  else if (next === "forbidden" && forbidden.length < 20) forbidden.push(id);

  return {
    ...brief,
    featured_character_ids: featured,
    support_character_ids: support,
    forbidden_character_ids: forbidden,
  };
}

export function StoryWorkshop({visible, hasExistingDraft, onApplyDraft}: Props) {
  const [meta, setMeta] = useState<StoryGenerationMeta | null>(null);
  const [metaError, setMetaError] = useState("");
  const [mode, setMode] = useState<StoryGenerationMode>("live");
  const [step, setStep] = useState<1 | 2 | 3>(1);

  const [brief, setBrief] = useState<StoryBriefContract>(DEFAULT_BRIEF);
  const [toneInput, setToneInput] = useState(DEFAULT_BRIEF.tone_keywords.join("、"));
  const [constraintInput, setConstraintInput] = useState("");

  const [concepts, setConcepts] = useState<StoryConceptCandidate[]>([]);
  const [selectedConceptId, setSelectedConceptId] = useState<string | null>(null);
  const [referenceIds, setReferenceIds] = useState<string[]>([]);

  const [blueprintFeedback, setBlueprintFeedback] = useState("");
  const [blueprint, setBlueprint] = useState<StoryBlueprint | null>(null);

  const [sceneResults, setSceneResults] = useState<Record<string, StorySceneResponse>>({});
  const [sceneNotes, setSceneNotes] = useState<Record<string, string>>({});

  const [busyLabel, setBusyLabel] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void storyGenerationApi
      .meta()
      .then((loaded) => {
        if (!active) return;
        setMeta(loaded);
        setMode(loaded.provider_status.configured ? "live" : "offline");
        if (loaded.presets.length > 0) {
          const first = loaded.presets[0].brief;
          setBrief(first);
          setToneInput(first.tone_keywords.join("、"));
          setConstraintInput(first.immutable_constraints.join("\n"));
        } else if (loaded.characters.length > 0) {
          setBrief((prev) => ({
            ...prev,
            featured_character_ids: [loaded.characters[0].id],
            support_character_ids: [],
            forbidden_character_ids: [],
          }));
        }
      })
      .catch((caught: unknown) => {
        if (active) setMetaError(storyGenerationError(caught));
      });
    return () => {
      active = false;
    };
  }, []);

  function applyPreset(presetBrief: StoryBriefContract) {
    setBrief(presetBrief);
    setToneInput(presetBrief.tone_keywords.join("、"));
    setConstraintInput(presetBrief.immutable_constraints.join("\n"));
    setError("");
  }

  function buildEffectiveBrief(): StoryBriefContract {
    const tones = toneInput
      .split(/[、,，\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
      .slice(0, 8);
    const constraints = constraintInput
      .split(/\n+/)
      .map((item) => item.trim())
      .filter(Boolean)
      .slice(0, 12);
    return {
      ...brief,
      title_hint: brief.title_hint?.trim() || null,
      tone_keywords: tones.length > 0 ? tones : ["都市奇幻", "高互动"],
      immutable_constraints: constraints,
    };
  }

  async function runStage1Concepts() {
    const currentBrief = buildEffectiveBrief();
    if (!currentBrief.premise_prompt.trim()) {
      setError("请先填写本次任务的核心需求梗概，或点击右上角载入一个预设。");
      return;
    }
    if (currentBrief.featured_character_ids.length === 0) {
      setError("请至少点选 1 位登场主角（绿色/蓝色角色芯片）。");
      return;
    }
    setError("");
    setBusyLabel(mode === "live" ? "正在调用模型构思 3 个差异化任务方向…" : "正在生成离线示例方向…");
    try {
      const response = await storyGenerationApi.concepts(currentBrief, mode);
      setBrief(currentBrief);
      setConcepts(response.concept_search.concepts);
      setSelectedConceptId(response.concept_search.concepts[0]?.concept_id ?? null);
      setReferenceIds(response.reference_ids);
      setBlueprint(null);
      setSceneResults({});
      setStep(1);
    } catch (caught: unknown) {
      setError(storyGenerationError(caught));
    } finally {
      setBusyLabel("");
    }
  }

  const selectedConcept = concepts.find((item) => item.concept_id === selectedConceptId) ?? null;

  async function runStage2Blueprint(targetConcept?: StoryConceptCandidate) {
    const chosen = targetConcept ?? selectedConcept;
    if (!chosen) {
      setError("请先在第一步选中一个任务方向。");
      return;
    }
    const currentBrief = buildEffectiveBrief();
    setSelectedConceptId(chosen.concept_id);
    setError("");
    setBusyLabel(mode === "live" ? "正在冻结剧情蓝图、异象因果与人物知情矩阵…" : "正在生成离线蓝图…");
    try {
      const response = await storyGenerationApi.blueprint(
        currentBrief,
        chosen,
        mode,
        blueprintFeedback,
      );
      setBrief(currentBrief);
      setBlueprint(response.blueprint);
      setReferenceIds(response.reference_ids);
      setSceneResults({});
      setStep(2);
    } catch (caught: unknown) {
      setError(storyGenerationError(caught));
    } finally {
      setBusyLabel("");
    }
  }

  async function runStage3AllScenes() {
    if (!blueprint) return;
    const currentBrief = buildEffectiveBrief();
    setStep(3);
    setError("");
    const nextResults: Record<string, StorySceneResponse> = {};
    let priorHandoff: string | null = null;

    try {
      for (let i = 0; i < blueprint.scenes.length; i += 1) {
        const scene = blueprint.scenes[i];
        setBusyLabel(
          `正在编写第 ${i + 1} / ${blueprint.scenes.length} 场：${scene.title}（${mode === "live" ? "Live" : "离线"}）…`,
        );
        const response = await storyGenerationApi.scene(
          currentBrief,
          blueprint,
          scene.scene_id,
          mode,
          priorHandoff,
          sceneNotes[scene.scene_id],
        );
        nextResults[scene.scene_id] = response;
        priorHandoff = response.scene_script.continuity_handoff;
        setSceneResults({...nextResults});
      }
    } catch (caught: unknown) {
      setError(storyGenerationError(caught));
    } finally {
      setBusyLabel("");
    }
  }

  async function rewriteSingleScene(sceneId: string) {
    if (!blueprint) return;
    const index = blueprint.scenes.findIndex((item) => item.scene_id === sceneId);
    if (index < 0) return;
    const scene = blueprint.scenes[index];
    const priorScene = index > 0 ? blueprint.scenes[index - 1] : null;
    const priorHandoff = priorScene
      ? sceneResults[priorScene.scene_id]?.scene_script.continuity_handoff ?? null
      : null;

    setError("");
    setBusyLabel(`正在重写第 ${index + 1} 场：${scene.title}…`);
    try {
      const response = await storyGenerationApi.scene(
        buildEffectiveBrief(),
        blueprint,
        sceneId,
        mode,
        priorHandoff,
        sceneNotes[sceneId],
      );
      setSceneResults((prev) => ({...prev, [sceneId]: response}));
    } catch (caught: unknown) {
      setError(storyGenerationError(caught));
    } finally {
      setBusyLabel("");
    }
  }

  function handleApply(asNew: boolean) {
    if (!blueprint) return;
    const draft = assembleDraftFromWorkshop(blueprint, sceneResults, referenceIds);
    onApplyDraft(draft, asNew);
  }

  const generatedCount = blueprint
    ? blueprint.scenes.filter((scene) => Boolean(sceneResults[scene.scene_id])).length
    : 0;

  return (
    <section
      className={visible ? styles.workshop : styles.hidden}
      aria-label="AI 剧情工坊"
      hidden={!visible}
    >
      <div className={styles.topBar}>
        <div className={styles.providerMeta}>
          <strong>AI 剧情工坊 · 三阶段生成</strong>
          {meta?.provider_status.configured ? (
            <span className={styles.badgeOk}>
              Live 已就绪：{meta.provider_status.provider} / {meta.provider_status.model}
            </span>
          ) : (
            <span className={styles.badgeWarn}>
              未配置 Live 模型（可先用离线试跑，或前往{" "}
              <Link href="/studio/settings">Studio 设置</Link> 配置）
            </span>
          )}
        </div>
        <div className={styles.topControls}>
          <label style={{display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12}}>
            运行模式
            <select
              aria-label="剧情生成模式"
              value={mode}
              disabled={!!busyLabel}
              onChange={(e) => setMode(e.target.value as StoryGenerationMode)}
              style={{
                border: "1px solid var(--border)",
                borderRadius: 6,
                padding: "4px 8px",
                background: "var(--canvas)",
              }}
            >
              <option value="live">Live 真模型</option>
              <option value="offline">离线夹具试跑（零费用）</option>
            </select>
          </label>
        </div>
      </div>

      <nav className={styles.stepper} aria-label="剧情生成阶段">
        <button
          type="button"
          className={styles.stepBtn}
          aria-current={step === 1 ? "step" : undefined}
          disabled={!!busyLabel}
          onClick={() => setStep(1)}
        >
          <span className={styles.stepNum}>1</span>
          <span>约束单与 3 方向发散</span>
        </button>
        <button
          type="button"
          className={styles.stepBtn}
          aria-current={step === 2 ? "step" : undefined}
          disabled={!!busyLabel || (!selectedConcept && !blueprint)}
          onClick={() => setStep(2)}
        >
          <span className={styles.stepNum}>2</span>
          <span>冻结蓝图与知情矩阵</span>
        </button>
        <button
          type="button"
          className={styles.stepBtn}
          aria-current={step === 3 ? "step" : undefined}
          disabled={!!busyLabel || !blueprint}
          onClick={() => setStep(3)}
        >
          <span className={styles.stepNum}>3</span>
          <span>逐场实机剧本与导入</span>
        </button>
      </nav>

      {(metaError || error) && (
        <div role="alert" className={styles.errorBox}>
          <span>{error || metaError}</span>
          <button
            type="button"
            className={styles.ghostBtn}
            onClick={() => {
              setError("");
              setMetaError("");
            }}
          >
            关闭
          </button>
        </div>
      )}

      {busyLabel && (
        <div role="status" className={styles.progressBanner}>
          {busyLabel}
        </div>
      )}

      {step === 1 && (
        <>
          <div className={styles.panel}>
            <div className={styles.panelHeader}>
              <h2>第一步：填写任务约束单</h2>
              {meta && meta.presets.length > 0 && (
                <div className={styles.presetRow}>
                  {meta.presets.map((preset) => (
                    <button
                      key={preset.id}
                      type="button"
                      className={styles.ghostBtn}
                      disabled={!!busyLabel}
                      onClick={() => applyPreset(preset.brief)}
                    >
                      载入预设：{preset.label}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className={styles.formGrid}>
              <label className={styles.field}>
                任务类型
                <select
                  aria-label="任务类型"
                  value={brief.quest_type}
                  onChange={(e) =>
                    setBrief({...brief, quest_type: e.target.value as StoryQuestType})
                  }
                >
                  {(Object.keys(QUEST_TYPE_LABELS) as StoryQuestType[]).map((key) => (
                    <option key={key} value={key}>
                      {QUEST_TYPE_LABELS[key]}
                    </option>
                  ))}
                </select>
              </label>

              <label className={styles.field}>
                街区 / 场域
                <input
                  aria-label="街区与场域"
                  list="story-district-options"
                  value={brief.district_or_setting}
                  onChange={(e) => setBrief({...brief, district_or_setting: e.target.value})}
                />
                <datalist id="story-district-options">
                  {(meta?.districts ?? []).map((district) => (
                    <option key={district} value={district} />
                  ))}
                </datalist>
              </label>

              <label className={styles.field}>
                目标场次（2–6）
                <input
                  aria-label="目标场次"
                  type="number"
                  min={2}
                  max={6}
                  value={brief.target_scene_count}
                  onChange={(e) =>
                    setBrief({
                      ...brief,
                      target_scene_count: Math.min(6, Math.max(2, Number(e.target.value) || 4)),
                    })
                  }
                />
              </label>

              <label className={styles.field}>
                时间跨度上限
                <input
                  aria-label="时间跨度上限"
                  value={brief.max_in_world_timespan}
                  onChange={(e) => setBrief({...brief, max_in_world_timespan: e.target.value})}
                />
              </label>

              <label className={styles.fieldWide}>
                任务核心需求与开场想法
                <textarea
                  aria-label="任务核心需求"
                  placeholder="写清这次任务要演什么危机、委托或冲突。系统会自动拼装 Canon 角色偏置与世界规则。"
                  value={brief.premise_prompt}
                  onChange={(e) => setBrief({...brief, premise_prompt: e.target.value})}
                />
              </label>

              <label className={styles.field}>
                暂定题名（可选）
                <input
                  aria-label="暂定题名"
                  placeholder="留空由模型起名"
                  value={brief.title_hint ?? ""}
                  onChange={(e) => setBrief({...brief, title_hint: e.target.value || null})}
                />
              </label>

              <label className={styles.field}>
                风格关键词（顿号分隔）
                <input
                  aria-label="风格关键词"
                  value={toneInput}
                  onChange={(e) => setToneInput(e.target.value)}
                />
              </label>

              <label className={styles.fieldWide}>
                额外不可改动约束（每行一条，可选）
                <textarea
                  aria-label="不可改动约束"
                  style={{minHeight: 54}}
                  placeholder="例如：主角不能复制他人偏置；不要出现某组织秘密介入"
                  value={constraintInput}
                  onChange={(e) => setConstraintInput(e.target.value)}
                />
              </label>
            </div>

            <div className={styles.toggleRow}>
              <label className={styles.toggleItem}>
                <input
                  type="checkbox"
                  checked={brief.include_player_protagonist}
                  onChange={(e) =>
                    setBrief({...brief, include_player_protagonist: e.target.checked})
                  }
                />
                包含玩家协理人主角
              </label>
              <label className={styles.toggleItem}>
                <input
                  type="checkbox"
                  checked={brief.require_anomaly}
                  onChange={(e) => setBrief({...brief, require_anomaly: e.target.checked})}
                />
                强制异象核心机制
              </label>
              <label className={styles.toggleItem}>
                <input
                  type="checkbox"
                  checked={brief.require_bias_mechanics}
                  onChange={(e) => setBrief({...brief, require_bias_mechanics: e.target.checked})}
                />
                强制偏置破局介入
              </label>
              <label className={styles.toggleItem}>
                <input
                  type="checkbox"
                  checked={brief.no_canon_ship_pairing}
                  onChange={(e) => setBrief({...brief, no_canon_ship_pairing: e.target.checked})}
                />
                二游红线：禁止强锁官配
              </label>
            </div>

            {meta && (
              <div className={styles.castSection}>
                <div className={styles.castHint}>
                  <strong>卡司分配</strong>（点击角色切换：未选 → 主角 → 支援 → 禁用；已选主角{" "}
                  {brief.featured_character_ids.length} 位，禁用 {brief.forbidden_character_ids.length} 位）
                </div>
                <div className={styles.chipGrid}>
                  {meta.characters.map((character) => {
                    const role = castRoleOf(brief, character.id);
                    const cls =
                      role === "featured"
                        ? `${styles.chip} ${styles.chipFeatured}`
                        : role === "support"
                          ? `${styles.chip} ${styles.chipSupport}`
                          : role === "forbidden"
                            ? `${styles.chip} ${styles.chipForbidden}`
                            : styles.chip;
                    const tag =
                      role === "featured"
                        ? "主角"
                        : role === "support"
                          ? "支援"
                          : role === "forbidden"
                            ? "禁用"
                            : "";
                    return (
                      <button
                        key={character.id}
                        type="button"
                        className={cls}
                        disabled={!!busyLabel}
                        title={character.occupation || character.id}
                        onClick={() => setBrief((prev) => cycleCastRole(prev, character.id))}
                      >
                        <span>{character.display_name}</span>
                        {tag && <span className={styles.chipTag}>{tag}</span>}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            <div className={styles.actionBar}>
              <small>
                系统会自动挂载选中角色的偏置边界、世界规则和既有剧情锚点，绝不修改正式 Canon。
              </small>
              <button
                type="button"
                className={styles.primaryBtn}
                disabled={!!busyLabel}
                onClick={() => void runStage1Concepts()}
              >
                生成 3 个任务方向
              </button>
            </div>
          </div>

          {concepts.length > 0 && (
            <div className={styles.panel}>
              <div className={styles.panelHeader}>
                <h2>挑一个方向进入蓝图冻结</h2>
                <small>先定方向和异象玩法，不满意直接重抽，不浪费写废稿</small>
              </div>
              <div className={styles.conceptGrid}>
                {concepts.map((candidate) => {
                  const selected = candidate.concept_id === selectedConceptId;
                  return (
                    <article
                      key={candidate.concept_id}
                      className={
                        selected
                          ? `${styles.conceptCard} ${styles.conceptCardSelected}`
                          : styles.conceptCard
                      }
                    >
                      <div>
                        <h3>{candidate.working_title}</h3>
                        <p className={styles.conceptAxis}>{candidate.differentiation_axis}</p>
                      </div>
                      <dl className={styles.dl}>
                        <dt>30 秒开场钩子</dt>
                        <dd>{candidate.hook}</dd>
                        <dt>核心冲突</dt>
                        <dd>{candidate.central_conflict}</dd>
                        {candidate.anomaly_rule && (
                          <>
                            <dt>异象规则</dt>
                            <dd>{candidate.anomaly_rule}</dd>
                          </>
                        )}
                        {candidate.bias_gameplay_hook && (
                          <>
                            <dt>偏置玩法介入</dt>
                            <dd>{candidate.bias_gameplay_hook}</dd>
                          </>
                        )}
                        <dt>玩家核心动词</dt>
                        <dd>{candidate.player_core_verb}</dd>
                        <dt>人物摩擦</dt>
                        <dd>{candidate.character_friction}</dd>
                        <dt>结局落点</dt>
                        <dd>{candidate.ending_payoff}</dd>
                      </dl>
                      <div className={styles.cardFoot}>
                        <button
                          type="button"
                          className={selected ? styles.primaryBtn : styles.ghostBtn}
                          disabled={!!busyLabel}
                          onClick={() => void runStage2Blueprint(candidate)}
                        >
                          选定此方向并冻结蓝图
                        </button>
                      </div>
                    </article>
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}

      {step === 2 && (
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <h2>第二步：冻结剧情蓝图与知情矩阵</h2>
            <div className={styles.presetRow}>
              <button
                type="button"
                className={styles.ghostBtn}
                disabled={!!busyLabel}
                onClick={() => setStep(1)}
              >
                返回重选方向
              </button>
              <button
                type="button"
                className={styles.ghostBtn}
                disabled={!!busyLabel || !selectedConcept}
                onClick={() => void runStage2Blueprint()}
              >
                按意见重做蓝图
              </button>
              <button
                type="button"
                className={styles.primaryBtn}
                disabled={!!busyLabel || !blueprint}
                onClick={() => void runStage3AllScenes()}
              >
                确认蓝图 · 逐场生成实机剧本
              </button>
            </div>
          </div>

          <label className={styles.fieldWide}>
            给架构师的定向修改意见（可选，填完点“按意见重做蓝图”）
            <input
              aria-label="蓝图修改意见"
              placeholder="例如：把第 2 场的转折改成由玩家核对两份单据拆穿，不要让 NPC 直接说破"
              value={blueprintFeedback}
              onChange={(e) => setBlueprintFeedback(e.target.value)}
            />
          </label>

          {blueprint && (
            <>
              <div className={styles.twoCol}>
                <div className={styles.subBox}>
                  <h3>{blueprint.title}</h3>
                  <p>{blueprint.logline}</p>
                  <small>场域与时间：{blueprint.setting_and_time}</small>
                  {blueprint.temporary_inventions.length > 0 && (
                    <small>临时虚构（非 Canon）：{blueprint.temporary_inventions.join("、")}</small>
                  )}
                </div>

                {blueprint.anomaly_mechanic && (
                  <div className={styles.subBox}>
                    <h3>核心异象：{blueprint.anomaly_mechanic.working_name}</h3>
                    <dl className={styles.dl}>
                      <dt>现实载体</dt>
                      <dd>{blueprint.anomaly_mechanic.anchor_carrier}</dd>
                      <dt>触发闭环</dt>
                      <dd>{blueprint.anomaly_mechanic.trigger_loop}</dd>
                      <dt>误导表象</dt>
                      <dd>{blueprint.anomaly_mechanic.misleading_appearance}</dd>
                      <dt>反制与断环</dt>
                      <dd>{blueprint.anomaly_mechanic.counterplay_and_break_condition}</dd>
                    </dl>
                  </div>
                )}
              </div>

              <div className={styles.subBox}>
                <h3>人物知情矩阵（防降智 / 防全知）</h3>
                <table className={styles.matrixTable}>
                  <thead>
                    <tr>
                      <th>角色</th>
                      <th>开场已知</th>
                      <th>误判 / 隐瞒</th>
                      <th>获知场次</th>
                      <th>全程严禁知情</th>
                    </tr>
                  </thead>
                  <tbody>
                    {blueprint.knowledge_matrix.map((row, idx) => (
                      <tr key={idx}>
                        <td>
                          <strong>{row.holder_name}</strong>
                        </td>
                        <td>{row.knows_at_start.join("；") || "—"}</td>
                        <td>{row.hidden_or_misbelieves.join("；") || "—"}</td>
                        <td>{row.learns_in_scene_id || "—"}</td>
                        <td>{row.must_not_know.join("；") || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className={styles.sceneBeatList}>
                {blueprint.scenes.map((scene, idx) => (
                  <article key={scene.scene_id} className={styles.sceneBeatCard}>
                    <div className={styles.sceneBeatHead}>
                      <strong>
                        第 {idx + 1} 场 · {scene.title}
                      </strong>
                      <small>
                        {scene.location} ｜ 登场：{scene.present_characters.join("、")}
                      </small>
                    </div>
                    <dl className={styles.dl}>
                      <dt>任务目标</dt>
                      <dd>{scene.objective}</dd>
                      <dt>入场 → 冲突转折 → 出场</dt>
                      <dd>
                        {scene.entering_state} → {scene.conflict_turn} → {scene.exiting_state}
                      </dd>
                      <dt>玩家交互点</dt>
                      <dd>{scene.player_interaction}</dd>
                      {scene.failure_or_retry_beat && (
                        <>
                          <dt>失败 / 重试反馈</dt>
                          <dd>{scene.failure_or_retry_beat}</dd>
                        </>
                      )}
                    </dl>
                  </article>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {step === 3 && blueprint && (
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <h2>
              第三步：逐场实机剧本（已完成 {generatedCount} / {blueprint.scenes.length} 场）
            </h2>
            <div className={styles.presetRow}>
              <button
                type="button"
                className={styles.ghostBtn}
                disabled={!!busyLabel}
                onClick={() => setStep(2)}
              >
                返回蓝图
              </button>
              <button
                type="button"
                className={styles.ghostBtn}
                disabled={!!busyLabel}
                onClick={() => void runStage3AllScenes()}
              >
                全部重新生成
              </button>
              {hasExistingDraft && (
                <button
                  type="button"
                  className={styles.ghostBtn}
                  disabled={!!busyLabel || generatedCount === 0}
                  onClick={() => handleApply(false)}
                >
                  覆盖写入当前草稿
                </button>
              )}
              <button
                type="button"
                className={styles.primaryBtn}
                disabled={!!busyLabel || generatedCount === 0}
                onClick={() => handleApply(true)}
              >
                载入分场编辑器
              </button>
            </div>
          </div>

          <div className={styles.sceneBeatList}>
            {blueprint.scenes.map((scene, idx) => {
              const generated = sceneResults[scene.scene_id];
              return (
                <article key={scene.scene_id} className={styles.sceneBeatCard}>
                  <div className={styles.sceneBeatHead}>
                    <strong>
                      第 {idx + 1} 场 · {generated?.scene_script.title || scene.title}
                    </strong>
                    <small>目标：{generated?.scene_script.objective || scene.objective}</small>
                  </div>
                  {generated ? (
                    <>
                      <div className={styles.sceneScriptBody}>{generated.rendered_script}</div>
                      <small>衔接下一场：{generated.scene_script.continuity_handoff}</small>
                    </>
                  ) : (
                    <small>等待生成…</small>
                  )}
                  <div className={styles.rewriteRow}>
                    <input
                      aria-label={`第 ${idx + 1} 场改稿意见`}
                      placeholder="对这一场不满意？写具体意见（如：台词更短更冲、加一个核对选项）再点重写"
                      value={sceneNotes[scene.scene_id] ?? ""}
                      onChange={(e) =>
                        setSceneNotes((prev) => ({...prev, [scene.scene_id]: e.target.value}))
                      }
                    />
                    <button
                      type="button"
                      className={styles.ghostBtn}
                      disabled={!!busyLabel}
                      onClick={() => void rewriteSingleScene(scene.scene_id)}
                    >
                      {generated ? "重写这一场" : "单独生成这场"}
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
