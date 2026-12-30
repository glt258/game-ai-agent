"""New skill-name candidates must fail closed on separator-based compounds."""

import copy
import json

import pytest
from fastapi.testclient import TestClient
from test_combat_authoring_names import (
    _assert_authoring_draft_unchanged,
    _authoring_response,
    _name_response,
    _start_authoring,
    _url,
)
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2

from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringNameCandidateV1,
    extract_authoring_draft,
)
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import (
    _SKILL_NAME_POLICY_VERSION,
    _AuthoringNameHardError,
    _sanitize_authoring_name_proposal,
)

REPORTED_NAMES = [
    "狡黠回旋·采样截取", "街声回旋·提前收拍", "回旋拾音·末尽节拍", "嘲讽回旋·截拍重掷",
]


def _response(names):
    result = _name_response("skill", "e", ["e"], "")
    template = result["items"][0]["candidates"][0]
    result["items"][0]["candidates"] = [{**template, "name": name} for name in names]
    return result


@pytest.mark.parametrize("name", REPORTED_NAMES)
def test_separator_compounds_remain_valid_skill_candidates(name):
    proposal, _ = _sanitize_authoring_name_proposal(
        _response([name]),
        target_type="skill",
        target_id="e",
        expected_targets=[{"target_id": "e"}],
        draft=extract_authoring_draft(_authoring_response(), "synthetic-open-form"),
    )
    assert [candidate.name for candidate in proposal.items[0].candidates] == [name]


@pytest.mark.parametrize("separator", ["·", "•", "・", "･", "∙", "⋅", "‧", "-", "‑", "—", "−", "/", "／", "\\", ":", "：", "|", "｜", "_", "+", "=", "~", "－", ".", "．", "∶", "∕", "⁄", "¦"])
def test_special_separator_and_punctuation_forms_are_reviewable(separator):
    name = f"回旋\u200b{separator}\u200b采样"
    proposal, _ = _sanitize_authoring_name_proposal(
        _response([name]),
        target_type="skill",
        target_id="e",
        expected_targets=[{"target_id": "e"}],
        draft=extract_authoring_draft(_authoring_response(), "synthetic-punctuation"),
    )
    assert proposal.items[0].candidates[0].name == name


@pytest.mark.parametrize("name", ["返", "借过", "请慢用", "晚安好梦", "Encore", "Don't Stop", "喂，借过一下", "星の帰り道", "旧书页里落下的月光"])
def test_nontraditional_lengths_speech_literature_and_foreign_names_remain_valid(name):
    proposal, _ = _sanitize_authoring_name_proposal(
        _response([name]),
        target_type="skill",
        target_id="e",
        expected_targets=[{"target_id": "e"}],
        draft=extract_authoring_draft(_authoring_response(), "synthetic-language"),
    )
    assert proposal.items[0].candidates[0].name == name


def test_partial_valid_candidates_are_preserved_while_invalid_values_remain_hard_errors():
    errors = []
    proposal, _ = _sanitize_authoring_name_proposal(
        _response(["待命名", "借过", "", "Encore"]),
        target_type="skill",
        target_id="e",
        expected_targets=[{"target_id": "e"}],
        draft=extract_authoring_draft(_authoring_response(), "partial"),
        hard_errors=errors,
    )
    assert [candidate.name for candidate in proposal.items[0].candidates] == ["借过", "Encore"]
    assert {error["rule_code"] for error in errors} == {"NAME_PLACEHOLDER", "NAME_CANDIDATE_SCHEMA_INVALID"}


def _provider_with_names(*responses):
    return FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode="json")), "stop"),
        (json.dumps(_authoring_response()), "stop"),
        *[(json.dumps(response), "stop") for response in responses],
    ])


def _post_name(client, run_id, revision):
    return client.post(f"{_url(run_id)}/propose-name", json={"target_type": "skill", "target_id": "e", "expected_revision": revision, "style_theme": "自由发挥", "preference": ""})


@pytest.mark.parametrize("retry_legal", [True, False])
def test_only_hard_contract_errors_can_use_the_bounded_regeneration(retry_legal, tmp_path):
    invalid = _response(["待命名"])
    provider = _provider_with_names(invalid, _response(["借过"]) if retry_legal else invalid)
    service, world = _service(tmp_path, provider)
    canon_before = world.get_character("test_striker").kit
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        result = _post_name(client, run_id, before["revision"])
        assert len(provider.requests) == 4  # A + B + name + one hard-error retry
        retry_text = json.dumps(provider.requests[-1], ensure_ascii=False)
        assert "hard_negative_regeneration" in retry_text
        assert "HARD_ERROR" in retry_text and "待命名" in retry_text
        assert "分隔符" not in retry_text
        _assert_authoring_draft_unchanged(before, client.get(_url(run_id)).json())
        saved_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        audit = next(audit for audit in reversed(saved_run["audits"]) if audit.get("stage") == "authoring_name")
        assert audit["provider_calls_started"] == audit["max_provider_calls"] == 2
        assert audit["name_provider_attempts"][0]["validation_result"] == "HARD_ERROR"
        if retry_legal:
            assert result.status_code == 200, result.text
            proposal = result.json()
            assert [candidate["name"] for candidate in proposal["proposal"]["items"][0]["candidates"]] == ["借过"]
            assert proposal["name_policy_version"] == _SKILL_NAME_POLICY_VERSION
            repeated = _post_name(client, run_id, before["revision"])
            assert repeated.json()["attempt_id"] == proposal["attempt_id"]
            assert len(provider.requests) == 4
            applied = client.post(
                f"{_url(run_id)}/name-proposals/{proposal['attempt_id']}/apply",
                json={"target_id": "e", "candidate_index": 0, "expected_revision": before["revision"]},
            )
            assert applied.status_code == 200
            expected = copy.deepcopy(before["draft"])
            expected["skills"]["e"]["name"] = "借过"
            assert client.get(_url(run_id)).json()["draft"] == expected
        else:
            assert result.status_code == 422
            error = result.json()["error"]
            assert error["details"]["severity"] == "HARD_ERROR"
            assert error["details"]["provider_calls_started"] == 2
            assert "重新生成机会" in error["message"]
            assert saved_run["authoring_name_proposals"] == []
            assert "rejected_examples" not in json.dumps(audit)
    assert world.get_character("test_striker").kit == canon_before


def test_one_valid_candidate_survives_invalid_siblings_without_retry(tmp_path):
    provider = _provider_with_names(_response(["待命名", "借过"]))
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        response = _post_name(client, run_id, before["revision"])
        assert response.status_code == 200, response.text
        assert [item["name"] for item in response.json()["proposal"]["items"][0]["candidates"]] == ["借过"]
        assert [error["rule_code"] for error in response.json()["hard_errors"]] == ["NAME_PLACEHOLDER"]
        assert response.json()["provider_calls_started"] == 1
        assert len(provider.requests) == 3


def test_legacy_separator_candidate_remains_reviewable_and_name_only(tmp_path):
    provider = _provider_with_names(_response(["借过"]))
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        proposal = _post_name(client, run_id, before["revision"]).json()
        with PersistenceUnitOfWork(service.database_path) as unit:
            record = unit.combat_skillkit_generation_runs.get(run_id)
            audits = copy.deepcopy(record.audits)
            audit = next(a for a in audits if a.get("attempt_id") == proposal["attempt_id"])
            audit.pop("name_policy_version")
            audit["proposal_payload"]["items"][0]["candidates"][0]["name"] = REPORTED_NAMES[0]
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=record.revision, audits=audits)
        applied = client.post(
            f"{_url(run_id)}/name-proposals/{proposal['attempt_id']}/apply",
            json={"target_id": "e", "candidate_index": 0, "expected_revision": before["revision"]},
        )
        assert applied.status_code == 200, applied.text
        expected = copy.deepcopy(before["draft"])
        expected["skills"]["e"]["name"] = REPORTED_NAMES[0]
        assert client.get(_url(run_id)).json()["draft"] == expected
        assert len(provider.requests) == 3


