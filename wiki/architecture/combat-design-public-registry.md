---
type: architecture
title: Public Synthetic Combat Registry
description: Package-safe Combat Guide data and strict private Registry selection.
status: current
confidence: high
created: 2026-12-04
updated: 2026-12-04
tags: [combat-design, registry, public-demo, data-boundary]
related: ["[[architecture/combat-design-registry]]", "[[00-overview]]"]
sources: ["../../src/combat_semantics/design_catalog.py", "../../src/web/services/combat_design_guide.py", "../../src/along_street_resources/public/combat_design/combat_design_public_v1.yaml", "../../docs/combat_design_public_registry.md"]
---

# Boundary

The public Guide reads `along_street_resources/public/combat_design/combat_design_public_v1.yaml` through package resources. The file contains the stable attribute, archetype and skill-slot identifiers needed by the existing catalog contract, plus synthetic display examples. It contains no character combat references and cannot write to Canon, Runtime or persistence.

The formal local Registry remains `data/combat_design/combat_design_v1.yaml` under the selected data root. It is not package data. In a source checkout it is used when present; `ALONG_STREET_DATA_ROOT` explicitly selects a complete external root and requires the private Registry file. An explicit private selection that is missing or invalid fails closed. It never silently falls back to public examples.

With no private override or local formal file, a clean checkout and installed distribution use the bundled synthetic Registry. The package excludes the private Registry path even when that untracked file exists in a developer checkout. See [the configuration and installation contract](../../docs/combat_design_public_registry.md).
