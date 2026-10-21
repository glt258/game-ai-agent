---
type: experiment
title: Combat relic mechanics V0.6-B Phase 2
description: Paired battle evidence for Second Voice team assists, Crack Survey timelines, static weapon integration, and tactical play.
status: candidate
confidence: medium
created: 2026-10-17
updated: 2026-10-17
tags: [combat, experiment, relics, mechanics, strategy]
related: ["[[experiments\\combat-relic-mechanics-v0.6-b-phase1]]", "[[experiments\\combat-relic-system-v0.6-a]]"]
sources: ["docs/combat_relic_mechanics_v0_6_b_phase2.md", "experiments/combat_balance_sim/v0_6_b/phase2/runner.py", "experiments/combat_balance_sim/configs/v0_6_b_phase2.yaml"]
---

# Combat relic mechanics V0.6-B Phase 2

The isolated Phase 2 runtime defaults Second Voice to `team_next_assist`, retains `wearer_next_assist` as a comparison, and applies deterministic FIFO selection across wearers. Across eight multi-owner battles, 16 ensembles were triggered, 14 were consumed, and two expired; duplicate consumption, FIFO mismatches, and shared cooldown state were not observed. A wearer without assist capability received no 2-piece contribution, while the same non-coordinator could still receive a 4-piece team-assist contribution.

The Phase 1 final-v3 timeline was aligned by event-source signatures. In all eight paired seeds, Crack Survey's first divergence was a larger stagger event at 3.7 seconds; the first break moved earlier by 1.266667 seconds and the first follow-up by 1.133334 seconds. Later enemy and player timing changed. The full-set paired effective-DPS difference was -82.98 points/s with a 95% bootstrap interval of [-183.48, 7.16], so the aggregate cause remains inconclusive. The 3/6/9-second follow-up trials all consumed within 1.033333 seconds and do not distinguish the windows.

The static test weapon (base attack, crit-rate secondary stat, and normal-only additive modifier) coexisted with Instant Negative in actual battles and retained separate source attribution. Dynamic weapon passives were not tested. State-aware policies changed legal actions and increased the target mechanic's consumption for all three sets; Second Voice remained at 0/8 wins in its deliberately high-HP strategy scene.

The 168-battle pilot used eight paired seeds per variant. Input source hashes and the config snapshot verified; event attribution matched and no system limit was hit. Results are mechanism evidence only, not official balance or equipment values. See the [phase 2 report](../../docs/combat_relic_mechanics_v0_6_b_phase2.md) for the detailed results, confidence intervals, test record, and review questions. Reproducible outputs are in `artifacts/combat_sim_v0_6_b/phase2/run_20261017_relic_integration_strategy_pilot_v3/`.
