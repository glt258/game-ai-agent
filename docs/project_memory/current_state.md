# Current State

- Branch: `main`
- Git baseline HEAD before ALONG_STREET_PROJECT_PERSISTENCE_SYNC: `6c017b4a4129ce2af82764e3a825e6f6aed4779f`
- Release tag: `v0.8`
- Working tree at task start: `dirty` (1736 pre-existing changed/untracked paths captured)
- Graph snapshot kind: `reviewed_working_tree`, based on `d1e511ebe82684867c3beff9ccc6bd1c36bbbbf6`; stale relative to the Git baseline above
- Release equivalent: `false`
- Engineering Knowledge Layer: `engineering-knowledge-layer/0.1`

Stable/frozen systems include Character Generation, CanonChecker, the bounded repair loop, canonical combat-role semantics, Semantic Skill IR → compiler → canonical SkillKit, the provider boundary and the frozen Reference Corpus boundary.

The Along Street combat-planning domain has a separate partial V1.0 registry at src/along_street_resources/data/combat_design/combat_design_v1.yaml. It confirms the six attribute and six archetype labels/IDs plus five skill-slot distinctions, while keeping reaction concepts and historical class mechanisms experimental; the confirmed reaction list remains empty. The six archetype records preserve V0.3 mechanisms, C3 skill coverage, and the unapproved five-slot matrix. User-provided V1.0, V1.1, V1.2, and V1.3 material remains DESIGN_PROPOSAL / PENDING_HUMAN_REVIEW. V1.2 contains twelve anonymous prototypes and sixty candidate skills; V1.3 revises their action, qualification, interruption, Support ownership and combat-loop boundaries while preserving all prior versions. Neither assigns formal character SkillKits, approves reactions or values, nor enables Runtime. Compact searchable references remain nested in the six existing archetype records. skill-slot-contract-v1 keeps C0–C1.4b Runtime evidence experimental. No formal per-character battle SkillKit approval was found. The protagonist's confirmed 定式 growth rules do not define a battle skill slot. CombatDesignCatalog and agents.CombatDesignToolbox provide deterministic, opt-in read-only retrieval; production generation routes remain unchanged. See docs/along_street_combat_design_v1.0.md, docs/along_street_combat_full_design_v1_2.md, and docs/along_street_combat_full_design_v1_3.md.

CharacterDraft and original character records have no structured `age`, `age_range`, or `age_band` fields. `legal_age_status` remains `minor`, `adult`, or `unknown`; `unknown` is not adult. Exact age, lifespan, or birth-time details belong in narrative fields only when a specific character story requires them.

The current authoritative production route is `opencode_go` with model
`deepseek-v4.1-flash` for Character and Skill operations. Earlier
`deepseek-v4-flash` runs remain historical evidence and are not current live
acceptance configuration.

Web and W4 CharacterKit are experimental working-tree architecture. They are not represented as released v0.8 architecture.

The W4-S5D unified CLI, runtime diagnostics and source-checkout Studio startup
orchestration are experimental working-tree components. The wheel exposes the
core runtime and Doctor; the Next.js Studio remains outside the wheel.

`src/knowledge/` is game runtime knowledge and knowledge-access code. Top-level `knowledge/` is the repository-local Engineering Knowledge Layer.

Live Web executions use a single process-local 90-second monotonic deadline
owned by `LiveJobRegistry`; the deadline starts at job registration and is
shared by queued work, provider retries, action rounds, finalization, and
evaluation. Timeout terminals freeze only finite progress metadata and retain
physical worker accounting until settlement. Browser polling remains a 120
second client horizon and is distinct from provider attempts.

W5-S1E-F13 adds bounded latency attribution to the same ephemeral progress
surface: queue wait, phase durations, logical invocation and provider-attempt
starts, final-provider start offset, and remaining budget are measured with
the operation's monotonic clock and frozen at terminal timeout. Historical F12
fine-grained phase timing is unavailable; the confirmed blocker remains
`FINAL_PROVIDER_COMPLETION_WITHIN_CANONICAL_DEADLINE`.

The 2026-10-19 working-tree Canon recovery restores RULE-025–RULE-045,
AUTHORING-GUIDELINE-001, Association V2.4, Niqiao's eight public divisions,
and access-controlled Lore. Character Generation V2 now receives the guideline
from the read-only World Rules projection as a separate system-prompt section;
it is not B1B evidence or field authority, and CanonChecker continues to enforce
hard rules. Lore IDs 034–036 remain the current university records; restored
Lore 039–047 retain their source IDs. The active Faction registry contains
faction_001–faction_009: Association, Linzhou University, Hengxin Insurance,
Niqiao Media, Public Safety Liaison System, Nanzhan Life Cooperative, City
Associate Office, Linzhou Municipal Emergency Management Bureau, and Hengxin
Holdings Group. The 2026-10-20 Canon recovery resolves the earlier
faction_007–009 migration dependencies.

`player_defined_protagonist` is the independent player identity, separate from
the 13 ordinary pullable Character records. `story_zero_exit_prologue_001`
remains a five-node linear Story. Its synchronized terminal state is
`node_office_onboarding` at Tang Qi's doorway welcome; it no longer sets
`office_formal_onboarding_complete`. Formal office onboarding belongs to a
later task whose Story ID is not registered. The protagonist name is entered
at the Association referral-letter signature and stored on the same player
identity record; StoryState does not store player identity. The dated
2026-10-20 recovered setting set is a pre-sync historical snapshot and does not
control the current prologue ending. Specific disaster scene details, clue
content, referral-letter signatory authority, and dialogue remain
`DESIGN_PROPOSAL / PENDING_HUMAN_REVIEW`. No weapon, combat role, attribute, or
character skill is assigned; those fields remain `PENDING_DESIGN`.

The DeepSeek project-wide audit is archived at
`docs/audits/along_street_deepseek_project_audit_main-6c017b4.txt`, with
provenance and follow-up status in
`docs/audits/along_street_deepseek_project_audit_main-6c017b4.archive.md`.
It is a historical snapshot of `main@6c017b4`, classified
`PROJECT_WIDE_AUDIT_PARTIAL` / `AUDIT_ONLY: YES`; do not use its findings as a
description of the current repository without rechecking the corresponding
sources.

Audit item A-01's formal Story structure sync was completed later in commit
`de7abf5a39cef2eeb683b501f04e3eba4e4ed4ba`: Story Canon, StoryDefinition,
StoryState documentation, and the protagonist profile now agree that the
prologue ends at Tang Qi's doorway welcome, with formal onboarding deferred.
The historical report remains unchanged. This records the later structural
sync only; detailed disaster/clue proposals remain pending, and other audit
items were not re-audited as part of the archive task.

## Source Precedence

When facts conflict, use this order:

1. Executable runtime source and canonical packaged data.
2. Deterministic tests protecting explicit contracts.
3. Explicit freeze, compatibility and contract documentation.
4. Current architecture documentation.
5. README, CONTEXT and status documentation.
6. Release, benchmark and historical reports.
7. Local artifacts, `local-audit` and transient evidence.

Git snapshot provenance is independent of this content precedence. A dirty working-tree source can describe the current working tree, but does not automatically describe the tagged `v0.8` release.
