---
type: experiment
title: Combat relic mechanics V0.6-B Phase 1
description: Real-event implementation and paired pilot for three experimental relic set mechanics.
status: candidate
confidence: medium
created: 2026-10-16
updated: 2026-10-16
tags: [combat, experiment, relics, mechanics]
related: ["[[experiments\\combat-relic-system-v0.6-a]]", "[[experiments\\combat-equipment-foundation-v0.5]]"]
sources: ["docs/combat_relic_mechanics_v0_6_b_phase1.md", "experiments/combat_balance_sim/v0_6_b/runtime.py", "experiments/combat_balance_sim/configs/v0_6_b_relic_mechanics.yaml"]
---

# Combat relic mechanics V0.6-B Phase 1

This isolated experiment implements Crack Survey, Instant Negative, and Second Voice 2-piece and 4-piece candidates on top of the accepted six-slot V0.6-A contract. It reuses the V0.4 damage hooks and event attribution; set effects do not schedule damage or assist events.

The final pilot used eight paired seeds per set and variant, plus eight seeds for each Second Voice consumer policy (88 battles total). All three sets triggered through real legal actions. Crack Survey consumed all eight stress states and all eight break follow-ups. Instant Negative applied eight exposures; six were consumed by a later wearer skill and two expired because the originating action could not consume its own reaction reward. Second Voice converted eight of eight relays into assists under `team_next_assist`; the semantic comparison produced zero of eight consumption under `wearer_next_assist` when the wearer was not the coordinator.

The pilot is mechanism evidence only. Victory intervals are broad, hit point caps limit total-damage interpretation, and damage changes are not a balance ranking. The six-second Crack Survey follow-up duration and Second Voice consumer policy remain pending human review. No other relic sets or weapon integration were implemented.

Final reproducible output is `artifacts/combat_sim_v0_6_b/run_20261016_relic_mechanics_phase1_final_v3/` with the config snapshot, summary, 88 battle rows, trigger lifecycle, event logs, damage traces, attribution ledgers, manifest, and source hashes. Config SHA-256: `79427689229031d8609e0292e09fd3e7c54144e90b42ca1ef53f1bdb73122262`. See the [phase 1 report](../../docs/combat_relic_mechanics_v0_6_b_phase1.md) for per-variant results, uncertainty, tests, and remaining decisions.
