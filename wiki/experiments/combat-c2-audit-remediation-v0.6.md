---
type: experiment
title: C2 Audit Remediation V0.6
description: Versioned repairs for Slow Signal, Archive, trigger_kind, Damage→Hit coverage, Hit/Miss metrics, and Run evidence identity.
status: current
confidence: high
created: 2026-10-19
updated: 2026-10-19
tags: [combat, v0.6-c2, audit, evidence]
related: ["[[experiments/combat-event-semantics-v0.6-c2]]", "[[roadmap/current]]"]
sources: ["docs/combat_c2_audit_remediation.md", "experiments/combat_balance_sim/v0_6_c2/engine.py", "experiments/combat_balance_sim/v0_6_c2/contracts.py", "experiments/combat_balance_sim/v0_6_c2/runner.py"]
---

# Scope and outcome

The focused audit-remediation slice passes. It fixes C2 read-only evidence projection and metric contracts without changing C0–C1.4b Runtime, the shared DamageLedger, ActionLifecycle, damage settlement, production routing, Canon, or relic values. The previous C2 authoritative Run and reports remain unchanged.

The full C2 milestone remains `INCONCLUSIVE`; same-target segmented hits, real multi-consumable Archive selection, DOT tick reachability, parallel DamagePolicy safety, and other pre-existing boundaries were not advanced.

## Durable findings

- Slow Signal's native Phase 4 `ControlState` correctly retained its source damage/reaction/action. The old C2 applied-event row incorrectly borrowed the later extension damage/hit as the generic event association. C2 1.1 now separates control source from extension consumer and follows a derived reaction's DamageLedger cause chain to its originating Hit.
- Archive's existing two-live-eligible-status and at-least-one-consumable gate matches the frozen Phase 5 contract. C2 now joins status creation, consumption, and terminal snapshot evidence. Actual stagger is read from Runtime/C1.4b evidence.
- C1.1 ActionLifecycle, C1.2 SkillSource, and C1.3 SkillSource provide trigger kinds for selected real actions. C2 copies explicit values only; unavailable values remain null and conflicts are `UNRESOLVED`.
- The final 18-battle Run reports 120 hit judgements, 116 successes, 4 misses, and 120 resolved IDs. Root native damage coverage is 104/104; 96 derived rows have resolved causes; unresolved damage count is zero.
- Evidence aggregation uses `(run_id, battle_id)` as its physical locator. Logical battle/hit identity stays deterministic and does not include wall-clock time.

## Reproducible evidence

- New Run: `artifacts/combat_sim_v0_6_c2/run_20261019T055720_786495Z_c2/`
- New Run Manifest SHA-256: `6ae98633b45d23bc38f2b212c78e45ebff3b61a82fdba3530815ad08f09ce0df`
- The preserved `run_20261019T055216_758985Z_c2` is an earlier exploratory run, superseded by the final causal-source projection Run above.
- Pinned historical Run remains `run_20261019T051413_347802Z_c2`, Manifest SHA-256 `b56723e463c5fed0dc6dd839c14898d6a48fb2e6211e9a32072c91bbb98a2a07`.
- Audit package: `artifacts/combat_sim_v0_6_c2/audit_remediation/run_20261019T055720_786495Z_c2/`
- 18/18 same-seed replay matches; paired BattleResult/action/resource traces and 200 DamageLedger rows match the pinned C2 Run; Hit IDs retain their original order and values.
- 270 targeted C2/C1/relic/combat-foundation tests pass. This is compatibility and evidence-integrity validation, not balance or product-mechanic approval.