def test_new_policy_apply_guard_rejects_tampered_saved_candidate(tmp_path):
    provider = _provider_with_names(_response(["借过"]))
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        proposal = _post_name(client, run_id, before["revision"]).json()
        with PersistenceUnitOfWork(service.database_path) as unit:
            record = unit.combat_skillkit_generation_runs.get(run_id)
            audits = copy.deepcopy(record.audits)
            audit = next(a for a in audits if a.get("attempt_id") == proposal["attempt_id"])
            audit["proposal_payload"]["items"][0]["candidates"][0]["name"] = before["draft"]["skills"]["e"]["name"]
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=record.revision, audits=audits)
        rejected = client.post(f"{_url(run_id)}/name-proposals/{proposal['attempt_id']}/apply", json={"target_id": "e", "candidate_index": 0, "expected_revision": before["revision"]})
        assert rejected.status_code == 422
        assert rejected.json()["error"]["details"]["severity"] == "HARD_ERROR"
        _assert_authoring_draft_unchanged(before, client.get(_url(run_id)).json())


def test_shared_candidate_schema_and_non_skill_names_keep_their_own_rules():
    from agents.character_generation import CharacterDraft
    candidate = {"name": "Jean-Pierre", "rationale": "外文姓名", "style": "原有", "theme_association": "非技能字段"}
    assert CombatAuthoringNameCandidateV1.model_validate(candidate).name == "Jean-Pierre"
    character = CharacterDraft.from_mapping({
        "draft_id": "draft_synthetic-character-name", "status": "draft", "name": "Jean-Pierre·黎",
        "combat_role_profile": {"primary_role": "support", "secondary_roles": []},
        "canon_basis": [], "new_design_elements": [], "open_questions": [],
    })
    assert character.to_dict()["name"] == "Jean-Pierre·黎"
    response = _name_response("constellation", "C4", ["C4"], "历史·")
    response["items"][0]["candidates"][0]["name"] = "历史·C4·第一拍"
    proposal, errors = _sanitize_authoring_name_proposal(response, target_type="constellation", target_id="C4", expected_targets=[{"target_id": "C4"}], draft=extract_authoring_draft(_authoring_response(), "non-skill"))
    assert "·" in proposal.items[0].candidates[0].name


def test_regeneration_response_recovers_after_audit_commit_interruption(tmp_path):
    provider = _provider_with_names(_response(["待命名"]), _response(["借过", "Encore"]))
    service, _ = _service(tmp_path, provider)
    finish = service._finish_authoring_skill_attempt

    def fail_commit(run_id, attempt_id, audit):
        if audit.get("stage") == "authoring_name" and audit.get("outcome") == "SUCCEEDED":
            raise RuntimeError("controlled commit interruption")
        return finish(run_id, attempt_id, audit)

    service._finish_authoring_skill_attempt = fail_commit
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service), raise_server_exceptions=False) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        assert _post_name(client, run_id, before["revision"]).status_code == 500
        service._finish_authoring_skill_attempt = finish
        run = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/recover-authoring-name-attempts"
        ).json()
        assert run["authoring_name_proposals"], run["audits"][-1]
        restored = run["authoring_name_proposals"][0]
        assert restored["provider_calls_started"] == 2
        assert [c["name"] for c in restored["proposal"]["items"][0]["candidates"]] == ["借过", "Encore"]
        assert len(provider.requests) == 4
        _assert_authoring_draft_unchanged(before, client.get(_url(run_id)).json())


