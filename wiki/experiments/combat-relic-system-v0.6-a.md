---
type: experiment
title: Combat relic system V0.6-A
description: Six-slot relic schema, deterministic substat upgrades, and real combat settlement validation.
status: candidate
confidence: medium
created: 2026-10-16
updated: 2026-10-16
tags: [combat, experiment, relics, equipment]
related: ["[[experiments\\combat-equipment-foundation-v0.5]]"]
sources: ["docs/combat_relic_system_v0_6_a.md", "experiments/combat_balance_sim/v0_6_a/relics.py", "experiments/combat_balance_sim/configs/v0_6_a_relic_foundation.yaml"]
---

# Combat relic system V0.6-A

The current experiment uses six fixed slots and permits 2+2+2, 4+2, or six same-set pieces. A set activates only its 2-piece and 4-piece effects. The 6-piece effect is not available.

Each relic has exactly four distinct, fixed substats. Its experimental +3/+6/+9/+12/+15 upgrade schedule cycles through the existing substats in declared order. The values remain candidates; the schedule does not freeze a 2.25 growth multiplier.

The isolated adapter reuses V0.4 StatCatalog, StatModifier, ModifierRuntime, damage events, and V0.5 set-effect validation. A paired eight-seed pilot exercised six equipped relics and confirmed player DEF changes real enemy-hit damage under the calibrated `R=1800` scale. The pilot hit the enemy HP cap in all battles, so it does not establish an output budget or formal balance result.

See the [V0.6-A relic system report](../../docs/combat_relic_system_v0_6_a.md) for the config hashes, uncertainty, boundary tests, and open review decisions.
