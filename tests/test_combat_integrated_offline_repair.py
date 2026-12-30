"""Offline Stage C recovery must keep the original calibration and require zero provider calls."""

import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from persistence import PersistenceUnitOfWork
from test_combat_designer_staged_generation import (
    FakeProvider,
    OneRetryableFailureProvider,
    _concept_v2,
    _create_v6_input_draft,
    _integrated_numeric_proposal,
    _mechanics_v2,
    _poll,
    _service,
    _start_v6,
)
from web.app import create_app
from web.services import combat_designer


def _calibration_inputs(growth_case=None):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    proposal = _integrated_numeric_proposal(
        concept, mechanics, balance_adjustment=Decimal("10"),
    ).model_dump(mode="json")
    originals = {item.authoring_id: item.model_dump(mode="json") for item in initial.values}
    unchanged = {
        entry["authoring_id"] for entry in proposal["values"]
        if entry == originals[entry["authoring_id"]]
    }
    reasons = proposal["design_basis"]["parameter_rationales"]
    reasons[:] = [entry for entry in reasons if entry["authoring_id"] not in unchanged]
    assert unchanged and len(reasons) == 1
    reasons[0]["balance_risk"] = "校准稿独有的风险说明。"
    if growth_case:
        growth_id = next(
            target.key for target in combat_designer.build_numeric_targets(concept, mechanics)
            if target.growth_scaled and target.key in unchanged
        )
        # The model copied the Lv12 anchor into the Lv1 base in both stages.
        # The other target with a recorded balance change stays independent.
        levels = ["10", "11.1", "12", "13", "14", "15", "16", "17", "18", "18.5", "19", "20", "21.5", "23.5", "25"]
        if growth_case == "wrong_anchor":
            levels[11] = "20.1"
        elif growth_case == "non_monotonic":
            levels[2] = "14"
        entry = {"value": "20", "level_12": "20", "level_15": "25", "level_values": levels}
        initial_payload = initial.model_dump(mode="json")
        for payload in (initial_payload, proposal):
            target = next(item for item in payload["values"] if item["authoring_id"] == growth_id)
            target.update(entry)
        initial = type(initial).model_validate(initial_payload)
        if growth_case == "different_tables":
            levels[1] = "11.2"
    return concept, mechanics, initial, proposal


def _assert_calibration(result, proposal, initial):
    assert result["status"] == "SUCCEEDED", result.get("error")
    integrated = result["integrated_numeric_design"]
    assert integrated["status"] == "CALIBRATED"
    calibrated = integrated["calibrated"]["proposal"]
    assert calibrated["design_basis"]["calibration_changes"] == proposal["design_basis"]["calibration_changes"]
    assert calibrated["constellations"] == proposal["constellations"]
    fingerprints = {
        item["authoring_id"]: item["target_fingerprint"]
        for item in integrated["initial"]["proposal"]["values"]
    }
    assert all(fingerprints.values())
    assert calibrated["values"] == [
        {**entry, "target_fingerprint": fingerprints[entry["authoring_id"]]}
        for entry in proposal["values"]
    ]
    expected = {
        reason.authoring_id: reason.model_dump(mode="json")
        for reason in initial.design_basis.parameter_rationales
    }
    existing = proposal["design_basis"]["parameter_rationales"][0]
    expected[existing["authoring_id"]] = existing
    reasons = calibrated["design_basis"]["parameter_rationales"]
    assert len(reasons) == len(expected)
    assert {item["authoring_id"]: item for item in reasons} == expected


