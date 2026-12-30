# v0.9.0 — Studio Authoring Workbench, Creative-Direct Combat Generation & Story Workshop

`v0.9.0` releases the updated local Studio authoring platform and backend
workflows across Combat Designer, Character Generation V2, Story Workshop, and
the Global Generation Task Center, while preserving strict Canon/Runtime
verification boundaries and keeping private world/canon data isolated from the
public repository.

## Highlights

- **Combat Designer — Creative-Direct (`authoring_direct`) From-Zero Workflow**:
  - Two-stage from-zero creative generation pipeline (`combat_authoring_creative_kit_v1`
    for core gameplay, 6-slot skills, and C1–C6 constellations;
    `combat_authoring_creative_numeric_v1` for V1.1 1–15 numeric scaling tables
    with deterministic `1.06^(Lv-1)` curve expansion and fixed C3 `+3` level rule).
  - Dedicated `CREATIVE_ONLY` authoring track with explicit human review
    (`AuthoringDirectReviewPanel`), editable drafts, creative finalization, and
    one-click publish of `combat.creative_design` to Canon—while keeping
    `combat.skillkit_v2` Runtime compilation and verification gates strictly
    fail-closed (`HTTP 422 COMBAT_AUTHORING_CREATIVE_ONLY_NOT_COMPILABLE`).
  - Streamlined one-click finalize-and-publish flows from Overview, Review, and
    Creative-Direct Review panels, alongside advanced V6 Typed Runtime DSL and
    Design-First Markdown modes.
- **Combat Designer UX, Diagnostics & Review Hardening**:
  - Improved numeric review tables, deterministic gap quick-fixes, single-skill
    revision/repair, stale/zombie proposal suppression, and accurate
    `linked_generation_run` proposal projections on draft reload.
  - Registered `authoring_direct` contracts in `LiveLLMAdapter` with JSON Schema
    guidance in `JSON_OBJECT` mode, expanded stage character/token budgets, and
    structured repair feedback payload passthrough.
- **Studio Task Center, Character Workbench & Story Designer**:
  - Global Generation Task Center tracking long-running generation runs across
    workspaces with recovery and lifecycle controls.
  - Character Generation V2 semantic intent resolution, naming craft
    diagnostics, and taste guard improvements.
  - Story Workshop & Story Drafts API (`src/story_generation`,
    `web/features/story-designer`, `web/app/stories`) for structured narrative
    drafting and persistence.
  - Unified Studio navigation, saved works filtering, and PDF export
    improvements.

## Public / Private Boundary

This release contains Studio application code, domain/IR contracts, tests, and
engineering tooling only. Private world lore, character canon records, and
private combat design registries remain strictly out of scope of the public
repository and are managed separately in the private data repository.

## Validation

- Verified offline inside a clean `release/v0.9.0` worktree branched from
  `origin/main` with zero private data files added or modified.
- Backend pytest regression suite, knowledge graph integrity tests, Canon data
  validation (`scripts/validate_data.py`), frontend TypeScript type-check
  (`tsc --noEmit`), and frontend unit tests (`npm --prefix web test`) verified
  passing prior to tagging.
