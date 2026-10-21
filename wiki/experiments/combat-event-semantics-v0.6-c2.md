---
type: experiment
title: V0.6-C2 Combat Event Semantics and Mechanism Closure
description: Native hit identity, status lifecycle projections, legacy/candidate counting comparison, and serial shared-runtime evidence.
status: current
confidence: high
created: 2026-10-19
updated: 2026-10-19
tags: [experiment, combat, event-semantics, relics, v0.6-c2]
related: ["[[experiments/combat-skill-relic-evidence-closure-v0.6-c1.4b]]", "[[experiments/combat-relic-set-catalog-v0.6]]", "[[roadmap/current]]"]
sources: ["docs/combat_hit_semantics_v0_6_c2.md", "docs/combat_status_lifecycle_v0_6_c2.md", "docs/combat_event_semantics_integration_v0_6_c2.md", "experiments/combat_balance_sim/v0_6_c2/"]
---

# V0.6-C2 Combat Event Semantics and Mechanism Closure

## Contract

C2 adds an opt-in observer over the existing C1.4b shared battle engine. The versioned hit contract distinguishes BattleSession, action, hit judgement, multi-target wave, target, damage settlement, and causal damage identities. The existing DamageLedger and Runtime status containers remain authoritative.

Native hit IDs are assigned at the real hit-resolution boundary. Misses get an ID and no damage ID. Reactions share the initiating hit identity while retaining a separate damage ID. Overload pulse damage has no new hit identity. The current engine has real same-action multi-target normal waves but no same-target segmented skill dispatch.

## Evidence

- Final run: artifacts/combat_sim_v0_6_c2/run_20261019T051413_347802Z_c2/
- 18 shared battles, 18 same-seed replays, all replay hashes match.
- 120 hit events and four real misses; all 18 DamageLedger totals and unique IDs validate.
- Run Manifest SHA-256: b56723e463c5fed0dc6dd839c14898d6a48fb2e6211e9a32072c91bbb98a2a07.
- The Overload pilot counts six legacy events across three actions with an action cap of two. A counterfactual per-action rule would count three; no old runtime migrated.
- Slow Signal moves next_attack_at by 0.6 seconds in both seeds. P04 owns the control while P03 supplies the extending hit.
- The Archive/Misaligned cross-set event retains P01 source and P06 consumer identity. A real E miss releases Archive's reservation; the following legal Q consumes once.
- The targeted C2 plus historical compatibility regression run passes 257 tests.

The 40-second pilot battles all time out and are reachability evidence only. Archive multi-consumable selection passed deterministic Runtime API tests but was not reached in a real battle. Same-target multi-hit, C2-specific interruption with pending Archive state, Slow Signal miss/pre-commit controls against a live state, and DOT tick reachability remain inconclusive.

## Approval boundary

No design or balance approval was issued. Candidate count policies remain counterfactual. Parallel DamagePolicy safety, off-field R, Boss control, DOT instance lifecycle, perfect-dodge attribution, and dynamic weapon passive compatibility remain independent INCONCLUSIVE items.

See the detailed [hit semantics report](../../docs/combat_hit_semantics_v0_6_c2.md), [status lifecycle report](../../docs/combat_status_lifecycle_v0_6_c2.md), [integration report](../../docs/combat_event_semantics_integration_v0_6_c2.md), and [audit handoff](../../docs/combat_c2_independent_audit_handoff.md).
