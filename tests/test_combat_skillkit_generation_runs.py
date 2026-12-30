from __future__ import annotations

import sqlite3
from multiprocessing import get_context

import pytest

from persistence import PersistenceUnitOfWork
from persistence.errors import PersistenceWriteConflictError


def _attempt_stale_run_update_from_child(database_path, ready, continue_event, outcomes) -> None:
    with PersistenceUnitOfWork(database_path) as unit:
        record = unit.combat_skillkit_generation_runs.get("run-cross-process-cas")
    outcomes.put(("READ", record.revision))
    ready.set()
    if not continue_event.wait(timeout=5):
        outcomes.put(("TIMEOUT", record.revision))
        return

    try:
        with PersistenceUnitOfWork(database_path) as unit:
            unit.combat_skillkit_generation_runs.update(
                record.run_id,
                expected_revision=record.revision,
                status="RUNNING",
                error=None,
            )
    except PersistenceWriteConflictError:
        outcomes.put(("CAS_CONFLICT", record.revision))
    else:
        outcomes.put(("UNEXPECTED_UPDATE", record.revision))


def _create_run(unit: PersistenceUnitOfWork, run_id: str = "run-mahiru"):
    return unit.combat_skillkit_generation_runs.create(
        run_id,
        character_id="test_striker",
        source_fingerprint="fingerprint-v1",
        brief="合成突击手的凝霜主 C 技能设计 brief。",
        character_context={"summary": "已确认的本地 Canon 摘要。"},
        provider="deepseek",
        model="deepseek-flash",
        scope=["all"],
        base_kit={"character_id": "test_striker", "display_name": "合成突击手"},
    )


def test_generation_stages_and_audits_survive_database_reopen(tmp_path) -> None:
    database_path = tmp_path / "studio.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        record = _create_run(unit)
        statuses = dict(record.stage_status)
        statuses["core_concept"] = "SUCCEEDED"
        statuses["skill_mechanics"] = "RUNNING"
        record = unit.combat_skillkit_generation_runs.update(
            record.run_id,
            expected_revision=record.revision,
            status="RUNNING",
            current_stage="skill_mechanics",
            stage_status=statuses,
            core_proposal={"core_mechanic": "有状态生命周期的合成机制。"},
            skill_proposal={"skills": {"e": {"name": "冻结的阶段 B"}}},
            audits=[{
                "stage": "core_concept",
                "response_contract": "combat_skillkit_concept_ir_v1",
                "attempt_count": 1,
                "usage": {"input_tokens": 100, "output_tokens": 200, "total_tokens": 300},
            }],
        )

    with PersistenceUnitOfWork(database_path) as reopened:
        saved = reopened.combat_skillkit_generation_runs.get(record.run_id)

    assert saved.status == "RUNNING"
    assert saved.core_proposal == {"core_mechanic": "有状态生命周期的合成机制。"}
    assert saved.skill_proposal == {"skills": {"e": {"name": "冻结的阶段 B"}}}
    assert saved.audits[0]["usage"]["total_tokens"] == 300
    assert saved.brief == "合成突击手的凝霜主 C 技能设计 brief。"
    assert saved.character_context["summary"] == "已确认的本地 Canon 摘要。"


def test_legacy_run_can_snapshot_a_verified_growth_curve_without_replacing_stage_outputs(tmp_path) -> None:
    database_path = tmp_path / "studio.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        record = _create_run(unit, "run-growth-snapshot")
        record = unit.combat_skillkit_generation_runs.update(
            record.run_id,
            expected_revision=record.revision,
            status="FAILED",
            current_stage="numeric_constellations",
            stage_status={
                **record.stage_status,
                "core_concept": "SUCCEEDED",
                "skill_mechanics": "SUCCEEDED",
                "numeric_constellations": "FAILED",
            },
            core_proposal={"core_mechanic": {"name": "保留 A"}},
            skill_proposal={"skills": {"q": {"name": "保留 B"}}},
        )
        snapshot = {"curve_id": "canon_level_scale_v1", "factors": ["1"] * 15}
        updated = unit.combat_skillkit_generation_runs.update(
            record.run_id,
            expected_revision=record.revision,
            base_kit={**record.base_kit, "_numeric_growth_curve_snapshot": snapshot},
        )

    assert updated.base_kit["_numeric_growth_curve_snapshot"] == snapshot
    assert updated.core_proposal == {"core_mechanic": {"name": "保留 A"}}
    assert updated.skill_proposal == {"skills": {"q": {"name": "保留 B"}}}
    assert updated.resume_count == 0


def test_restart_marks_inflight_stage_unknown_without_dropping_stage_a(tmp_path) -> None:
    database_path = tmp_path / "studio.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        record = _create_run(unit)
        statuses = {**record.stage_status, "core_concept": "SUCCEEDED", "skill_mechanics": "RUNNING"}
        unit.combat_skillkit_generation_runs.update(
            record.run_id,
            expected_revision=record.revision,
            status="RUNNING",
            current_stage="skill_mechanics",
            stage_status=statuses,
            core_proposal={"core_mechanic": "已保存的阶段 A。"},
            skill_proposal={"skills": {"e": {"name": "已保存的阶段 B。"}}},
            audits=[{"stage": "core_concept", "usage": None}],
        )

    with PersistenceUnitOfWork(database_path) as unit:
        assert unit.combat_skillkit_generation_runs.mark_active_interrupted() == 1
        interrupted = unit.combat_skillkit_generation_runs.get("run-mahiru")

    assert interrupted.status == "INTERRUPTED_UNKNOWN"
    assert interrupted.stage_status["skill_mechanics"] == "INTERRUPTED_UNKNOWN"
    assert interrupted.core_proposal == {"core_mechanic": "已保存的阶段 A。"}
    assert interrupted.skill_proposal == {"skills": {"e": {"name": "已保存的阶段 B。"}}}
    assert interrupted.error["details"]["provider_call_status"] == "UNKNOWN"


