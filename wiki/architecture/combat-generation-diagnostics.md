---
type: architecture
title: Combat Generation Failure Diagnostics
description: Pure failure-category and validated field-path projections for Combat SkillKit generation responses.
status: current
confidence: high
created: 2026-12-02
updated: 2026-12-02
tags: [combat-design, generation-run, diagnostics]
related: ["[[combat-skillkit-designer-v2]]"]
sources: ["../../src/web/services/combat_generation_diagnostics.py", "../../src/web/services/combat_designer.py", "../../tests/test_combat_generation_diagnostics.py"]
---

# Boundary

`combat_generation_diagnostics.py` owns the pure mapping from persisted failure codes and validated field paths to bounded user-facing categories and labels. It uses only the standard library and does not load or mutate Generation Runs, Drafts, Providers, or persistence state.

`CombatSkillKitDesignerApplication` remains responsible for reading Run evidence, applying the existing safe-error projection, assembling the Generation Run response, and scheduling work. The dependency points one way from the application service to the diagnostics module. The response schema and persisted Run/Draft formats are unchanged.

Direct unit tests cover safe path filtering, category mapping, and labels without constructing the application service. Existing Generation Run response tests cover how those projections appear in the public DTO.
