---
type: architecture
title: Knowledge and Agent Memory
description: Current KnowledgeResolver behavior and the boundary around future memory research.
status: current
confidence: high
created: 2026-09-14
updated: 2026-09-14
tags: [knowledge, memory, npc]
related: ["[[00-overview]]", "[[decisions/canon-authority]]"]
sources: ["src/knowledge/resolver.py", "tests/test_knowledge_resolver.py", "README.md"]
---

# Current implementation

KnowledgeResolver uses Canon identity, knowledge rules, and explicit runtime context. It validates registries and scopes, evaluates conditions, emits a traceable KnowledgeDecision, and denies when no rule fully matches.

An Event Store → structured world/entity state → synthesized narrative memory → NPC reasoning pipeline is a research hypothesis, not confirmed current architecture. The README explicitly says broad memory/planning and multi-agent orchestration are not implemented claims.