def test_live_v6_reuses_only_unchanged_reasons_before_requesting_a_repair(tmp_path):
    concept, mechanics, initial, proposal = _calibration_inputs()
    provider = FakeProvider([
        (concept.model_dump_json(), "stop"),
        (mechanics.model_dump_json(), "stop"),
        (initial.model_dump_json(), "stop"),
        (json.dumps(proposal), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    app = create_app(database_path=service.database_path, combat_designer_service=service)
    with TestClient(app) as client:
        accepted = _start_v6(client, draft.draft_id, draft.revision)
        result = _poll(client, accepted["run_id"])
    assert len(provider.requests) == result["provider_transport_budget"]["dispatched"] == 4
    _assert_calibration(result, proposal, initial)


@pytest.fixture
def historical_calibration(tmp_path, monkeypatch, request):
    """Emulate the former schema rejection and store a different, invalid auto-repair."""
    concept, mechanics, initial, proposal = _calibration_inputs(getattr(request, "param", None))
    bad_repair = _integrated_numeric_proposal(
        concept, mechanics, mechanism_adjustment=Decimal("1"),
    )
    provider = OneRetryableFailureProvider([
        (concept.model_dump_json(), "stop"),
        (mechanics.model_dump_json(), "stop"),
        (initial.model_dump_json(), "stop"),
        (json.dumps(proposal), "stop"),
        (bad_repair.model_dump_json(), "stop"),
    ], error_kind="timeout", http_status=None)
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    app = create_app(database_path=service.database_path, combat_designer_service=service)
    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        with monkeypatch.context() as previous:
            previous.setattr(
                combat_designer, "_complete_missing_calibration_rationales",
                lambda payload, initial: (payload, set()),
            )
            accepted = _start_v6(client, draft.draft_id, draft.revision)
            failed = _poll(client, accepted["run_id"])
        assert failed["status"] == "FAILED"
        assert failed["current_stage"] == "numeric_constellations"
        assert len(provider.requests) == 6
        assert failed["provider_transport_budget"]["remaining"] == 0
        yield service, client, provider, draft, failed, proposal, initial


def _get_run(service, run_id):
    with PersistenceUnitOfWork(service.database_path) as unit:
        return unit.combat_skillkit_generation_runs.get(run_id)


def test_replay_original_calibration_is_compile_only_and_never_modifies_draft(historical_calibration):
    service, client, provider, draft, failed, proposal, initial = historical_calibration
    run_id = failed["run_id"]
    url = f"/api/combat-designer/ai/generation-runs/{run_id}"
    before = _get_run(service, run_id)
    preview = client.get(url).json()
    details = preview["error"]["details"]
    assert details["integrated_replay_ready"] is True, details.get("integrated_replay_reason_code")
    assert details["integrated_replay_restored_count"] == len(initial.values) - 1
    assert _get_run(service, run_id) == before
    replay = client.post(f"{url}/replay-stage", json={"stage": "numeric_constellations"})
    assert replay.is_success, replay.text
    result = _poll(client, run_id)
    _assert_calibration(result, proposal, initial)
    assert result["provider_transport_budget"] == failed["provider_transport_budget"]
    assert len(provider.requests) == 6
    after = _get_run(service, run_id)
    offline = [entry for entry in after.audits if entry.get("attempt_kind") == "OFFLINE_REPLAY"]
    assert len(offline) == 1
    assert offline[0]["source_artifact_id"] == before.error["details"]["source_artifact_id"]
    assert offline[0]["provider_call_status"] == "NOT_CALLED"
    assert client.post(f"{url}/replay-stage", json={"stage": "numeric_constellations"}).status_code == 409
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft


@pytest.mark.parametrize(("fault", "reason_code"), [
    ("changed_value", "CALIBRATION_RATIONALE_SOURCE_CHANGED"),
    ("changed_label", "CALIBRATION_RATIONALE_SOURCE_CHANGED"),
    ("changed_binding", "INTEGRATED_NUMERIC_TARGET_BINDING_INVALID"),
    ("changed_curve", "CALIBRATION_RATIONALE_SOURCE_CHANGED"),
    ("level_one_conflict", "AUTHORING_NUMERIC_GROWTH_LEVEL_ONE_MISMATCH"),
    ("unrecorded_adjustment", "CALIBRATION_CHANGE_RECORD_INVALID"),
    ("duplicate_rationale", "STAGE_RESPONSE_SCHEMA_INVALID"),
    ("truncated", "TRUNCATED_RESPONSE_CANNOT_BE_REPLAYED"),
    ("cross_run", "ARTIFACT_METADATA_INVALID"),
    ("only_failed_repair", "CALIBRATION_ORIGINAL_UNAVAILABLE"),
    ("stale_initial", "INTEGRATED_DESIGN_FINGERPRINT_MISMATCH"),
])
def test_replay_refuses_unsafe_changes_without_requesting_another_call(
    historical_calibration, fault, reason_code,
):
    service, client, provider, draft, failed, proposal, _ = historical_calibration
    run_id = failed["run_id"]
    url = f"/api/combat-designer/ai/generation-runs/{run_id}"
    basis = proposal["design_basis"]
    adjusted_id = basis["parameter_rationales"][0]["authoring_id"]
    adjusted = next(item for item in proposal["values"] if item["authoring_id"] == adjusted_id)
    unchanged = next(item for item in proposal["values"] if item["authoring_id"] != adjusted_id)
    if fault == "changed_value":
        unchanged["value"] = str(Decimal(unchanged["value"]) + 1)
    elif fault == "changed_label":
        unchanged["label"] = "改成另一项设计"
    elif fault == "changed_binding":
        unchanged["target_fingerprint"] = "0" * 64
    elif fault == "changed_curve":
        unchanged["level_values"] = [unchanged["value"]] * 15
    elif fault == "level_one_conflict":
        adjusted["level_values"] = [str(Decimal(adjusted["value"]) + 1)] * 15
    elif fault == "unrecorded_adjustment":
        basis["calibration_changes"].clear()
    elif fault == "duplicate_rationale":
        basis["parameter_rationales"] *= 2

    artifact = service.response_artifact_store.save(
        run_id="other-run" if fault == "cross_run" else run_id,
        stage="numeric_constellations",
        response_contract=proposal["schema_version"],
        structured_output=proposal,
        raw_response=json.dumps(proposal),
        truncated=fault == "truncated",
        finish_reason="length" if fault == "truncated" else "stop",
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        runs = unit.combat_skillkit_generation_runs
        run = runs.get(run_id)
        details = run.error["details"]
        details["source_artifact_id"] = artifact.artifact_id
        if fault == "only_failed_repair":
            del details["source_artifact_id"]
        if fault == "stale_initial":
            for audit in run.audits:
                if audit.get("stage") == "initial_numeric_design" and "proposal_payload" in audit:
                    audit["mechanic_fingerprint"] = "0" * 64
        before = runs.update(
            run_id, expected_revision=run.revision, error=run.error, audits=run.audits,
        )
    preview = client.get(url).json()["error"]["details"]
    assert preview["integrated_replay_ready"] is False
    assert preview["integrated_replay_reason_code"] == reason_code
    assert _get_run(service, run_id) == before
    replay = client.post(f"{url}/replay-stage", json={"stage": "numeric_constellations"})
    assert replay.is_success, replay.text
    result = replay.json()
    assert result["status"] == "FAILED"
    assert result["error"]["details"]["offline_replay_reason_code"] == reason_code
    assert result["error"]["details"]["offline_replay_provider_call_status"] == "NOT_CALLED"
    assert result["numeric_proposal"] is None
    assert result["provider_transport_budget"] == failed["provider_transport_budget"]
    assert len(provider.requests) == 6
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft
        assert unit.combat_skillkit_generation_runs.get(run_id).audits == before.audits


def test_stale_calibration_replay_cannot_replace_a_newer_failure(historical_calibration, monkeypatch):
    service, client, provider, _, failed, _, _ = historical_calibration
    run_id = failed["run_id"]
    original = _get_run(service, run_id)
    store = service.response_artifact_store
    load = store.load
    newer = None

    def load_during_another_update(*args, **kwargs):
        nonlocal newer
        artifact = load(*args, **kwargs)
        if newer is None:
            # A different request committed a new failure while this one read
            # the old response. Its stage and status still look replayable.
            with PersistenceUnitOfWork(service.database_path) as unit:
                newer = unit.combat_skillkit_generation_runs.update(
                    run_id, expected_revision=original.revision,
                    error={**original.error, "message": "新一轮校准未通过。"},
                )
        return artifact

    monkeypatch.setattr(store, "load", load_during_another_update)
    replay = client.post(
        f"/api/combat-designer/ai/generation-runs/{run_id}/replay-stage",
        json={"stage": "numeric_constellations"},
    )
    assert newer is not None
    assert replay.status_code == 409
    assert _get_run(service, run_id) == newer
    assert newer.numeric_proposal is None
    assert len(provider.requests) == 6


@pytest.mark.parametrize("historical_calibration", ["duplicated_lv12"], indirect=True)
def test_replay_rebuilds_only_confirmed_growth_and_keeps_the_sources(historical_calibration):
    service, client, provider, draft, failed, proposal, initial = historical_calibration
    run_id = failed["run_id"]
    url = f"/api/combat-designer/ai/generation-runs/{run_id}"
    before = _get_run(service, run_id)
    original_id = before.error["details"]["source_artifact_id"]
    store = service.response_artifact_store
    original = store.load(original_id, expected_run_id=run_id)
    target = next(item for item in initial.values if item.level_values)
    assert target.value == target.level_12 == target.level_values[11] == Decimal("20")
    assert target.level_values[0] == Decimal("10")
    assert target.level_15 == target.level_values[14] == Decimal("25")
    assert target.authoring_id not in {
        item["authoring_id"] for item in proposal["design_basis"]["parameter_rationales"]
    }
    preview = client.get(url).json()
    details = preview["error"]["details"]
    assert details["integrated_replay_ready"] is True, details.get("integrated_replay_reason_code")
    assert details["integrated_replay_growth_count"] == 1
    assert details["integrated_replay_restored_count"] == len(initial.values) - 1
    payload = {"stage": "numeric_constellations"}
    assert client.post(f"{url}/replay-stage", json=payload).status_code == 409
    for invalid in ("true", 1, None):
        response = client.post(
            f"{url}/replay-stage", json={**payload, "rebuild_growth_from_anchors": invalid},
        )
        assert response.status_code == 400
    assert _get_run(service, run_id) == before

    replay = client.post(
        f"{url}/replay-stage", json={**payload, "rebuild_growth_from_anchors": True},
    )
    assert replay.is_success, replay.text
    result = _poll(client, run_id)
    assert result["run_id"] == run_id
    assert result["status"] == "SUCCEEDED", result.get("error")
    assert result["stage_status"]["compile"] == "SUCCEEDED"
    assert result["provider_transport_budget"] == failed["provider_transport_budget"]
    assert len(provider.requests) == 6
    design = result["integrated_numeric_design"]
    assert design["initial"] == preview["integrated_numeric_design"]["initial"]
    calibrated = design["calibrated"]["proposal"]
    rebuilt = next(item for item in calibrated["values"] if item["authoring_id"] == target.authoring_id)
    assert Decimal(rebuilt["value"]) == Decimal("10")
    assert [Decimal(value) for value in rebuilt["level_values"]] == [
        Decimal(value) for value in (
            "10", "11", "12", "13", "14", "15", "15.8", "16.7", "17.5",
            "18.3", "19.2", "20", "21.7", "23.3", "25",
        )
    ]
    assert calibrated["design_basis"]["calibration_changes"] == proposal["design_basis"]["calibration_changes"]
    assert store.load(original_id, expected_run_id=run_id) == original
    after = _get_run(service, run_id)
    offline = [item for item in after.audits if item.get("attempt_kind") == "OFFLINE_REPLAY"]
    assert len(offline) == 1
    assert offline[0]["rebuilt_growth_targets"] == [target.target_id]
    assert offline[0]["provider_call_status"] == "NOT_CALLED"
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft


@pytest.mark.parametrize(("historical_calibration", "reason_code"), [
    ("wrong_anchor", "AUTHORING_NUMERIC_GROWTH_LEVEL_ONE_MISMATCH"),
    ("non_monotonic", "AUTHORING_NUMERIC_GROWTH_LEVEL_ONE_MISMATCH"),
    ("different_tables", "CALIBRATION_RATIONALE_SOURCE_CHANGED"),
], indirect=["historical_calibration"])
def test_confirming_growth_does_not_override_invalid_tables(historical_calibration, reason_code):
    service, client, provider, draft, failed, _, _ = historical_calibration
    run_id = failed["run_id"]
    url = f"/api/combat-designer/ai/generation-runs/{run_id}"
    before = _get_run(service, run_id)
    preview = client.get(url).json()["error"]["details"]
    assert preview["integrated_replay_ready"] is False
    assert preview["integrated_replay_reason_code"] == reason_code
    replay = client.post(
        f"{url}/replay-stage",
        json={"stage": "numeric_constellations", "rebuild_growth_from_anchors": True},
    )
    assert replay.is_success, replay.text
    result = replay.json()
    assert result["status"] == "FAILED"
    assert result["error"]["details"]["offline_replay_reason_code"] == reason_code
    assert result["numeric_proposal"] is None
    assert result["provider_transport_budget"] == failed["provider_transport_budget"]
    assert len(provider.requests) == 6
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(run_id).audits == before.audits
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft
