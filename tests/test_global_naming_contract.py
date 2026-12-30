"""Production naming contracts use shared intent policy, not character-specific words."""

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

from web.app import create_app


def names(target_type, target_id, values):
    response = _name_response(target_type, target_id, [target_id], "")
    template = response["items"][0]["candidates"][0]
    response["items"][0]["candidates"] = [{**template, "name": value} for value in values]
    return response


def _assert_name_review(before, after, proposal):
    """A successful proposal changes review state, never the stored draft."""
    _assert_authoring_draft_unchanged(before, after)
    expected = [proposal] if proposal else []
    assert after["linked_generation_run"]["authoring_name_proposals"] == expected
    if not proposal:
        assert after["finalization_blockers"] == before["finalization_blockers"]
        return
    [blocker] = after["finalization_blockers"]
    assert blocker["rule_code"] == "PROPOSAL_REVIEW_REQUIRED"
    assert blocker["proposal_kind"] == "name"
    assert blocker["attempt_id"] == proposal["attempt_id"]
    assert blocker["target_id"] == "e"


def test_skill_redesign_filters_anchor_tracks_rejection_and_preserves_effects(tmp_path):
    provider = FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode="json")), "stop"),
        (json.dumps(_authoring_response()), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = _url(run_id)
        before = client.get(url).json()
        original = before["draft"]["skills"]["e"]["name"]
        provider.responses.append((json.dumps(names("skill", "e", [original, "请把灯留下", "借过"])), "stop"))
        request = {"target_type": "skill", "target_id": "e", "expected_revision": before["revision"], "style_theme": "自由发挥", "preference": "独立构思"}
        generated = client.post(url + "/propose-name", json=request)
        assert generated.status_code == 200, generated.text
        proposal = generated.json()
        assert proposal["naming_intent"] == "REDESIGN"
        assert proposal["original_names"] == {"e": original}
        assert [item["name"] for item in proposal["proposal"]["items"][0]["candidates"]] == ["请把灯留下", "借过"]
        context = provider.requests[-1]  # Actual prompt, not the Fake's artistic output.
        payload = json.loads(context["messages"][1]["content"])
        assert payload["naming_intent"] == "REDESIGN"
        assert payload["comparison_only_not_style_examples"] == {"e": original}
        assert "polish_reference_names" not in payload
        assert "e" not in payload["existing_skill_names"]
        assert all("name" not in target for target in payload["target_content"])
        assert "原名只供比较和避免完全重复" in context["messages"][0]["content"]
        _assert_name_review(before, client.get(url).json(), proposal)
        attempt = proposal["attempt_id"]
        edited = client.put(f"{url}/name-proposals/{attempt}/items/e", json={"expected_revision": before["revision"], "candidate_index": 0, "name": "关灯以后"})
        assert edited.status_code == 200, edited.text
        invalid = client.put(f"{url}/name-proposals/{attempt}/items/e", json={"expected_revision": before["revision"], "candidate_index": 0, "name": original})
        assert invalid.status_code == 422
        accepted = client.post(f"{url}/name-proposals/{attempt}/apply", json={"target_id": "e", "candidate_index": 0, "expected_revision": before["revision"]})
        assert accepted.status_code == 200, accepted.text
        after = client.get(url).json()
        expected = copy.deepcopy(before["draft"])
        expected["skills"]["e"]["name"] = "关灯以后"
        assert after["draft"] == expected
        # The next request compares with the CURRENT accepted name, not the initial one.
        provider.responses.append((json.dumps(names("skill", "e", ["关灯以后", "晚安", "天亮请叫我"])), "stop"))
        request["expected_revision"] = after["revision"]
        second = client.post(url + "/propose-name", json=request)
        assert second.status_code == 200, second.text
        assert second.json()["original_names"]["e"] == "关灯以后"
        # Explicit regeneration is distinct from an idempotent HTTP retry, even
        # when the user keeps the same creative preference.
        provider.responses.append((json.dumps(names("skill", "e", ["快到家了", "Zinnia", "散场以后"])), "stop"))
        request["replace_attempt_id"] = second.json()["attempt_id"]
        replacement = client.post(url + "/propose-name", json=request)
        assert replacement.status_code == 200, replacement.text
        assert replacement.json()["attempt_id"] != second.json()["attempt_id"]
        calls = len(provider.requests)
        retried_http = client.post(url + "/propose-name", json=request)
        assert retried_http.status_code == 200, retried_http.text
        assert retried_http.json()["attempt_id"] == replacement.json()["attempt_id"]
        assert len(provider.requests) == calls


@pytest.mark.parametrize("retry_succeeds", [True, False])
def test_anchored_redesign_retries_once_with_field_diagnostics(retry_succeeds, tmp_path):
    """No textual auto-repair, no unbounded calls, no implicit mechanism acceptance."""
    authoring = _authoring_response()
    original = authoring["skills"]["e"]["name"]
    invalid = names("skill", "e", [original, "待命名", "候选1"])
    replacement = names("skill", "e", ["借过", "纸上远行", "Encore"]) if retry_succeeds else invalid
    provider = FakeProvider([(json.dumps(item), "stop") for item in [
        _concept_v2().model_dump(mode="json"), authoring, invalid, replacement,
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = _url(run_id)
        before = client.get(url).json()
        response = client.post(url + "/propose-name", json={"target_type": "skill", "target_id": "e", "expected_revision": before["revision"], "style_theme": "自由发挥", "preference": "新构思"})
        assert response.status_code == (200 if retry_succeeds else 422), response.text
        assert len(provider.requests) == 4
        retry = json.loads(provider.requests[-1]["messages"][1]["content"])
        errors = retry["hard_negative_regeneration"]["field_errors"]
        assert [item["rule_code"] for item in errors] == ["NAME_UNCHANGED", "NAME_PLACEHOLDER", "NAME_PLACEHOLDER"]
        assert all(item["severity"] == "HARD_ERROR" for item in errors)
        assert retry["naming_intent"] == "REDESIGN"
        _assert_name_review(before, client.get(url).json(), response.json() if retry_succeeds else None)
        if not retry_succeeds:
            assert response.json()["error"]["details"]["max_provider_calls"] == 2


def test_skill_redesign_keeps_affixes_as_reviewable_warnings_without_retry(tmp_path):
    """The skill-specific open-form contract distinguishes warnings from exact conflicts."""
    authoring = _authoring_response()
    original = authoring["skills"]["e"]["name"]
    variants = ["新版" + original, original + "改"]
    provider = FakeProvider([(json.dumps(item), "stop") for item in [
        _concept_v2().model_dump(mode="json"), authoring, names("skill", "e", [original, *variants]),
    ]])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        url = _url(_start_authoring(client))
        before = client.get(url).json()
        response = client.post(url + "/propose-name", json={
            "target_type": "skill", "target_id": "e", "expected_revision": before["revision"],
            "style_theme": "自由发挥", "preference": "新构思",
        })
        assert response.status_code == 200, response.text
        proposal = response.json()
        candidates = proposal["proposal"]["items"][0]["candidates"]
        assert [item["name"] for item in candidates] == variants
        assert all(item["eligibility"] == "AVAILABLE" for item in candidates)
        for item in candidates:
            assert any(
                issue["rule_code"] == "NAME_DECORATIVE_AFFIX" and issue["severity"] == "DESIGN_WARNING"
                for issue in item["quality_diagnostics"]
            )
        assert [issue["rule_code"] for issue in proposal["hard_errors"]] == ["NAME_UNCHANGED"]
        assert proposal["provider_calls_started"] == 1 and len(provider.requests) == 3
        _assert_name_review(before, client.get(url).json(), proposal)


def test_old_intentless_audits_are_not_rewritten_but_new_audits_revalidate():
    """Historical names lack redesign provenance; current candidates retain type-safe rules."""
    from web.services.combat_designer import _authoring_name_review_projection
    response = names("constellation", "C2", ["旧故事", "归途星河", "清风"])
    audit = {"proposal_payload": response, "target_type": "constellation", "target_id": "C2"}
    before = copy.deepcopy(audit)
    assert _authoring_name_review_projection(audit)[2] == "AVAILABLE"
    assert audit == before
    audit.update(naming_intent="REDESIGN", original_names={"C2": "星河归途"})
    projected, errors, status = _authoring_name_review_projection(audit)
    assert status == "PARTIALLY_INVALIDATED"
    assert projected["items"][0]["candidates"][1]["eligibility"] == "INVALIDATED"
    assert errors[0]["rule_code"] == "NAME_MECHANICAL_REORDER"
