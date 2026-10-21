---
type: decision
title: Canon Is Read-Only Evidence, Not LLM Output
description: LLMs may propose content but do not directly mutate Canon.
status: current
confidence: high
created: 2026-09-14
updated: 2026-09-14
tags: [decision, canon, human-authority]
related: ["[[00-overview]]", "[[architecture/knowledge-and-memory]]"]
sources: ["README.md", "docs/canon_checker_v0.1.md", "src/agents/canon_checker.py"]
---

# Decision

An LLM may propose character or story material, but Canon changes require grounded evidence, deterministic validation, and Human approval. This prevents model memory from becoming world truth and preserves a clear proposal → evidence → validation → authority boundary.

Automatic Canon mutation would require a new explicit contract; it must not appear as a side effect of a prompt or repair loop.
