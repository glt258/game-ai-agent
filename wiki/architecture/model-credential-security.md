---
type: architecture
title: Local Model Credential Security
description: Provider credential origin binding and local Studio request protection.
status: current
confidence: high
created: 2026-12-02
updated: 2026-12-02
tags: [security, model-provider, local-studio]
related: ["[[00-overview]]", "../../docs/w5_s1_production_live_provider_contract.md"]
sources: ["src/web/services/llm_provider_settings.py", "src/web/local_access.py", "src/web/routes/llm_provider_settings.py", "src/web/routes/characters.py", "src/web/routes/combat_designer.py", "src/web/routes/live_acceptance.py"]
---

# Local Model Credential Security

## Credential binding

- A saved key is protected by the current Windows user's DPAPI store. Its encrypted payload also contains the Provider ID and normalized target Origin; loading verifies both values before returning the key.
- Origin binding uses scheme, normalized host, and effective port. Hostname case and default ports normalize to the same Origin. Base URL paths are outside the Origin, so a path change on the same Origin can reuse a key; a scheme, host, port, or Provider change cannot.
- Changing a same-Provider saved route to another Origin without a replacement key fails with a user-visible re-entry message. Switching Provider never transfers the saved key. Connection tests use the same checks as live calls. A key typed for a one-off test is used only for that request and is not saved.
- Version 1 settings remain readable, but their key is treated as unbound because its original target cannot be proven. The key is not decrypted or sent; the user must re-enter it to bind it safely.
- Provider-specific `OPENAI_API_KEY` and `DEEPSEEK_API_KEY` values may be used only at the matching provider's registered default Origin unless an explicit environment route binds them elsewhere. The generic `NPC_LLM_API_KEY` is used only when the environment route matches the requested Provider and Origin.

## Request boundaries

- Provider settings reads, writes, key deletion, and connection tests require a loopback client and an accepted local Host. State-changing settings requests also require a local browser Origin.
- Character generation, Combat Designer, and opt-in Live Acceptance routes use loopback and Host checks. A supplied Origin must also be local. JSON request bodies plus the configured CORS preflight boundary protect browser state changes.
- Host and Origin are checked independently: Host protects against DNS rebinding; Origin protects browser request source. Only the explicitly listed loopback Next.js Studio proxy (`127.0.0.1`, `::1`) may supply a forwarded Host, and that value must also pass the local Host allowlist. Remote or LAN proxy addresses are not trusted.
- The connection-test HTTP client and production OpenAI-compatible client do not follow redirects. Cross-Origin redirect responses therefore cannot cause a second authenticated request.
- Provider errors and diagnostic responses expose fixed safe messages and metadata, not API keys, Authorization headers, or upstream response bodies.

Security regressions use synthetic keys and mocked HTTP transports. They do not contact a real model service.
