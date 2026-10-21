---
type: experiment
title: V0.6-C3 Build and Combat Rotation Validation
description: Isolated role-loop, relic-build, encounter, and strategy experiments over the shared combat runtime.
status: current
confidence: medium
created: 2026-10-19
updated: 2026-10-19
tags: [combat, experiment, relics, rotation, v0.6-c3]
related: ["[[experiments/combat-c2-audit-remediation-v0.6]]", "[[roadmap/current]]"]
sources: ["docs/combat_c3_integration_report.md", "docs/combat_c3_milestone_closeout.md", "docs/combat_role_rotation_v0_6_c3.md", "docs/combat_relic_build_validation_v0_6_c3.md", "docs/combat_encounter_strategy_validation_v0_6_c3.md"]
---

# V0.6-C3 Build and Combat Rotation Validation

## Durable finding

C3 adds an isolated state-aware build and rotation runner on top of the existing C2 observer and C1.4b shared battle runtime. The final run contains 122 battles, 3,638 policy decisions, 48 relic-effect pairs, 48 rotation pairs, and 122/122 deterministic full-evidence replays. The shared BattleEngine reported Victory for all 122 validation battles across four frozen experimental encounters; this is reachability evidence, not a clear-rate estimate, because the final batch had no defeat or timeout.

The six authoritative `CombatRoleProfile` IDs remain generic responsibility labels. The six executable `assault`/`breaker`/`catalyst`/`coordinator`/`amplifier`/`guard` actors are V0.3 test prototypes and are not approved role mappings. Four prototypes use generic E/Q templates; P06 lacks native Q/R. Thus complete role-specific five-skill gameplay remains an open design/runtime gap.

The twelve relics were compared with a two-by-two build/strategy matrix using matched seeds. Real C3 evidence includes Long Afterglow DOT extensions, Closed Loop resource refunds, Unprocessed Negative latent consumption, and the causal Misaligned Scale → Displaced Archive status consumption. Several target effects remained unreachable in the chosen C3 scenarios. Two seeds per cell support descriptive observations only; there is no build ranking or balance approval.

DamageLedger, C2 hit/status identity, shared resource settlement, and deterministic replay validated. Native action-cost time and ActionLifecycle active-span time remain distinct (4,660.82s vs 3,750.65s in aggregate), so action-time integrity is inconclusive. Role-specific kits, defeat/timeout samples, and several relic branches remain open. Overall C3 is INCONCLUSIVE; design approval, balance approval, and production enablement are all false.

## Reproduction anchors

- Final run: `artifacts/combat_sim_v0_6_c3/run_20261019T065113_183982Z_c3`
- Final manifest SHA-256: `73f13e2ba70d859d41366f602ac6ea49b7ac6de57e95b8fd2324137edbf6b4d2`
- Final config SHA-256: `33d145eafc73a66369e5bfbb86a5a4d18ae5032511fa5cfca7b8172a2ef60cce`
- Calibration pilot: `artifacts/combat_sim_v0_6_c3/calibration/run_20261019T065047_170760Z_c3_pilot` (8 battles; seeds excluded from validation)
- Validation seeds: `20268910`, `20268911`
- Full report: [integration report](../../docs/combat_c3_integration_report.md)
- Audit handoff: [independent audit handoff](../../docs/combat_c3_independent_audit_handoff.md)

## Engineering closeout

The user-reported DeepSeek audit found no mandatory Runtime defect, accepted the 122 victories and ledger/replay evidence, and flagged low four-piece identifiability plus differing time measures. C3 closeout raises the experiment schema to 1.1.0 and keeps old Runs read-only. New outputs distinguish `nominal_action_cost`, `actual_lifecycle_span`, and `battle_elapsed`; policy observations separate visible battle facts from fixture controls and no longer inspect private relic state maps. Accepted actions carry Runtime-issued IDs, rejected actions carry their Runtime reason. C3 is explicitly serial-only: its own overlapping calls are rejected and its module patches restore in `finally`; this is not a claim that unrelated C1.4 calls are thread-safe.

On the immutable final Run's 48 build pairs, 39 pairs agree across the specified eight aggregate measures (nominal cost, lifecycle span, elapsed time, total damage, damage taken, calendar DPS, switch count, resource spent). This is aggregate-metric agreement only; no claim is made that all event traces are identical. The closeout ran 20 C3 targeted tests and no battle rerun.

Follow-up work is registered for official role kits, four-piece strategy identifiability, defeat/timeout scenarios, and a future formal balance study. Overall C3 remains INCONCLUSIVE and no design, balance, or production approval changed. See the [closeout report](../../docs/combat_c3_milestone_closeout.md).
