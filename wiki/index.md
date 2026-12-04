---
type: overview
title: Game AI Agent Wiki Index
description: Durable project-memory entry point for Game AI Agent.
status: current
confidence: high
created: 2026-09-14
updated: 2026-12-02
tags: [index, project-memory]
related: ["[[00-overview]]", "[[roadmap/current]]"]
sources: ["README.md", "CONTEXT.md", "pyproject.toml"]
---

# Game AI Agent Wiki

Read this page, [[00-overview]], and [[roadmap\current]] before substantial work.

- [[00-overview]] — scope and release boundary.
- [Story and Canon data source](../docs/story_state_v0.1.md) — Story Canon, StoryDefinition, and StoryState boundaries.
- [[architecture\knowledge-and-memory]] — KnowledgeResolver and memory boundary.
- [[architecture\art-assets]] — local private art uploads, version chains, and the current portrait pointer.
- [[architecture\model-credential-security]] — provider credential origin binding and local request boundaries.
- [[decisions\canon-authority]] — why Canon is not written by an LLM.
- [Frozen contracts](../docs/project_memory/frozen_contracts.md) — current validation and authority constraints.
- [[experiments\current-baseline]] — current evidence limits.
- [[experiments\combat-balance-sim-v0.1]] — reproducible offline role and mechanism balance screen.
- [[experiments\combat-balance-sim-v0.2-diagnostic]] — staged paired diagnostics for role selection, backline follow-ups, break value, and E02 clearability.
- [[experiments\combat-sim-v0.3-foundation]] — integer-frame foundation, APL decision diagnostics, extensible rules, and the limits of the first controlled coverage run.
- [[experiments\combat-mechanic-validation-v0.3.1]] — executable specialty alternatives, crossed role/element pilot, complete immediate reaction-pair coverage, and unresolved freeze evidence.
- [[experiments\combat-mechanic-evidence-closure-v0.3.2]] — real-battle reachability for all heterogeneous element pairs and the Assault cancel-window diagnosis.
- [[experiments\combat-stat-foundation-v0.4]] — candidate combat stat schema, damage stages, modifier hooks, and paired sensitivity curves.
- [[experiments\combat-equipment-foundation-v0.5]] — corrected effect-equivalent budget direction, candidate level-80 scale, three damage-pool candidates, and isolated weapon/relic schemas.
- [[experiments\combat-relic-system-v0.6-a]] — six-slot relic schema, deterministic substat upgrades, and real combat settlement validation.
- [[experiments\combat-relic-mechanics-v0.6-b-phase1]] — three real-event set mechanics, paired 8-seed pilots, source attribution, and pending semantic decisions.
- [[experiments\combat-relic-mechanics-v0.6-b-phase2]] — Second Voice team consumption and multi-owner FIFO, Crack Survey timeline and counterfactuals, static weapon integration, and tactical strategy pilots.
- [[experiments\combat-relic-mechanics-v0.6-b-phase3]] — DOT instance extension and real extra ticks, cross-actor gauge ownership, scalar skill-resource refunds, and paired strategy costs.
- [[experiments\combat-relic-mechanics-v0.6-b-phase4]] — Section Guide penetration marks, Slow Signal control-window extension, Overload Readout secondary damage, and bounded real-battle evidence.
- [[experiments\combat-relic-mechanics-v0.6-b-phase5]] — Phase 4 two-piece impact audit, three final experimental set mechanics, 120 paired battles, and remaining evidence limits.
- [[experiments\combat-relic-set-catalog-v0.6]] — complete twelve-set candidate catalog with separate implementation, real-battle, and balance states.
- [[experiments\combat-relic-contract-v0.6-c0]] — versioned static two-piece migration, twelve-set dependency audit, five-skill source schema, and C0 real-battle evidence.
- [[experiments\combat-skill-runtime-v0.6-c1.1]] — isolated passive/E/Q execution and explicit source attribution through the shared battle runtime, with C0 resource-settlement compatibility evidence.
- [[experiments\combat-skill-runtime-v0.6-c1.2]] — isolated team support meter, explicit support switching, and real shared-runtime support-skill execution with paired reachability evidence.
- [[experiments\combat-skill-runtime-v0.6-c1.3]] — explicit active-actor R inputs, real E-hit eligibility, shared R execution and interruption, plus counter/assist non-misclassification evidence.
- [[experiments\combat-runtime-audit-remediation-v0.6-c1.3]] — corrected support frame-cost accounting and bounded R rollback, verified C0 version consistency, and scoped policy-restoration evidence.
- [[experiments\combat-skill-relic-integration-v0.6-c1.4]] — explicit five-skill source qualification across twelve relic contracts, six-slot and cross-set pilots, and the mapping decisions that remain unapproved.
- [[experiments\combat-skill-relic-evidence-closure-v0.6-c1.4b]] — real R source-gate causality, Slow Signal and Overload reachability, Archive consumption and Misaligned cross-set causality; unresolved negative-control coverage remains explicit.
- [[experiments\combat-event-semantics-v0.6-c2]] — versioned action/hit/target/damage identity, namespaced status lifecycle projection, Overload hit-versus-action counting, and C2 shared-runtime evidence with unresolved reachability boundaries.
- [[experiments\combat-c2-audit-remediation-v0.6]] — versioned Slow Signal/Archive projection repairs, authoritative trigger_kind propagation, complete Damage→Hit diagnostics, Hit/Miss metrics, and cross-Run evidence locators; broader C2 remains inconclusive.
- [[experiments\combat-build-rotation-validation-v0.6-c3]] — C3 battle evidence plus serial-only closeout, three explicit time measures, arm-safe pairing, policy visibility boundary, and registered follow-up blockers.
- Along Street protagonist and mainline prologue — [formal player identity, Zero Exit Story/StoryDefinition, and StoryState contract](../docs/story_state_v0.1.md); [historical 2026-10-20 setting snapshot](../docs/along_street_world_setting_recovered_2026-10-20.md) (pre-sync; not current state).
- Along Street protagonist / Zero Exit narrative proposal — [protagonist character-writing supplement](../docs/along_street_protagonist_character_design_v1.md) and [full guide-mission script](../docs/along_street_zero_exit_guide_mission_v0.1.md); approved structure is in formal Story/StoryState: disaster-first chronology, name at referral-letter signature, and story end at Tang Qi's doorway welcome. Specific disaster scene, clue, letter authority, and dialogue details remain pending review. Formal onboarding is a later task with no registered Story ID. No combat-skill design.
- [[roadmap\current]] — focus and blockers.
- Nanzhan world baseline and V0.7 planning — [N0 audit](../docs/nanzhan_world_baseline_v0_7_n0.md), [N1–N4 roadmap](../docs/nanzhan_development_roadmap_v0_7.md), and [archived N1 candidate package](../docs/nanzhan_v0_7_n1/README.md). The Story/Faction conflicts are resolved; spatial proposals remain non-Canon.
- [Historical 2026-10-20 design sync inventory](../docs/along_street_recent_design_sync_2026-10-20.md) — pre-synchronization Canon, Story, organization, equipment, skill and monster evidence snapshot.
- [《沿街》/ Game AI Agent 全项目独立审查报告（历史快照）](../docs/audits/along_street_deepseek_project_audit_main-6c017b4.txt) — DeepSeek audit at `main@6c017b4`, status `PROJECT_WIDE_AUDIT_PARTIAL` / `AUDIT_ONLY: YES`; it does not describe the current repository state. [归档说明与后续状态](../docs/audits/along_street_deepseek_project_audit_main-6c017b4.archive.md) records the later A-01 Story data sync without changing the report.
- V0.7 relic acquisition design decision — [design record](../docs/along_street_relic_acquisition_v0_7.md); user-confirmed planning scope, without Canon or Runtime migration.
- [《沿街》正式战斗策划基线 V1.0](../docs/along_street_combat_design_v1.0.md) — six attributes/archetypes and five skill slots with explicit recovery and experimental-status boundaries.
- [《沿街》六职业完整技能候选 V1.2](../docs/along_street_combat_full_design_v1_2.md) — 十二个匿名原型、六十个候选技能，待人工评审；不改变正式 Canon 或生产路由。
- [《沿街》六职业战斗全稿 V1.3](../docs/along_street_combat_full_design_v1_3.md) — 修订 12 个匿名原型和 60 个候选技能，含完整 Support 执行归属审计；待人工评审。
- [《沿街》六属性反应系统 V1.1](../docs/along_street_elemental_reaction_design_v1_1.md) — 六种反应提案、十个确定性场景及隔离实验；不写入 confirmed_rules 或生产 Runtime，待人工评审。
- [正式战斗规则决策清单](../docs/along_street_combat_formal_rules_decision_queue.md) — 按 P0–P4 整理待决策契约、Runtime 缺口与数值待定项；不是审批记录。
- [[architecture\combat-design-registry]] — the combat-design Source of Truth, experiment-status boundary, and opt-in Agent retrieval seam.
- [[architecture\combat-design-public-registry]] — the package-safe synthetic Guide data and strict private Registry selection boundary.
- [[architecture\combat-generation-diagnostics]] — the pure, bounded failure-category and validated field-path projection used by Combat generation responses.
