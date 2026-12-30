"""Bounded offline Combat acceptance using isolated pytest/Playwright services."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
BACKEND = [
    "tests/test_combat_character_context.py::test_combat_roster_api_reads_registry_once_for_many_characters",
    "tests/test_combat_designer_v2.py",
    "tests/test_combat_optional_r.py",
    "tests/test_combat_skillkit_compact_generation.py",
    "tests/test_combat_mechanism_integrity.py",
    "tests/test_combat_phase3_closure.py",
    "tests/test_combat_ci_isolation.py",
    "tests/test_combat_authoring_draft_recovery.py",
    "tests/test_combat_typed_mechanic_persistence.py",
    "tests/test_combat_numeric_target_closure.py",
    "tests/test_combat_skillkit_generic_mechanics.py::test_stage_b_schema_advertises_generic_ir_and_reads_legacy_payloads",
    "tests/test_combat_skillkit_generic_mechanics.py::test_generic_stage_b_numeric_targets_compile_into_kit_v2_and_web_trace",
    "tests/test_combat_mechanic_interpreter.py",
    "tests/test_phase6_runtime_mechanic_closure.py",
    "tests/test_phase6_final_runtime_closure.py::test_fake_provider_creates_authoring_draft_from_typed_intent_without_seeded_program",
    "tests/test_combat_shared_feature_operation_evidence.py",
    "tests/test_combat_record_only_effect_coverage.py",
    "tests/test_combat_designer_staged_generation.py::test_numeric_stage_reports_growth_anchor_expected_and_actual_type_without_values",
    "tests/test_combat_designer_staged_generation.py::test_legacy_growth_anchor_value_errors_have_safe_rule_mapping",
    "tests/test_combat_stage_c_manual_repair.py::test_missing_stage_c_value_can_be_filled_and_compiled_offline",
    "tests/test_combat_optional_r_mechanics.py::test_typed_intent_resolves_resource_and_state_ids_in_separate_namespaces",
    "tests/test_combat_optional_r_mechanics.py::test_stage_b_reactive_damage_uses_the_same_compiler_and_generic_runtime",
    "tests/test_combat_stage_b_mechanic_contract.py::test_shared_contract_prompt_schema_and_full_compiler_agree",
    "tests/test_combat_stage_b_mechanic_contract.py::test_legal_state_chain_compiles_and_runtime_only_damages_after_consumption",
    "tests/test_combat_stage_b_mechanic_contract.py::test_saved_synthetic_responses_locate_all_nine_errors_without_writes",
    "tests/test_combat_optional_r_mechanics.py::test_saved_synthetic_reactive_damage_sources_compile_without_typed_source_skill_actions",
    "tests/test_combat_optional_r_mechanics.py::test_saved_synthetic_r_failure_identifies_state_lifecycle_failure_without_writes",
    "tests/test_combat_mechanic_decisions.py::test_decisions_apply_independently_revalidate_free_and_preserve_the_33_entry_audit",
    "tests/test_combat_mechanic_decisions.py::test_manual_wording_rejection_and_conflicts_do_not_accept_other_policies",
    "tests/test_combat_skillkit_generation_runs.py::test_generation_stages_and_audits_survive_database_reopen",
    "tests/test_combat_skillkit_generation_runs.py::test_success_transition_cannot_overwrite_a_concurrent_cancel_request",
    "tests/test_combat_numeric_references.py::test_new_parameter_identity_is_independent_of_exact_mechanism_target",
    "tests/test_combat_numeric_references.py::test_unknown_or_mistyped_targets_are_rejected",
    "tests/test_combat_authoring_names.py::test_name_group_supports_partial_acceptance_and_stale_revision_protection",
    "tests/test_combat_authoring_names.py::test_constellation_group_keep_current_and_reject_leave_draft_untouched",
    "tests/test_combat_numeric_blockers.py::test_numeric_issue_repair_reuses_exact_value_from_saved_pending_proposal",
    "tests/test_combat_numeric_blockers.py::test_known_design_gap_does_not_trigger_another_model_call_and_can_be_rejected",
]
BROWSER = [
    "tests/test_combat_v6_acceptance_browser.py::test_partial_acceptance_is_locked_and_restored_after_reload",
    "tests/test_combat_v6_authoring_browser.py::test_v6_candidate_revision_and_typed_review_by_browser",
    "tests/test_combat_optional_r_browser.py::test_mode_conditioned_r_damage_repairs_reviews_saves_and_runs_on_original_port",
    "tests/test_combat_optional_r_browser.py::test_real_clicks_through_fake_provider_and_revisioned_storage",
    "tests/test_combat_character_context.py::test_studio_to_skills_keeps_explicit_role_and_preserves_existing_drafts",
    "tests/test_combat_phase3_closure.py::test_complete_authoring_to_runtime_writeback_by_real_browser_clicks",
    "tests/test_combat_phase3_closure.py::test_design_check_preview_is_read_only_and_repairs_the_selected_skill_by_real_clicks",
    "tests/test_combat_mechanic_decisions.py::test_decisions_are_reviewed_by_real_clicks_without_accepting_the_whole_numeric_proposal",
    "tests/test_combat_numeric_blockers.py::test_group_numeric_issue_requires_action_choice_then_reuses_pending_value_in_original_browser",
    "tests/test_combat_numeric_blockers.py::test_partial_failure_is_visible_editable_revalidated_and_accepted_in_browser",
    "tests/test_combat_designer_v2.py::test_authoring_finalization_and_runtime_status_are_distinct_in_browser",
    "tests/test_phase6_final_runtime_closure.py::test_growth_anchor_diagnostic_opens_exact_stage_c_field_and_revalidates_by_click",
    "tests/test_phase6_final_runtime_closure.py::test_normal_typed_web_creation_verifies_and_writes_back_to_synthetic_canon",
]

E2E_FRONTEND_URL = "http://127.0.0.1:3100"
E2E_BACKEND_URL = "http://127.0.0.1:18501"


def _assert_port_free(port: int) -> None:
    """Fail before startup if an isolated E2E port belongs to another process."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as error:
            raise RuntimeError(f"Isolated E2E port {port} is already occupied; no existing process was stopped.") from error