def test_reserved_retry_without_response_never_replays_the_rejected_first_response(tmp_path):
    from uuid import uuid4
    provider = _provider_with_names()
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        attempt_id, missing_retry_id = uuid4().hex, uuid4().hex
        service.response_artifact_store.save(run_id=run_id, stage="skill_mechanics", response_contract="combat_authoring_name_ir_v1", structured_output=_response(REPORTED_NAMES), raw_response=None, artifact_id=attempt_id)
        with PersistenceUnitOfWork(service.database_path) as unit:
            record = unit.combat_skillkit_generation_runs.get(run_id)
            audits = copy.deepcopy(record.audits)
            audits.append({"stage": "authoring_name", "attempt_id": attempt_id, "attempt_state": "STARTING", "outcome": "UNKNOWN", "target_type": "skill", "target_id": "e", "target_ids": ["e"], "expected_revision": before["revision"], "name_policy_version": _SKILL_NAME_POLICY_VERSION, "name_regeneration_reserved": True, "max_provider_calls": 2, "provider_calls_started": 1, "response_artifact_id": missing_retry_id})
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=record.revision, audits=audits)
        run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert run["authoring_name_proposals"] == []
        assert _post_name(client, run_id, before["revision"]).status_code == 409
        assert len(provider.requests) == 2
        _assert_authoring_draft_unchanged(before, client.get(_url(run_id)).json())


def test_exact_name_duplicates_placeholders_and_out_of_scope_ids_remain_hard_errors():
    draft = extract_authoring_draft(_authoring_response(), "synthetic-hard-contract")
    current_name = draft.skills["e"].name
    duplicate_response = _response([current_name])
    with pytest.raises(_AuthoringNameHardError) as duplicate_error:
        _sanitize_authoring_name_proposal(
            duplicate_response,
            target_type="skill",
            target_id="e",
            expected_targets=[{"target_id": "e"}],
            draft=draft,
            naming_intent="REDESIGN",
            original_names={"e": current_name},
        )
    assert duplicate_error.value.issues[0]["rule_code"] == "NAME_UNCHANGED"

    bad_id_response = _response(["借过"])
    bad_id_response["items"][0]["target_id"] = "unknown_slot"
    with pytest.raises(_AuthoringNameHardError) as id_error:
        _sanitize_authoring_name_proposal(
            bad_id_response,
            target_type="skill",
            target_id="e",
            expected_targets=[{"target_id": "e"}],
            draft=draft,
        )
    assert id_error.value.issues[0]["rule_code"] == "NAME_TARGET_OUT_OF_SCOPE"

    invalid_field_response = _response(["借过"])
    invalid_field_response["items"][0]["candidates"][0]["unrecognized"] = True
    with pytest.raises(_AuthoringNameHardError) as field_error:
        _sanitize_authoring_name_proposal(
            invalid_field_response,
            target_type="skill",
            target_id="e",
            expected_targets=[{"target_id": "e"}],
            draft=draft,
        )
    assert field_error.value.issues[0]["rule_code"] == "NAME_CANDIDATE_SCHEMA_INVALID"


def test_name_response_schema_allows_one_candidate_without_weakening_other_fields():
    from agents.response_contracts import response_contract_for

    contract = response_contract_for("combat_authoring_name_ir_v1")
    schema = contract.json_schema["$defs"]["CombatAuthoringNameItemV1"]["properties"]["candidates"]
    assert schema["minItems"] == 1
    assert schema["maxItems"] == 5
    candidate_fields = contract.json_schema["$defs"]["CombatAuthoringNameCandidateV1"]["properties"]
    assert "真实不同的构思" not in candidate_fields["style"]["description"]
    assert "人物气质或文化意象的创作关联" not in candidate_fields["theme_association"]["description"]
    assert "完整论证" in candidate_fields["rationale"]["description"]
    assert CombatAuthoringNameCandidateV1.model_validate({
        "name": "一字",
        "rationale": "简短声音联想。",
        "style": "克制",
        "theme_association": "仅作创作联想。",
    }).name == "一字"

