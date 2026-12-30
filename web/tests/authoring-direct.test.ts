import assert from "node:assert/strict";
import {test} from "node:test";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {AuthoringDirectReviewPanel} from "../features/combat-designer/AuthoringDirectReviewPanel";
import type {CombatDesignerGenerationRun} from "../lib/api/combat-designer-types";

test("AuthoringDirectReviewPanel renders creative kit, C1-C6, V1.1 1-15 table, and accept/reject actions", () => {
  const run = {
    schema_version: "combat-skillkit-generation-run/2.0",
    pipeline_version: 6,
    revision: 3,
    generation_contract: "combat_designer_v6_unified",
    generation_mode: "authoring_direct",
    workflow_mode: "product_workbench_vnext",
    run_id: "run-direct-1",
    character_id: "char_launch_002",
    brief: "从零设计试作角色",
    source_fingerprint: "fp-parfait",
    provider: "opencode_go",
    model: "glm-5.3-flash",
    status: "SUCCEEDED",
    current_stage: "human_review",
    stage_status: {core_concept: "SUCCEEDED", numeric_constellations: "SUCCEEDED", human_review: "REVIEW_REQUIRED"},
    core_proposal: null,
    skill_proposal: null,
    numeric_proposal: null,
    final_kit: null,
    error: null,
    audits: [],
    cancel_requested: false,
    resume_available: false,
    resume_count: 0,
    max_provider_calls: 4,
    manual_resume_call_limit: 1,
    created_at: "2026-12-29T00:00:00Z",
    updated_at: "2026-12-29T00:00:00Z",
    authoring_direct_proposal: {
      design_status: "PENDING_REVIEW",
      kit: {
        combat_identity: {element: "折光", combat_profession: "强袭", team_role: "前台站场主C", rarity_tier: "S"},
        core_mechanic: {name: "溢价押注", rule: "叠筹码后主动止盈", trigger: "普攻与E", payoff: "高爆发", limitation: "超时回撤"},
        core_loop: "E -> BA -> Q",
        resources: [{resource_id: "premium_chips", name: "溢价筹码", purpose: "Q 止盈消耗", capacity_hint: "5 层"}],
        r_status: "NO_SKILL",
        skills: {
          basic_attack: {name: "金棱四连", description: "四段折光连击", trigger: "普攻", actions: ["造成折光伤害"]},
          passive: {name: "风险溢价", description: "每层增伤", trigger: "常驻", actions: ["每层+6%折光伤害"]},
          e: {name: "盘口加注", description: "获筹码", trigger: "E", actions: ["造成伤害并+2层"]},
          q: {name: "头奖清算", description: "消耗筹码引爆", trigger: "Q", actions: ["爆发伤害"]},
          support: {name: "金匣入席", description: "支援切入", trigger: "支援切换", actions: ["切入打击并+2层"]},
        },
        states: ["溢价标记"],
        constellations: [
          {id: "C1", name: "首轮建仓", effect: "开局+3层"},
          {id: "C2", name: "杠杆红利", effect: "无视15%防御"},
          {id: "C3", name: "精准报价", effect: "普通攻击、E 技能和 Q 技能的等级分别提高 3 级；技能等级最高不超过 15 级。被动与 Support 不受影响。"},
          {id: "C4", name: "稳健对冲", effect: "+8%暴击"},
          {id: "C5", name: "顺势加仓", effect: "E追加伤害"},
          {id: "C6", name: "终局清盘", effect: "Q后免费终结斩"},
        ],
        rotations: ["20s标准轴"],
      },
      numeric: {
        values: [
          {authoring_id: "q_burst", skill_slot: "q", label: "Q 头奖爆发", value: 1685, unit: "%ATK", growth_scaled: true, level_12: 3200, level_15: 3810, rationale: "V1.1 爆发池"},
        ],
        design_notes: ["S0 510 MV/s"],
      },
      expanded_values: [
        {authoring_id: "q_burst", label: "Q 头奖爆发", value: "1685.0", unit: "%ATK", level_12: "3200.0", level_15: "3811.2", level_values: Array.from({length: 15}, (_, i) => String(1685 + i * 100))},
      ],
    },
  } as unknown as CombatDesignerGenerationRun;

  const markup = renderToStaticMarkup(createElement(AuthoringDirectReviewPanel, {
    run,
    currentDraft: null,
    onReviewed: () => undefined,
  }));

  assert.match(markup, /data-testid="authoring-direct-review"/);
  assert.match(markup, /溢价押注/);
  assert.match(markup, /头奖清算/);
  assert.match(markup, /终局清盘/);
  assert.match(markup, /查看 1–15 级/);
  assert.match(markup, /data-testid="authoring-direct-accept-and-publish"/);
  assert.match(markup, /data-testid="authoring-direct-accept-new"/);
  assert.match(markup, /data-testid="authoring-direct-reject"/);
});