def _wait_for_url(process: subprocess.Popen[str], url: str, timeout: float, label: str, log_path: Path) -> None:
    deadline = time.monotonic() + timeout
    last_error = "no response"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Isolated {label} exited with {process.returncode}; log: {log_path}")
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if 200 <= response.status < 400:
                    return
                last_error = f"HTTP {response.status}"
        except urllib.error.HTTPError as error:
            last_error = f"HTTP {error.code}"
        except (OSError, urllib.error.URLError) as error:
            last_error = str(error)
        time.sleep(0.2)
    raise RuntimeError(f"Isolated {label} did not become ready at {url}: {last_error}; log: {log_path}")


def _start_owned_server(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    log_path: Path,
    url: str,
    label: str,
    timeout: float,
) -> subprocess.Popen[str]:
    creation_flags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) if os.name == "nt" else 0
    with log_path.open("w", encoding="utf-8", newline="\n") as log_stream:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=environment,
            stdout=log_stream,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            creationflags=creation_flags,
            start_new_session=os.name != "nt",
        )
    try:
        _wait_for_url(process, url, timeout, label, log_path)
    except BaseException:
        _stop_owned_server(process, label)
        raise
    return process


def _stop_owned_server(process: subprocess.Popen[str], label: str) -> None:
    """Stop only a server process tree created by this acceptance run."""

    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            process.send_signal(int(getattr(signal, "CTRL_BREAK_EVENT")))
        else:
            process.send_signal(signal.SIGINT)
    except OSError as error:
        raise RuntimeError(f"Could not request shutdown of isolated {label} PID {process.pid}: {error}") from error
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            taskkill = shutil.which("taskkill.exe") or shutil.which("taskkill")
            if taskkill is None:
                raise RuntimeError(f"Isolated {label} PID {process.pid} did not stop; taskkill.exe is unavailable.")
            result = subprocess.run(
                [taskkill, "/PID", str(process.pid), "/T", "/F"],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode != 0 and process.poll() is None:
                raise RuntimeError(f"Could not stop isolated {label} process tree PID {process.pid}: {result.stderr.strip()}")
        else:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("backend", "browser"))
    args = parser.parse_args()
    environment = os.environ.copy()
    environment.update(COMBAT_CI="1", NPC_RUN_LIVE_SMOKE="0")
    existing_pythonpath = environment.get("PYTHONPATH")
    pythonpath_entries = [
        str(ROOT),
        *(existing_pythonpath.split(os.pathsep) if existing_pythonpath else []),
    ]
    environment["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(pythonpath_entries))
    for key in ("NPC_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        environment.pop(key, None)
    environment.pop("ALONG_STREET_DATA_ROOT", None)
    if args.mode == "browser":
        environment["WEB_CONTEXT_BROWSER"] = "1"
        environment["COMBAT_NUMERIC_BROWSER_ACCEPTANCE"] = "1"
        environment["COMBAT_MECHANIC_DECISION_BROWSER"] = "1"
        environment["COMBAT_AUTHORING_PHASE3_BROWSER"] = "1"
        environment["COMBAT_PHASE3_CLOSURE_BROWSER"] = "1"
        environment["COMBAT_PHASE6_FINAL_BROWSER"] = "1"
        environment["COMBAT_R_BROWSER_ACCEPTANCE"] = "1"
        environment["COMBAT_BROWSER_BASE_URL"] = E2E_FRONTEND_URL
        environment["FAKE_API_BASE"] = E2E_BACKEND_URL
        environment["BACKEND_API_URL"] = E2E_BACKEND_URL
        environment["NEXT_TELEMETRY_DISABLED"] = "1"
    selected = BROWSER if args.mode == "browser" else BACKEND
    marker = "not private_canon" if args.mode == "browser" else "not private_canon and not combat_browser"
    # Also isolate collection-time defaults, before pytest fixtures are active.
    with tempfile.TemporaryDirectory(prefix="combat-ci-") as scratch:
        environment["GAME_AI_AGENT_DB_PATH"] = str(Path(scratch) / "studio.db")
        test_command = [sys.executable, "-m", "pytest", "-q", "--tb=short", "-m", marker, *selected]
        if args.mode != "browser":
            return subprocess.call(test_command, cwd=ROOT, env=environment)

        _assert_port_free(18501)
        _assert_port_free(3100)
        api_log = Path(scratch) / "fake-api.log"
        frontend_log = Path(scratch) / "frontend.log"
        next_output_root = ROOT / "web" / ".next"
        next_output_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".combat-browser-e2e-", dir=next_output_root) as next_output:
            environment["NEXT_E2E_OUTPUT_PARENT"] = next_output
            api_process = None
            frontend_process = None
            try:
                api_process = _start_owned_server(
                    [sys.executable, str(ROOT / "tests" / "combat_authoring_fake_server.py")],
                    cwd=ROOT,
                    environment=environment,
                    log_path=api_log,
                    url=f"{E2E_BACKEND_URL}/api/system/health",
                    label="Fake API",
                    timeout=30,
                )
                frontend_process = _start_owned_server(
                    [shutil.which("node") or "node", str(ROOT / "scripts" / "ci" / "e2e_next_server.cjs")],
                    cwd=ROOT,
                    environment=environment,
                    log_path=frontend_log,
                    url=f"{E2E_FRONTEND_URL}/studio",
                    label="frontend",
                    timeout=120,
                )
                _wait_for_url(
                    frontend_process,
                    f"{E2E_FRONTEND_URL}/api/system/health",
                    15,
                    "frontend-to-Fake-API proxy",
                    frontend_log,
                )
                print(f"Browser acceptance isolated at {E2E_FRONTEND_URL}; API={E2E_BACKEND_URL}")
                return subprocess.call(test_command, cwd=ROOT, env=environment)
            finally:
                if frontend_process is not None:
                    _stop_owned_server(frontend_process, "frontend")
                if api_process is not None:
                    _stop_owned_server(api_process, "Fake API")


if __name__ == "__main__":
    raise SystemExit(main())