def test_active_generation_is_unique_per_character(tmp_path) -> None:
    database_path = tmp_path / "studio.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        first = _create_run(unit)
        with pytest.raises(sqlite3.IntegrityError):
            _create_run(unit, "run-duplicate")
        unit.combat_skillkit_generation_runs.update(
            first.run_id,
            expected_revision=first.revision,
            status="FAILED",
            error={"code": "SAFE_TEST_FAILURE"},
        )
        next_run = _create_run(unit, "run-after-failure")

    assert next_run.status == "QUEUED"


def test_success_transition_cannot_overwrite_a_concurrent_cancel_request(tmp_path) -> None:
    database_path = tmp_path / "cancel-race.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        record = _create_run(unit, "run-cancel-race")
        repo = unit.combat_skillkit_generation_runs
        cancelled = repo.request_cancel(record.run_id)
        with pytest.raises(PersistenceWriteConflictError) as conflict:
            repo.update(
                record.run_id,
                expected_revision=record.revision,
                expected_cancel_requested=False,
                status="SUCCEEDED",
                current_stage="human_review",
            )
        current = repo.get(record.run_id)

    assert conflict.value.code == "PERSISTENCE_WRITE_CONFLICT"
    assert "changed during update" in str(conflict.value)
    assert cancelled.cancel_requested is True
    assert current.cancel_requested is True
    assert current.status == "QUEUED"


def test_generation_run_revision_cas_rejects_stale_writer_in_another_process(tmp_path) -> None:
    database_path = tmp_path / "cross-process-cas.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        record = _create_run(unit, "run-cross-process-cas")

    context = get_context("spawn")
    ready = context.Event()
    continue_event = context.Event()
    outcomes = context.Queue()
    process = context.Process(
        target=_attempt_stale_run_update_from_child,
        args=(database_path, ready, continue_event, outcomes),
    )
    process.start()
    try:
        assert ready.wait(timeout=10)
        child_read = outcomes.get(timeout=5)
        assert child_read == ("READ", record.revision)

        with PersistenceUnitOfWork(database_path) as unit:
            parent_update = unit.combat_skillkit_generation_runs.update(
                record.run_id,
                expected_revision=record.revision,
                status="FAILED",
                error={"code": "PARENT_WRITE"},
            )
        continue_event.set()
        child_result = outcomes.get(timeout=10)
        process.join(timeout=10)
    finally:
        continue_event.set()
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)

    assert process.exitcode == 0
    assert parent_update.revision == record.revision + 1
    assert child_result == ("CAS_CONFLICT", record.revision)
    with PersistenceUnitOfWork(database_path) as unit:
        saved = unit.combat_skillkit_generation_runs.get(record.run_id)
    assert saved.revision == parent_update.revision
    assert saved.status == "FAILED"
    assert saved.error == {"code": "PARENT_WRITE"}


def test_cancel_request_loses_cleanly_after_success_commits(tmp_path) -> None:
    database_path = tmp_path / "success-race.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        record = _create_run(unit, "run-success-race")
        repo = unit.combat_skillkit_generation_runs
        succeeded = repo.update(
            record.run_id,
            expected_revision=record.revision,
            expected_cancel_requested=False,
            status="SUCCEEDED",
            current_stage="human_review",
        )
        observed = repo.request_cancel(record.run_id)

    assert succeeded.status == "SUCCEEDED"
    assert observed.status == "SUCCEEDED"
    assert observed.cancel_requested is False


def test_v10_generation_run_migrates_as_legacy_without_losing_saved_stages(tmp_path) -> None:
    database_path = tmp_path / "schema-v10.sqlite3"
    with PersistenceUnitOfWork(database_path) as unit:
        record = _create_run(unit, "run-v10-legacy")
        statuses = {**record.stage_status, "core_concept": "SUCCEEDED"}
        unit.combat_skillkit_generation_runs.update(
            record.run_id,
            expected_revision=record.revision,
            status="FAILED",
            current_stage="skill_mechanics",
            stage_status=statuses,
            core_proposal={"core_mechanic": {"name": "保留的阶段 A"}},
        )

    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "ALTER TABLE combat_skillkit_generation_runs DROP COLUMN skill_proposal_json"
        )
        connection.execute(
            "ALTER TABLE combat_skillkit_generation_runs DROP COLUMN pipeline_version"
        )
        connection.execute(
            "UPDATE persistence_meta SET value = '10' WHERE key = 'schema_version'"
        )

    with PersistenceUnitOfWork(database_path) as migrated:
        saved = migrated.combat_skillkit_generation_runs.get("run-v10-legacy")
        schema_version = migrated.schema_version
        columns = {
            row[1]
            for row in migrated.connection.execute(
                "PRAGMA table_info(combat_skillkit_generation_runs)"
            )
        }

    assert schema_version == 11
    assert saved.pipeline_version == 1
    assert saved.skill_proposal is None
    assert saved.core_proposal == {"core_mechanic": {"name": "保留的阶段 A"}}
    assert saved.stage_status["core_concept"] == "SUCCEEDED"
    assert {"pipeline_version", "skill_proposal_json"} <= columns
