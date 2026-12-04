"""Bounded offline Combat acceptance using the existing pytest/Playwright tests.

No production app or model is started. Browser mode requires a frontend on 3000;
its API requests are routed to TestClient, FakeProvider and temporary SQLite.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = [
    "tests/test_combat_designer_v2.py",
    "tests/test_combat_optional_r.py",
    "tests/test_combat_skillkit_compact_generation.py",
    "tests/test_combat_mechanism_integrity.py",
    "tests/test_combat_phase3_closure.py",
    "tests/test_combat_ci_isolation.py",
    "tests/test_combat_authoring_draft_recovery.py",
    "tests/test_combat_skillkit_generation_runs.py",
    "tests/test_combat_numeric_target_closure.py",
    "tests/test_combat_skillkit_stage_b_normalization.py",

    "tests/test_combat_mechanic_interpreter.py",
    "tests/test_combat_optional_r_mechanics.py::test_typed_intent_resolves_resource_and_state_ids_in_separate_namespaces",
    "tests/test_combat_optional_r_mechanics.py::test_stage_b_reactive_damage_uses_the_same_compiler_and_generic_runtime",
    "tests/test_combat_stage_b_mechanic_contract.py::test_shared_contract_prompt_schema_and_full_compiler_agree",
    "tests/test_combat_stage_b_mechanic_contract.py::test_legal_state_chain_compiles_and_runtime_only_damages_after_consumption",
    "tests/test_combat_stage_b_mechanic_contract.py::test_saved_synthetic_responses_locate_all_nine_errors_without_writes",
    "tests/test_combat_optional_r_mechanics.py::test_saved_synthetic_reactive_damage_sources_compile_without_typed_source_skill_actions",
    "tests/test_combat_optional_r_mechanics.py::test_saved_synthetic_r_failure_identifies_state_lifecycle_failure_without_writes",
    "tests/test_combat_mechanic_decisions.py::test_decisions_apply_independently_revalidate_free_and_preserve_the_33_entry_audit",
    "tests/test_combat_mechanic_decisions.py::test_manual_wording_rejection_and_conflicts_do_not_accept_other_policies",


    "tests/test_combat_numeric_references.py::test_new_parameter_identity_is_independent_of_exact_mechanism_target",
    "tests/test_combat_numeric_references.py::test_unknown_or_mistyped_targets_are_rejected",
    "tests/test_combat_authoring_names.py::test_name_group_supports_partial_acceptance_and_stale_revision_protection",
    "tests/test_combat_authoring_names.py::test_constellation_group_keep_current_and_reject_leave_draft_untouched",
    "tests/test_combat_numeric_blockers.py::test_numeric_issue_repair_reuses_exact_value_from_saved_pending_proposal",
    "tests/test_combat_numeric_blockers.py::test_known_design_gap_does_not_trigger_another_model_call_and_can_be_rejected",
]
BROWSER = [
    "tests/test_combat_v6_authoring_browser.py",
    "tests/test_combat_v6_acceptance_browser.py::test_partial_acceptance_is_locked_and_restored_after_reload",
    "tests/test_combat_optional_r_browser.py::test_mode_conditioned_r_damage_repairs_reviews_saves_and_runs_on_original_port",
    "tests/test_combat_optional_r_browser.py::test_real_clicks_through_fake_provider_and_revisioned_storage",
    "tests/test_combat_phase3_closure.py::test_complete_authoring_to_runtime_writeback_by_real_browser_clicks",
    "tests/test_combat_mechanic_decisions.py::test_decisions_are_reviewed_by_real_clicks_without_accepting_the_whole_numeric_proposal",
    "tests/test_combat_numeric_blockers.py::test_group_numeric_issue_requires_action_choice_then_reuses_pending_value_in_original_browser",
    "tests/test_combat_numeric_blockers.py::test_partial_failure_is_visible_editable_revalidated_and_accepted_in_browser",
    "tests/test_combat_designer_v2.py::test_authoring_finalization_and_runtime_status_are_distinct_in_browser",
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("backend", "browser"))
    args = parser.parse_args()
    environment = os.environ.copy()
    environment.update(COMBAT_CI="1", NPC_RUN_LIVE_SMOKE="0")
    for key in ("NPC_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        environment.pop(key, None)
    environment.pop("ALONG_STREET_DATA_ROOT", None)
    if args.mode == "browser":
        environment["COMBAT_NUMERIC_BROWSER_ACCEPTANCE"] = "1"
        environment["COMBAT_MECHANIC_DECISION_BROWSER"] = "1"
        environment["COMBAT_AUTHORING_PHASE3_BROWSER"] = "1"
        environment["COMBAT_PHASE3_CLOSURE_BROWSER"] = "1"
        environment["COMBAT_PHASE6_FINAL_BROWSER"] = "1"
        environment["COMBAT_R_BROWSER_ACCEPTANCE"] = "1"
    selected = BROWSER if args.mode == "browser" else BACKEND
    marker = "not private_canon" if args.mode == "browser" else "not private_canon and not combat_browser"
    # Also isolate collection-time defaults, before pytest fixtures are active.
    with tempfile.TemporaryDirectory(prefix="combat-ci-") as scratch:
        environment["GAME_AI_AGENT_DB_PATH"] = str(Path(scratch) / "studio.db")
        return subprocess.call(
            [sys.executable, "-m", "pytest", "-q", "--tb=short", "-m", marker, *selected],
            cwd=ROOT, env=environment,
        )


if __name__ == "__main__":
    raise SystemExit(main())
