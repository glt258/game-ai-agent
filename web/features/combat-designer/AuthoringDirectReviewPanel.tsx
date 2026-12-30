"use client";

import {useState} from "react";
import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CombatAuthoringDraftRecord} from "../../lib/api/types";
import type {CombatDesignerGenerationRun} from "../../lib/api/combat-designer-types";
import {COMBAT_SKILL_SLOTS} from "./combat-labels";

type Props = {
  run: CombatDesignerGenerationRun;
  currentDraft: CombatAuthoringDraftRecord | null;
  busy?: boolean;
  onReviewed: (result: {
    generation_run: CombatDesignerGenerationRun;
    authoring_draft: CombatAuthoringDraftRecord | null;
    publishedToCanon?: boolean;
  }) => void;
};

export function AuthoringDirectReviewPanel({run, currentDraft, busy = false, onReviewed}: Props) {
  const [submitting, setSubmitting] = useState<"accept_and_publish" | "accept_current" | "accept_new" | "reject" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const proposal = run.authoring_direct_proposal;
  if (!proposal || !proposal.kit) return null;

  const {kit, numeric, expanded_values: expandedValues = [], design_status: status} = proposal;
  const isPending = status === "PENDING_REVIEW";
  const hasCompatibleCurrentDraft = Boolean(
    currentDraft
    && currentDraft.character_id === run.character_id,
  );

  const submitReview = async (mode: "accept_and_publish" | "accept_current" | "accept_new" | "reject") => {
    if (submitting || busy) return;
    if (mode === "reject" && !window.confirm("确认拒绝这份策划直出方案吗？生成记录会保留，不会修改草稿。")) {
      return;
    }
    if (
      mode === "accept_and_publish"
      && !window.confirm(
        "确认采纳当前方案，并直接定稿写入正式角色库（characters.yaml 的 combat.creative_design）？\n\n注：Runtime 缺口将记为后续工程化待办，不会覆盖或伪造可执行 Runtime 代码。",
      )
    ) {
      return;
    }
    setSubmitting(mode);
    setError(null);
    try {
      const runRevision = run.revision ?? 1;
      const useCurrentDraft = (mode === "accept_current" || mode === "accept_and_publish")
        && hasCompatibleCurrentDraft
        && currentDraft;
      const payload = mode === "reject"
        ? {
          action: "reject" as const,
          expected_run_revision: runRevision,
        }
        : useCurrentDraft
          ? {
            action: "accept" as const,
            expected_run_revision: runRevision,
            draft_id: currentDraft.draft_id,
            expected_revision: currentDraft.revision,
            save_as_new: false,
          }
          : {
            action: "accept" as const,
            expected_run_revision: runRevision,
            save_as_new: true,
          };
      const result = await apiClient.reviewCombatAuthoringDirectGenerationRun(run.run_id, payload);
      if (mode !== "accept_and_publish" || !result.authoring_draft) {
        onReviewed({...result, publishedToCanon: false});
        return;
      }
      let currentSaved = result.authoring_draft;
      try {
        const finResp = await fetch(
          `/api/combat-designer/authoring-drafts/${encodeURIComponent(currentSaved.draft_id)}/finalize`,
          {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
              expected_revision: currentSaved.revision,
              accept_runtime_gaps: true,
            }),
          },
        );
        const finBody = await finResp.json().catch(() => null) as (CombatAuthoringDraftRecord & {error?: {message?: string}}) | null;
        if (!finResp.ok || !finBody || !("draft_id" in finBody)) {
          throw new Error(finBody?.error?.message ?? `创作定稿失败（HTTP ${finResp.status}）；草稿已保存，可到方案审核页重试。`);
        }
        currentSaved = finBody;
        const pubResp = await fetch(
          `/api/combat-designer/authoring-drafts/${encodeURIComponent(currentSaved.draft_id)}/publish-creative-design`,
          {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
              expected_revision: currentSaved.revision,
              confirmation: "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK",
            }),
          },
        );
        const pubBody = await pubResp.json().catch(() => null) as (CombatAuthoringDraftRecord & {error?: {message?: string}}) | null;
        if (!pubResp.ok || !pubBody || !("draft_id" in pubBody)) {
          throw new Error(pubBody?.error?.message ?? `写入正式角色库失败（HTTP ${pubResp.status}）；定稿已保存，可到方案审核页重试写入。`);
        }
        onReviewed({
          generation_run: result.generation_run,
          authoring_draft: pubBody,
          publishedToCanon: true,
        });
      } catch (publishError) {
        onReviewed({
          generation_run: result.generation_run,
          authoring_draft: currentSaved,
          publishedToCanon: false,
        });
        setError(
          publishError instanceof Error
            ? publishError.message
            : "草稿已保存，但自动定稿或写入正式角色库失败；可在方案审核页重试。",
        );
      }
    } catch (caught) {
      setError(
        caught instanceof ApiClientError
          ? caught.message
          : caught instanceof Error
            ? caught.message
            : "审核提交失败，原草稿保持不变。",
      );
    } finally {
      setSubmitting(null);
    }
  };

  const expandedById = new Map(expandedValues.map((item) => [item.authoring_id, item]));
  const statusLabel = status === "PENDING_REVIEW"
    ? "待审核"
    : status === "ACCEPTED"
      ? "已采纳写入草稿"
      : status === "REJECTED"
        ? "已拒绝"
        : "处理中";

  return (
    <section className="combat-design-first-review" data-testid="authoring-direct-review" aria-label="策划直出方案审核">
      <header className="combat-module-section-heading">
        <div>
          <p className="section-label">策划直出 · 完整角色设计方案</p>
          <h2>{kit.core_mechanic.name || "完整技能组与 V1.1 数值方案"}</h2>
          <p>
            定位：{kit.combat_identity.rarity_tier ? `${kit.combat_identity.rarity_tier} 级 · ` : ""}
            {kit.combat_identity.element} · {kit.combat_identity.combat_profession} · {kit.combat_identity.team_role}
          </p>
        </div>
        <span className="combat-status-pill" data-status={status === "ACCEPTED" ? "complete" : "pending"}>
          {statusLabel}
        </span>
      </header>

      <p className="context-notice" role="status">
        此方案采用「策划直出轨」，不经过严苛的 Runtime DSL 编译器；采纳后直接生成可编辑的完整创作草稿，可随时手动微调、确认创作定稿并写入正式角色库（Canon）。
      </p>

      <section aria-label="核心玩法与资源">
        <h3>核心玩法与循环</h3>
        <p><strong>核心机制：</strong>{kit.core_mechanic.rule}</p>
        <p><strong>触发：</strong>{kit.core_mechanic.trigger} · <strong>收益：</strong>{kit.core_mechanic.payoff} · <strong>限制：</strong>{kit.core_mechanic.limitation}</p>
        <p><strong>核心循环：</strong>{kit.core_loop}</p>
        {kit.resources.length > 0 && (
          <ul>
            {kit.resources.map((res) => (
              <li key={res.resource_id}>
                <strong>{res.name}</strong>（<code>{res.resource_id}</code>）{res.capacity_hint ? ` · 上限参考 ${res.capacity_hint}` : ""}：{res.purpose}
              </li>
            ))}
          </ul>
        )}
        {kit.states.length > 0 && (
          <p><strong>关键状态：</strong>{kit.states.join("；")}</p>
        )}
      </section>

      <section aria-label="技能组预览">
        <h3>技能组（{kit.r_status === "DEFINED" ? "含可选 R" : "5 必备槽 · R 不配置"}）</h3>
        <div className="combat-overview-skill-grid">
          {COMBAT_SKILL_SLOTS.map((slot) => {
            const skill = kit.skills[slot.id];
            if (!skill) {
              return (
                <article key={slot.id} className="combat-overview-skill-card">
                  <strong>{slot.label} · {slot.id === "r" ? "不配置（NO_SKILL）" : "未生成"}</strong>
                </article>
              );
            }
            return (
              <article key={slot.id} className="combat-overview-skill-card">
                <strong>{slot.label} · {skill.name}</strong>
                <p>{skill.description}</p>
                <p><small>触发：{skill.trigger}</small></p>
                <ul>
                  {skill.actions.map((action, idx) => (
                    <li key={idx}>{action}</li>
                  ))}
                </ul>
              </article>
            );
          })}
        </div>
      </section>

      <section aria-label="六命座预览">
        <h3>六命座（C1–C6）</h3>
        <ol>
          {kit.constellations.map((item) => (
            <li key={item.id}>
              <strong>{item.id} · {item.name}</strong>：{item.effect}
            </li>
          ))}
        </ol>
      </section>

      {numeric && (
        <section aria-label="V1.1 数值与等级成长表">
          <h3>V1.1 数值参数表（共 {numeric.values.length} 项 · 成长项已按 1.06^(Lv-1) 展开 1–15 级）</h3>
          <div style={{overflowX: "auto"}}>
            <table style={{width: "100%", borderCollapse: "collapse", fontSize: "0.92rem"}}>
              <thead>
                <tr>
                  <th style={{textAlign: "left", padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>参数</th>
                  <th style={{textAlign: "left", padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>1 级 / 固定值</th>
                  <th style={{textAlign: "left", padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>12 级</th>
                  <th style={{textAlign: "left", padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>15 级</th>
                  <th style={{textAlign: "left", padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>单位</th>
                  <th style={{textAlign: "left", padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>依据</th>
                </tr>
              </thead>
              <tbody>
                {numeric.values.map((item) => {
                  const expanded = expandedById.get(item.authoring_id);
                  const lv1 = expanded?.value ?? item.value;
                  const lv12 = expanded?.level_12 ?? item.level_12;
                  const lv15 = expanded?.level_15 ?? item.level_15;
                  return (
                    <tr key={item.authoring_id}>
                      <td style={{padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>
                        <strong>{item.label}</strong>
                        {expanded?.level_values && expanded.level_values.length === 15 && (
                          <details style={{marginTop: "2px"}}>
                            <summary style={{fontSize: "0.8rem", cursor: "pointer"}}>查看 1–15 级</summary>
                            <small>{expanded.level_values.map((v, i) => `Lv${i + 1}:${v}`).join(" / ")}</small>
                          </details>
                        )}
                      </td>
                      <td style={{padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>{lv1}</td>
                      <td style={{padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>{lv12 ?? "—"}</td>
                      <td style={{padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>{lv15 ?? "—"}</td>
                      <td style={{padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>{item.unit}</td>
                      <td style={{padding: "6px 8px", borderBottom: "1px solid var(--border)"}}>{item.rationale || "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {numeric.design_notes && numeric.design_notes.length > 0 && (
            <div style={{marginTop: "8px"}}>
              <strong>数值核算说明：</strong>
              <ul>
                {numeric.design_notes.map((note, idx) => <li key={idx}>{note}</li>)}
              </ul>
            </div>
          )}
          {(numeric.rotations?.length || kit.rotations?.length) ? (
            <div style={{marginTop: "8px"}}>
              <strong>标准 20 秒循环轴：</strong>
              <ul>
                {(numeric.rotations?.length ? numeric.rotations : kit.rotations ?? []).map((line, idx) => <li key={idx}>{line}</li>)}
              </ul>
            </div>
          ) : null}
        </section>
      )}

      {error && <p className="notice error" role="alert">{error}</p>}

      {isPending && (
        <div className="full-kit-actions" style={{marginTop: "16px"}} data-testid="authoring-direct-actions">
          <div>
            <strong>满意这份方案？可直接提交入库或先存为草稿</strong>
            <p>可直接一键采纳、定稿并写入正式角色库（Canon）；若还想手动微调，可先保存为可编辑草稿。</p>
          </div>
          <button
            type="button"
            className="button-primary"
            data-testid="authoring-direct-accept-and-publish"
            disabled={Boolean(submitting) || busy}
            onClick={() => void submitReview("accept_and_publish")}
          >
            {submitting === "accept_and_publish" ? "正在定稿并写入正式角色库…" : "采纳并直接写入正式角色库（Canon）"}
          </button>
          {hasCompatibleCurrentDraft ? (
            <>
              <button
                type="button"
                className="button-secondary"
                data-testid="authoring-direct-accept-current"
                disabled={Boolean(submitting) || busy}
                onClick={() => void submitReview("accept_current")}
              >
                {submitting === "accept_current" ? "正在写入当前草稿…" : "仅采纳到当前草稿"}
              </button>
              <button
                type="button"
                className="button-secondary"
                data-testid="authoring-direct-accept-new"
                disabled={Boolean(submitting) || busy}
                onClick={() => void submitReview("accept_new")}
              >
                {submitting === "accept_new" ? "正在另存草稿…" : "仅另存为新草稿"}
              </button>
            </>
          ) : (
            <button
              type="button"
              className="button-secondary"
              data-testid="authoring-direct-accept-new"
              disabled={Boolean(submitting) || busy}
              onClick={() => void submitReview("accept_new")}
            >
              {submitting === "accept_new" ? "正在创建创作草稿…" : "仅保存为可编辑草稿"}
            </button>
          )}
          <button
            type="button"
            className="button-ghost"
            data-testid="authoring-direct-reject"
            disabled={Boolean(submitting) || busy}
            onClick={() => void submitReview("reject")}
          >
            {submitting === "reject" ? "正在拒绝…" : "拒绝此方案"}
          </button>
        </div>
      )}
    </section>
  );
}
