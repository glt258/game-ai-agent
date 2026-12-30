"""Existing-character naming shares intent quality without changing profile facts."""

import json
import copy
import time

import pytest

from agents import LiveLLMAdapter, ProviderCompletion
from test_character_edit_suggestion_contract import FakeProvider
from web.errors import WebApplicationError
from web.services.character_edit_suggestions import generate_existing_edit_suggestion


def generate(candidates, **kwargs):
    provider = FakeProvider([ProviderCompletion(text=json.dumps({
        "schema_version": "character_edit_proposal_v1",
        "changes": [{"field": "name", "value": candidates[0]}],
        "name_candidates": [{"name": name, "rationale": "来自人物的旅途经历。", "direction": direction}
                            for name, direction in zip(candidates, ["意象", "口语", "词源"])],
    }, ensure_ascii=False))])
    history = generate_existing_edit_suggestion(
        LiveLLMAdapter(provider, provider="deepseek", model="deepseek-flash", max_retries=0),
        target_character_id="synthetic-traveler", target_name="林舟",
        current_values={"name": "林舟"}, accepted_changes={}, selected_fields=("name",),
        request="从另一个角度重新设计名字", **kwargs,
    )
    return history, provider


def test_character_candidates_filter_original_and_explicit_rejection():
    history, provider = generate(["林舟", "借灯人", "艾琳·格雷"], rejected_names=["借灯人"])
    assert [item["name"] for item in history.name_candidates] == ["艾琳·格雷"]
    assert history.suggested_changes == {"name.display_name": "艾琳·格雷"}
    assert history.field_decisions == {"name.display_name": "PENDING"}
    prompt = json.dumps(provider.requests, ensure_ascii=False)
    assert "不是润色" in prompt and "comparison_only_not_style_example" in prompt


def test_character_polish_requires_explicit_intent_and_preserves_old_wire_history():
    history, _ = generate(["林舟", "林舟归来", "林间行舟"], naming_intent="POLISH")
    assert len(history.name_candidates) == 3
    assert history.naming_intent == "POLISH"


def test_character_all_invalid_does_not_fabricate_name():
    with pytest.raises(WebApplicationError) as error:
        generate(["林舟", "新版林舟", "林舟改"])
    assert error.value.details["failure_category"] == "naming_hard_error"


def test_character_review_candidate_edit_is_persisted_without_accepting_profile(tmp_path):
    """Protect the historical immutable-audit boundary except scoped name selection."""
    from agents import resolve_provider_route
    from agents.models import ModelTurn
    from fastapi.testclient import TestClient
    from test_character_edit_suggestion_api import FakeCanonReader, FakeEditModel, _edit_draft
    from web.app import create_app
    from web.services.character_generation_v2_production import build_character_generation_v2_application
    from web.services.llm_provider_settings import ResolvedLiveProviderConfiguration
    from web.services.live_jobs import LiveJobRegistry

    model = FakeEditModel(ModelTurn(structured_output={
        "schema_version": "character_edit_proposal_v1", "changes": [{"field": "name", "value": "林舟"}],
        "name_candidates": [{"name": name, "rationale": "人物的旅途记忆", "direction": direction}
                            for name, direction in [("林舟", "意象"), ("艾琳·格雷", "姓名"), ("借灯人", "别称")]],
    }))
    environment = {"NPC_LLM_PROVIDER": "deepseek", "NPC_LLM_MODEL": "deepseek-chat"}
    configuration = ResolvedLiveProviderConfiguration(route=resolve_provider_route("character_generation", environment=environment), api_key="test-only-key", source="test")
    generation = build_character_generation_v2_application(generation_mode="live", environment=environment, model_factory=lambda **_: model, live_provider_resolver=lambda: configuration)
    jobs = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=5)
    with TestClient(create_app(generation_service=generation, canon_service=FakeCanonReader(), live_job_registry=jobs, database_path=tmp_path / "studio.sqlite3")) as client:
        created = client.post("/api/characters/proposals", json={"schema_version": "web-character-draft-proposal-save/0.1", "proposal": _edit_draft()})
        assert created.status_code == 201, created.text
        url = f"/api/characters/proposals/{created.json()['proposal_id']}"
        job = client.post(url + "/edit-suggestions/jobs", json={"expected_revision": 1, "request": "换个命名构思", "fields": ["name"]})
        assert job.status_code == 202, job.text
        for _ in range(100):
            result = client.get(f"/api/characters/generate/jobs/{job.json()['job_id']}").json()
            if result["status"] in {"SUCCEEDED", "FAILED"}:
                break
            time.sleep(0.01)
        assert result["status"] == "SUCCEEDED", result
        saved = client.get(url).json()
        proposal = copy.deepcopy(saved["proposal"])
        proposal["edit_context"]["ai_history"][-1]["suggested_changes"]["name.display_name"] = "关山月"
        edited = client.put(url, json={"schema_version": "web-character-draft-proposal-save/0.1", "expected_revision": saved["revision"], "proposal": proposal})
        assert edited.status_code == 200, edited.text
        reloaded = client.get(url).json()
        assert reloaded["proposal"]["edit_context"]["accepted_changes"] == {}
        history = reloaded["proposal"]["edit_context"]["ai_history"][-1]
        assert history["suggested_changes"]["name.display_name"] == "关山月"
        assert history["name_edits"][-1]["after"] == "关山月"
        assert history["field_decisions"]["name.display_name"] == "PENDING"
        proposal = copy.deepcopy(reloaded["proposal"])
        proposal["edit_context"]["ai_history"][-1]["suggested_changes"]["name.display_name"] = "Synthetic Character"
        blocked = client.put(url, json={"schema_version": "web-character-draft-proposal-save/0.1", "expected_revision": reloaded["revision"], "proposal": proposal})
        assert blocked.status_code == 422
        assert client.get(url).json() == reloaded
    jobs.shutdown()
