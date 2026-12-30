from __future__ import annotations

import copy
import json
import shutil
import time
from collections.abc import Mapping
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from agents import ModelUsage, ProviderCompletion
from agents.character_repair import (
    CharacterRepairAgent,
    DeterministicCharacterRepairModel,
)
from agents.model_factory import character_model_from_environment
from agents.response_contracts import (
    CHARACTER_CONCEPT_SEARCH_JSON_SCHEMA,
    CHARACTER_CONCEPT_SELECTION_JSON_SCHEMA,
)
from along_street_resources import data_root
from character_intelligence.field_authorization import CharacterGenerationField
from web.app import create_app
from web.services.character_generation_v2_production import (
    OfflineCharacterGenerationV2Model,
    build_character_generation_v2_application,
)
from web.services.live_jobs import LiveJobRegistry

_FAKE_LIVE_ENVIRONMENT = {
    "NPC_AGENT_MODEL": "live",
    "NPC_LLM_PROVIDER": "deepseek",
    "NPC_LLM_MODEL": "deepseek-flash",
    "NPC_LLM_API_KEY": "synthetic-fake-provider-key",
}
_CONCEPT_SCHEMAS = {
    "character_concept_search": CHARACTER_CONCEPT_SEARCH_JSON_SCHEMA,
    "character_concept_selection": CHARACTER_CONCEPT_SELECTION_JSON_SCHEMA,
}


class _SyntheticProviderCrash(RuntimeError):
    pass


class _FixtureProviderClient:
    """Return fixed JSON fixtures through the real LiveLLMAdapter boundary."""

    def __init__(self, *, response_mode: str) -> None:
        self._oracle = OfflineCharacterGenerationV2Model()
        self._response_mode = response_mode
        self.current_prompt = None
        self.calls: list[dict[str, object]] = []

    def complete(self, **request) -> ProviderCompletion:
        prompt = self.current_prompt
        assert prompt is not None
        contract = request["response_contract"]
        if self._response_mode == f"raise:{prompt.response_format}":
            self.calls.append(
                {
                    "response_format": prompt.response_format,
                    "invocation_purpose": prompt.invocation_purpose,
                    "contract_name": contract.name,
                    "response_mode": contract.mode.value,
                    "schema_in_prompt": False,
                }
            )
            raise _SyntheticProviderCrash("synthetic provider failure text")
        turn = self._oracle.generate(prompt)
        assert isinstance(turn.structured_output, Mapping)
        response = copy.deepcopy(dict(turn.structured_output))
        if (
            self._response_mode == "invalid_naming"
            and prompt.response_format == "character_planner_proposal"
        ):
            response["character_naming"]["selected_candidate_index"] = 99
        if (
            self._response_mode == "naming_quality_warning"
            and prompt.response_format == "character_planner_proposal"
        ):
            naming = response["character_naming"]
            for candidate, name in zip(naming["candidates"], ("Avel", "Aven", "Kora")):
                candidate["name"] = name
            naming["candidates"][0]["form"] = ""
            naming["selection_rationale"] = ""
        if (
            self._response_mode in {"naming_missing_optional_content", "naming_object_fields_invalid"}
            and prompt.response_format == "character_planner_proposal"
        ):
            naming = response["character_naming"]
            if self._response_mode == "naming_missing_optional_content":
                naming["selection_rationale"] = ""
                for candidate in naming["candidates"]:
                    candidate.pop("identity_rationale")
                    candidate.pop("form")
                    candidate.pop("tradeoffs")
            if self._response_mode == "naming_object_fields_invalid":
                # Unknown fields and missing references stay a structured failure.
                del naming["selected_candidate_index"]
                naming["notes"] = "sensitive-synthetic-supplemental-note"
        if (
            self._response_mode == "naming_rejection_reference"
            and prompt.response_format == "character_planner_proposal"
        ):
            naming = response["character_naming"]
            naming["selected_candidate_index"] = 1
            naming["rejected_candidates"] = [
                {"candidate_index": 2, "reason": "This alternative has a less distinct spoken form."}
            ]
        if (
            self._response_mode == "naming_canonical_form"
            and prompt.response_format == "character_planner_proposal"
        ):
            naming = response["character_naming"]
            for candidate in naming["candidates"]:
                candidate["form"] = "自然中文姓名：合成命名形式"
        if prompt.response_format == "character_draft_proposal_v1":
            if self._response_mode == "proposal_incomplete":
                for field in ("occupation", "ability_concept", "social_role", "knowledge_scope"):
                    response.pop(field, None)
                response.pop("relationship_ideas", None)
            elif self._response_mode == "proposal_bad_type":
                response["ability_concept"] = {"mechanic": "not a string"}
            elif self._response_mode == "proposal_unsupported_reference":
                response["canon_basis"] = [
                    {"source_id": "synthetic_unverified_source", "supports": ["background"]}
                ]
            elif self._response_mode == "proposal_empty":
                for field in (
                    "occupation", "social_role", "design_pitch", "personality",
                    "background", "story_hook", "ability_concept", "knowledge_scope",
                    "relationship_ideas", "visual_direction",
                ):
                    response.pop(field, None)
            elif self._response_mode == "proposal_bad_version":
                response["proposal_version"] = "character_draft_proposal_v2"
        expected_schema = _CONCEPT_SCHEMAS.get(prompt.response_format)
        schema_in_prompt = False
        if expected_schema is not None:
            user_payload = json.loads(str(request["messages"][1]["content"]))
            schema_in_prompt = user_payload.get("response_schema") == dict(expected_schema)

        if self._response_mode == "invalid_concept_search":
            if prompt.response_format == "character_concept_search":
                response["concepts"][0]["differentiation_basis"] = "two contrast points"
        elif self._response_mode == "follow_prompt" and not schema_in_prompt:
            if prompt.response_format == "character_concept_search":
                response["concepts"][0]["differentiation_basis"] = "two contrast points"
            elif prompt.response_format == "character_concept_selection":
                response["selection_reasons"] = "one concise reason"

        self.calls.append(
            {
                "response_format": prompt.response_format,
                "invocation_purpose": prompt.invocation_purpose,
                "contract_name": contract.name,
                "response_mode": contract.mode.value,
                "schema_in_prompt": schema_in_prompt,
            }
        )
        if (
            self._response_mode == "malformed_concept_search"
            and prompt.response_format == "character_concept_search"
        ):
            return ProviderCompletion(
                text="{not-json",
                finish_reason="stop",
                usage=ModelUsage(input_tokens=5, output_tokens=7, total_tokens=12),
                request_id=f"synthetic-provider-{len(self.calls)}",
            )
        if (
            self._response_mode == "malformed_generator_json"
            and prompt.response_format == "character_draft_proposal_v1"
        ):
            return ProviderCompletion(
                text="{not-json",
                finish_reason="stop",
                usage=ModelUsage(input_tokens=5, output_tokens=7, total_tokens=12),
                request_id=f"synthetic-provider-{len(self.calls)}",
            )
        if (
            self._response_mode == "truncated_generator_json"
            and prompt.response_format == "character_draft_proposal_v1"
        ):
            return ProviderCompletion(
                text='{"proposal_version":',
                finish_reason="length",
                usage=ModelUsage(input_tokens=5, output_tokens=7, total_tokens=12),
                request_id=f"synthetic-provider-{len(self.calls)}",
            )
        return ProviderCompletion(
            text=json.dumps(response, ensure_ascii=False),
            finish_reason="stop",
            usage=ModelUsage(input_tokens=5, output_tokens=7, total_tokens=12),
            request_id=f"synthetic-provider-{len(self.calls)}",
        )


class _PromptBoundLiveModel:
    """Pass each actual AgentPrompt to the fake transport without bypassing the adapter."""

    def __init__(self, adapter, client: _FixtureProviderClient) -> None:
        self._adapter = adapter
        self._client = client

    def generate(self, prompt):
        self._client.current_prompt = prompt
        return self._adapter.generate(prompt)


def _build_live_application(
    response_mode: str,
    *,
    default_new_design_fields: tuple[CharacterGenerationField, ...] | None = None,
):
    client = _FixtureProviderClient(response_mode=response_mode)

    def model_factory(**_options):
        adapter = character_model_from_environment(
            environment=_FAKE_LIVE_ENVIRONMENT,
            mode_override="live",
            client=client,
            operation="character_generation",
        )
        return _PromptBoundLiveModel(adapter, client)

    options = {
        "environment": _FAKE_LIVE_ENVIRONMENT,
        "model_factory": model_factory,
        "generation_mode": "live",
    }
    if default_new_design_fields is not None:
        options["default_new_design_fields"] = default_new_design_fields
    application = build_character_generation_v2_application(**options)
    # The test remains unable to reach a real provider if the pipeline needs repair.
    application.repair_agent = CharacterRepairAgent(
        DeterministicCharacterRepairModel(),
        checker=application.checker,
    )
    return application, client


def _wait_for_terminal(client: TestClient, job_id: str) -> dict[str, object]:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        response = client.get(f"/api/characters/generate/jobs/{job_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in {"SUCCEEDED", "FAILED"}:
            return body
        time.sleep(0.02)
    raise AssertionError("fake Live V2 job did not reach a terminal state")


def _submit_job(application, database_path, brief: str):
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=1,
        timeout_seconds=25,
        ttl_seconds=60,
    )
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=database_path,
    )
    try:
        with TestClient(app) as client:
            submitted = client.post(
                "/api/characters/generate/jobs",
                json={
                    "brief": brief,
                    "request_id": "synthetic-live-v2-e2e",
                },
            )
            assert submitted.status_code == 202
            return _wait_for_terminal(client, submitted.json()["job_id"])
    finally:
        registry.shutdown()


def test_fake_deepseek_live_adapter_completes_the_real_v2_web_workflow(
    tmp_path,
) -> None:
    application, provider = _build_live_application("follow_prompt")
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=25)
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        database_path=tmp_path / "live-success.sqlite3",
    )
    try:
        with TestClient(app) as client:
            accepted = client.post(
                "/api/characters/generate/jobs",
                json={"brief": "Create a female support character named Alice."},
            )
            assert accepted.status_code == 202
            result = _wait_for_terminal(client, accepted.json()["job_id"])

            assert result["status"] == "SUCCEEDED"
            assert result["provider"] == "deepseek"
            assert result["model"] == "deepseek-flash"
            response = result["result"]
            assert response["schema_version"] == "web-character-generation-proposal/0.1"
            assert response["status"] == "review_required"
            proposal = response["proposal"]
            assert proposal["proposal_version"] == "character_draft_proposal_v1"
            assert proposal["draft_id"].startswith("draft_")
            assert proposal["name"] == "Alice"
            assert proposal["generation_status"] == "GENERATED_DRAFT"
            assert proposal["review_status"] == "REVIEW_REQUIRED"
            assert proposal["canon_status"] == "NOT_RUN"
            assert proposal["missing_fields"] == []
            assert "canon_basis" not in proposal
            assert all(item["name"] not in {"canon_checker", "evaluation"} for item in response["validators"])
            pipeline = {item["id"]: item["status"] for item in response["pipeline"]}
            assert pipeline["concept_search"] == "passed"
            assert pipeline["concept_selector"] == "passed"
            assert pipeline["planner"] == "passed"
            assert pipeline["naming"] == "passed"
            assert pipeline["spec_freeze"] == "passed"
            assert pipeline["generation"] == "passed"
            assert pipeline["canon"] == "skipped"
            assert pipeline["evaluation"] == "skipped"
            assert pipeline["repair"] == "skipped"
            assert pipeline["final"] == "skipped"
            accounting = response["audit"]["call_accounting"]
            assert accounting["concept_search"] == 1
            assert accounting["selector"] == 1
            assert accounting["planner"] == 1
            assert accounting["generation"] == 1
            assert accounting["canon_checks"] == 0
            assert accounting["evaluation"] == 0
            assert [call["response_format"] for call in provider.calls] == [
                "character_concept_search",
                "character_concept_selection",
                "character_planner_proposal",
                "character_draft_proposal_v1",
            ]
            assert all(call["response_mode"] == "json_object" for call in provider.calls)
            assert provider.calls[0]["schema_in_prompt"] is True
            assert provider.calls[1]["schema_in_prompt"] is True

            reviewed_proposal = {
                **proposal,
                "social_role": "Helps residents move safely through the city.",
                "ability_concept": "Creates a short safe handoff window for teammates.",
                "knowledge_scope": "Knows routes she has personally traveled.",
            }
            validation = client.post(
                "/api/characters/proposals/validate",
                json={
                    "request": response["request"],
                    "proposal": reviewed_proposal,
                    "confirmation": "I_CONFIRM_PROPOSAL_REVIEW",
                },
            )
            assert validation.status_code == 200
            validated = validation.json()
            assert validated["status"] == "VALIDATED", {
                "validation_status": validated.get("validation", {}).get("status"),
                "canon_status": validated.get("validation", {}).get("canon", {}).get("status"),
                "failed_findings": [
                    {"code": item.get("code"), "field_path": item.get("field_path")}
                    for item in validated.get("validation", {}).get("validators", [])
                    if item.get("status") == "failed" or item.get("severity") == "error"
                ],
            }
            assert validated["draft"]["name"] == "Alice"
            assert validated["draft"]["canon_basis"] == []
            assert validated["validation"]["canon"]["status"] == "passed"
            assert validated["validation"]["status"] == "passed"
            assert client.get("/api/saved-characters").json()["characters"] == []
    finally:
        registry.shutdown()


def test_saved_proposal_reopens_reviews_and_keeps_private_data_override_isolated(
    tmp_path,
    monkeypatch,
) -> None:
    source_data_root = Path(__file__).resolve().parents[1] / "src" / "along_street_resources" / "data"
    external_root = tmp_path / "external-along-street-data"
    shutil.copytree(source_data_root, external_root)
    lore_path = external_root / "lore" / "lore.yaml"
    lore_document = yaml.safe_load(lore_path.read_text(encoding="utf-8"))
    lore_document["lore"][0]["runtime_test_marker"] = "external-canon-marker"
    lore_path.write_text(
        yaml.safe_dump(lore_document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    story_path = external_root / "stories" / "story_canon.yaml"
    story_document = yaml.safe_load(story_path.read_text(encoding="utf-8"))
    story_document["stories"][0]["runtime_test_marker"] = "external-story-marker"
    story_path.write_text(
        yaml.safe_dump(story_document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    monkeypatch.setenv("ALONG_STREET_DATA_ROOT", str(external_root))
    assert data_root() == external_root

    application, provider = _build_live_application("follow_prompt")
    assert any(
        item.get("runtime_test_marker") == "external-canon-marker"
        for item in application.checker.context.resolver.lore.values()
    )
    assert any(
        item.get("runtime_test_marker") == "external-story-marker"
        for item in application.checker.context.story_repository.canon.values()
    )

    database_path = tmp_path / "studio-proposals.sqlite3"
    first_registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=25)
    first_app = create_app(
        generation_service=application,
        live_job_registry=first_registry,
        database_path=database_path,
    )
    with TestClient(first_app) as client:
        assert first_app.state.character_validation.checker is application.checker
        submitted = client.post(
            "/api/characters/generate/jobs",
            json={"brief": "Create a female support character named Alice."},
        )
        assert submitted.status_code == 202
        completed = _wait_for_terminal(client, submitted.json()["job_id"])
        assert completed["status"] == "SUCCEEDED"
        generation = completed["result"]
        original = generation["proposal"]
        assert original["review_status"] == "REVIEW_REQUIRED"

        saved_response = client.post(
            "/api/characters/proposals",
            json={
                "schema_version": "web-character-draft-proposal-save/0.1",
                "generation": generation,
                "proposal": original,
            },
        )
        assert saved_response.status_code == 201
        saved = saved_response.json()
        assert saved["review_state"] == "REVIEW_REQUIRED"
        assert saved["canon_status"] == "NOT_RUN"
        assert saved["validation"] is None
        assert saved["generation"]["proposal"] == original
        assert client.get("/api/characters/proposals").json()["total"] == 1
        missing = client.get("/api/characters/proposals/unknown-proposal")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "CHARACTER_PROPOSAL_NOT_FOUND"
        proposal_id = saved["proposal_id"]
    first_registry.shutdown()

    restarted_application, restarted_provider = _build_live_application("follow_prompt")
    assert restarted_provider.calls == []
    second_registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=25)
    second_app = create_app(
        generation_service=restarted_application,
        live_job_registry=second_registry,
        database_path=database_path,
    )
    with TestClient(second_app) as client:
        assert second_app.state.character_validation.checker is restarted_application.checker
        reopened_response = client.get(f"/api/characters/proposals/{proposal_id}")
        assert reopened_response.status_code == 200
        reopened = reopened_response.json()
        assert reopened["generation"]["proposal"] == original
        assert reopened["proposal"]["missing_fields"] == original["missing_fields"]
        assert reopened["validation"] is None

        edited = {
            **reopened["proposal"],
            "social_role": "为居民提供清晰的安全交接说明。",
            "ability_concept": "在短暂时间内帮助队友保持现实通路畅通。",
            "knowledge_scope": "只说明她亲自观察或合法取得的信息。",
            "background": "她建立了秘密政府能力监管机构。",
        }
        update_response = client.put(
            f"/api/characters/proposals/{proposal_id}",
            json={
                "schema_version": "web-character-draft-proposal-save/0.1",
                "expected_revision": reopened["revision"],
                "proposal": edited,
            },
        )
        assert update_response.status_code == 200
        assert update_response.json()["validation"] is None
        stale_update = client.put(
            f"/api/characters/proposals/{proposal_id}",
            json={
                "schema_version": "web-character-draft-proposal-save/0.1",
                "expected_revision": reopened["revision"],
                "proposal": edited,
            },
        )
        assert stale_update.status_code == 409
        assert stale_update.json()["error"]["code"] == "CHARACTER_PROPOSAL_CONFLICT"

        failed_review_response = client.post(
            f"/api/characters/proposals/{proposal_id}/validate",
            json={"confirmation": "I_CONFIRM_PROPOSAL_REVIEW"},
        )
        assert failed_review_response.status_code == 200
        failed_review = failed_review_response.json()
        assert failed_review["review_state"] == "REVIEW_REQUIRED"
        assert failed_review["canon_status"] == "FAILED"
        assert failed_review["validation"]["validation"]["canon"]["status"] == "failed"
        assert failed_review["proposal"]["background"] == edited["background"]

        repaired_by_human = {
            **failed_review["proposal"],
            "background": "她在社区服务与同伴协作中逐渐形成了谨慎处理问题的习惯。",
        }
        corrected_response = client.put(
            f"/api/characters/proposals/{proposal_id}",
            json={
                "schema_version": "web-character-draft-proposal-save/0.1",
                "expected_revision": failed_review["revision"],
                "proposal": repaired_by_human,
            },
        )
        assert corrected_response.status_code == 200
        assert corrected_response.json()["validation"] is None

        validated_response = client.post(
            f"/api/characters/proposals/{proposal_id}/validate",
            json={"confirmation": "I_CONFIRM_PROPOSAL_REVIEW"},
        )
        assert validated_response.status_code == 200
        validated = validated_response.json()
        assert validated["review_state"] == "VALIDATED"
        assert validated["validation"]["status"] == "VALIDATED"
        assert validated["validation"]["draft"] is not None
        assert client.get("/api/saved-characters").json()["characters"] == []
        assert client.get("/api/characters/proposals").json()["proposals"][0]["review_state"] == "VALIDATED"
        rejected_response = client.post(
            f"/api/characters/proposals/{proposal_id}/reject",
            json={
                "expected_revision": validated["revision"],
                "confirmation": "I_CONFIRM_PROPOSAL_REJECTION",
            },
        )
        assert rejected_response.status_code == 200
        rejected = rejected_response.json()
        assert rejected["review_state"] == "REJECTED"
        assert rejected["validation"] is None
        assert client.get("/api/saved-characters").json()["characters"] == []

    second_registry.shutdown()

    monkeypatch.delenv("ALONG_STREET_DATA_ROOT")
    public_application = build_character_generation_v2_application(generation_mode="offline")
    assert all(
        "runtime_test_marker" not in item
        for item in public_application.checker.context.resolver.lore.values()
    )


def test_complete_live_proposal_still_requires_formal_review(tmp_path) -> None:
    application, provider = _build_live_application(
        "follow_prompt",
        default_new_design_fields=tuple(CharacterGenerationField),
    )
    completed = _submit_job(
        application,
        tmp_path / "live-complete-proposal.sqlite3",
        "Create a female support character named Alice.",
    )

    assert completed["status"] == "SUCCEEDED"
    response = completed["result"]
    proposal = response["proposal"]
    assert proposal["generation_status"] == "GENERATED_DRAFT"
    assert proposal["review_status"] == "REVIEW_REQUIRED"
    assert proposal["missing_fields"] == []
    assert all(
        isinstance(proposal[field], str) and proposal[field]
        for field in (
            "name",
            "occupation",
            "social_role",
            "design_pitch",
            "background",
            "story_hook",
            "ability_concept",
            "knowledge_scope",
        )
    )
    assert response["audit"]["canon_checker_run"] is False
    assert response["audit"]["evaluation_run"] is False
    assert len(provider.calls) == 4
    assert provider.calls[-1]["response_format"] == "character_draft_proposal_v1"


@pytest.mark.parametrize(
    ("response_mode", "expected_status"),
    (
        ("proposal_incomplete", "review_required"),
        ("proposal_bad_type", "review_required"),
        ("proposal_unsupported_reference", "review_required"),
        ("proposal_empty", "rejected"),
    ),
)
def test_live_proposal_keeps_incomplete_and_unmapped_content_reviewable(
    tmp_path, response_mode: str, expected_status: str
) -> None:
    application, provider = _build_live_application(response_mode)
    completed = _submit_job(
        application,
        tmp_path / f"{response_mode}.sqlite3",
        "Create a female support character for proposal review.",
    )

    assert completed["status"] == "SUCCEEDED"
    response = completed["result"]
    proposal = response["proposal"]
    assert response["status"] == expected_status
    assert proposal["review_status"] == ("REJECTED" if expected_status == "rejected" else "REVIEW_REQUIRED")
    assert response["audit"]["canon_checker_run"] is False
    assert response["audit"]["evaluation_run"] is False
    assert all(item["response_format"] != "character_draft" for item in provider.calls)

    if response_mode == "proposal_incomplete":
        assert {"occupation", "ability_concept", "social_role", "knowledge_scope"}.issubset(
            set(proposal["missing_fields"])
        )
        assert "relationship_ideas" in proposal["optional_missing_fields"]
    elif response_mode == "proposal_bad_type":
        issue = next(item for item in proposal["field_issues"] if item["field_path"] == "ability_concept")
        assert issue["code"] == "FIELD_TYPE_INVALID"
        assert proposal["unmapped_fields"]["ability_concept"] == {"mechanic": "not a string"}
    elif response_mode == "proposal_unsupported_reference":
        assert "canon_basis" not in proposal
        assert proposal["unmapped_fields"]["canon_basis"][0]["source_id"] == "synthetic_unverified_source"
        assert any(item["code"] == "UNMAPPED_FIELD" for item in proposal["field_issues"])
    else:
        assert any(item["code"] == "MINIMUM_CREATIVE_CONTENT_MISSING" for item in proposal["field_issues"])
        pipeline = {item["id"]: item["status"] for item in response["pipeline"]}
        assert pipeline["generation"] == "failed"
        assert pipeline["canon"] == pipeline["evaluation"] == "skipped"


@pytest.mark.parametrize(
    ("response_mode", "finish_reason"),
    (
        ("malformed_generator_json", "stop"),
        ("truncated_generator_json", "length"),
    ),
)
def test_live_proposal_malformed_and_truncated_json_remain_distinguishable(
    tmp_path, response_mode: str, finish_reason: str
) -> None:
    application, provider = _build_live_application(response_mode)
    failed = _submit_job(
        application,
        tmp_path / f"{response_mode}.sqlite3",
        "Create a female support character for JSON failure diagnostics.",
    )

    assert failed["status"] == "FAILED"
    error = failed["error"]
    assert error["status_code"] == 502
    assert error["details"]["response_contract"] == "character_draft_proposal_v1"
    if finish_reason == "length":
        assert error["stage"] == "generator"
        assert error["code"] == "OUTPUT_TOKEN_BUDGET_EXCEEDED"
        assert error["details"]["reason_code"] == "OUTPUT_TOKEN_BUDGET_EXCEEDED"
        assert error["details"]["failure_phase"] == "generator"
        assert error["details"]["output_token_budget"] == 4000
        assert error["details"]["finish_reason"] == "length"
    else:
        assert error["stage"] == "generation"
        assert error["code"] == "CHARACTER_GENERATION_V2_FAILED"
        assert error["details"]["reason_code"] == "FINALIZATION_INVALID_JSON"
    assert len(provider.calls) == 4
    assert error["audit"]["model_invocations"][-1]["finish_reason"] == finish_reason
    assert error["audit"]["model_invocations"][-1]["usage"]["total_tokens"] == 12
    assert error["audit"]["model_invocations"][-1]["retry_count"] == 0
    assert "{not-json" not in json.dumps(failed)


def test_live_proposal_wrong_version_reports_the_version_field(tmp_path) -> None:
    application, provider = _build_live_application("proposal_bad_version")
    failed = _submit_job(
        application,
        tmp_path / "proposal-bad-version.sqlite3",
        "Create a female support character with an unsupported proposal version.",
    )

    assert failed["status"] == "FAILED"
    error = failed["error"]
    assert error["code"] == "CHARACTER_GENERATION_V2_FAILED"
    assert error["stage"] == "generation"
    assert error["details"]["reason_code"] == "PROPOSAL_VERSION_INVALID"
    assert error["details"]["field_path"] == "proposal_version"
    assert error["details"]["response_contract"] == "character_draft_proposal_v1"
    assert len(provider.calls) == 4


def test_naming_quality_warning_survives_frozen_spec_and_live_workflow(tmp_path):
    application, provider = _build_live_application("naming_quality_warning")
    completed = _submit_job(
        application,
        tmp_path / "live-naming-warning.sqlite3",
        "Create a female support character.",
    )

    assert completed["status"] == "SUCCEEDED"
    response = completed["result"]
    warnings = [item for item in response["validators"] if item["code"] == "NAMING_DESIGN_WARNING"]
    assert warnings
    assert all(item["status"] == "warning" and item["blocking"] is False for item in warnings)
    naming_detail = next(item["detail"] for item in response["pipeline"] if item["id"] == "naming")
    assert "DESIGN_WARNING" in naming_detail
    assert response["proposal"]["name"] in {"Avel", "Aven", "Kora"}
    pipeline = {item["id"]: item["status"] for item in response["pipeline"]}
    assert response["status"] == "review_required"
    assert pipeline["generation"] == "passed"
    assert pipeline["canon"] == "skipped"
    assert pipeline["evaluation"] == "skipped"
    frozen_naming = provider.current_prompt.authoring_payload["spec"]["naming_design"]
    assert frozen_naming["selected_name"] == response["proposal"]["name"]
    assert frozen_naming["owner"] == "PLANNER"
    assert any(item["status"] == "DESIGN_WARNING" for item in frozen_naming["quality_observations"])
    assert any(
        item["status"] == "REVIEW_REQUIRED" for item in frozen_naming["quality_observations"]
    )
    assert frozen_naming["candidates"][0]["cultural_inspiration"] == ""
    assert len(provider.calls) == 4


def test_missing_optional_naming_content_remains_review_required_in_frozen_spec(tmp_path):
    """Keep omitted compact Proposal explanations visible for human review."""

    application, provider = _build_live_application("naming_missing_optional_content")
    completed = _submit_job(
        application,
        tmp_path / "live-naming-missing-optional-content.sqlite3",
        "Create a female support character.",
    )

    assert completed["status"] == "SUCCEEDED"
    response = completed["result"]
    assert response["status"] == "review_required"
    pipeline = {item["id"]: item["status"] for item in response["pipeline"]}
    for stage in ("planner", "naming", "spec_freeze", "generation"):
        assert pipeline[stage] == "passed"
    for stage in ("canon", "evaluation", "repair", "final"):
        assert pipeline[stage] == "skipped"
    frozen_naming = provider.current_prompt.authoring_payload["spec"]["naming_design"]
    assert frozen_naming["owner"] == "PLANNER"
    assert frozen_naming["hard_validation"] == "PASS"
    observations = {item["dimension"]: item for item in frozen_naming["quality_observations"]}
    assert observations["character_naming.selection_reasons"]["status"] == "REVIEW_REQUIRED"
    assert observations["character_naming.candidates[0].naming_style"]["status"] == "REVIEW_REQUIRED"
    assert observations["character_naming.candidates[0].cultural_inspiration"]["status"] == (
        "REVIEW_REQUIRED"
    )
    assert len(provider.calls) == 4
    assert provider.calls[-1]["response_format"] == "character_draft_proposal_v1"


def test_naming_rejection_references_resolve_in_full_live_workflow(tmp_path):
    """Resolve model rejection indices without asking it to repeat IDs or names."""

    application, provider = _build_live_application("naming_rejection_reference")
    completed = _submit_job(
        application,
        tmp_path / "live-naming-rejection-reference.sqlite3",
        "Create a female support character.",
    )

    assert completed["status"] == "SUCCEEDED"
    response = completed["result"]
    assert response["status"] == "review_required"
    assert response["proposal"]["name"]
    frozen_naming = provider.current_prompt.authoring_payload["spec"]["naming_design"]
    assert frozen_naming["selected_candidate_id"] == "candidate_1"
    assert frozen_naming["owner"] == "PLANNER"
    assert frozen_naming["rejected_candidates"] == [
        {
            "candidate_id": "candidate_2",
            "name": frozen_naming["candidates"][1]["name"],
            "reason": "This alternative has a less distinct spoken form.",
        }
    ]
    pipeline = {item["id"]: item["status"] for item in response["pipeline"]}
    assert pipeline["planner"] == pipeline["naming"] == pipeline["spec_freeze"] == "passed"
    assert pipeline["generation"] == "passed"
    assert pipeline["canon"] == pipeline["evaluation"] == "skipped"
    assert len(provider.calls) == 4


def test_compact_proposal_form_maps_to_frozen_naming_style_in_live_workflow(tmp_path):
    """Use one canonical compact field and freeze it without alias recovery."""

    application, provider = _build_live_application("naming_canonical_form")
    completed = _submit_job(
        application,
        tmp_path / "live-naming-canonical-form.sqlite3",
        "Create a female support character.",
    )

    assert completed["status"] == "SUCCEEDED"
    frozen_naming = provider.current_prompt.authoring_payload["spec"]["naming_design"]
    assert all(
        candidate["naming_style"] == "自然中文姓名：合成命名形式"
        and "form" not in candidate
        for candidate in frozen_naming["candidates"]
    )
    response = completed["result"]
    assert response["status"] == "review_required"
    pipeline = {item["id"]: item["status"] for item in response["pipeline"]}
    assert pipeline["planner"] == pipeline["naming"] == pipeline["spec_freeze"] == "passed"
    assert pipeline["generation"] == "passed"
    assert pipeline["canon"] == pipeline["evaluation"] == "skipped"
    assert len(provider.calls) == 4


def test_naming_missing_and_extra_fields_fail_separately_without_content(tmp_path, caplog):
    application, provider = _build_live_application("naming_object_fields_invalid")
    failed = _submit_job(
        application,
        tmp_path / "live-naming-object-fields.sqlite3",
        "Create a female support character.",
    )

    assert failed["status"] == "FAILED"
    assert failed["result"] is None
    error = failed["error"]
    assert error["code"] == "MODEL_RESPONSE_INVALID"
    assert error["status_code"] == 502
    assert error["stage"] == "planner.naming"
    details = error["details"]
    assert details["reason_code"] == "naming_object_fields_invalid"
    assert details["field_path"] == "character_naming.selected_candidate_index"
    assert details["validation_rule_id"] == "NAMING.OBJECT_FIELDS"
    assert details["response_contract"] == "character_planner_proposal"
    assert details["missing_fields"] == ["selected_candidate_index"]
    assert details["extra_fields"] == ["notes"]
    assert len(provider.calls) == 3
    assert provider.calls[-1]["response_format"] == "character_planner_proposal"
    for sentinel in (
        "sensitive-synthetic-supplemental-note",
    ):
        assert sentinel not in json.dumps(failed)
        assert sentinel not in caplog.text


def test_naming_rejection_preserves_planner_contract_and_provider_audit(tmp_path) -> None:
    """A naming hard failure must retain the successful transport's evidence."""

    application, provider = _build_live_application("invalid_naming")
    failed = _submit_job(
        application,
        tmp_path / "live-naming-failure.sqlite3",
        "Create a female support character named Alice.",
    )

    assert len(provider.calls) == 3
    assert failed["status"] == "FAILED"
    assert failed["result"] is None
    error = failed["error"]
    assert error["code"] == "MODEL_RESPONSE_INVALID"
    assert error["status_code"] == 502
    assert error["stage"] == "planner.naming"
    assert error["details"]["failure_stage"] == "planner.naming"
    assert (
        error["details"]["exception_type"]
        == "character_intelligence.naming_design.NamingDesignError"
    )
    assert error["details"]["reason_code"] == "naming_candidate_reference_invalid"
    assert error["details"]["field_path"] == "character_naming.selected_candidate_index"
    assert error["details"]["validation_rule_id"] == "NAMING.SELECTED_CANDIDATE"
    assert error["details"]["validation_stage"] == "naming"
    assert error["details"]["response_contract"] == "character_planner_proposal"
    assert error["details"]["provider_call_status"] == "YES"
    invocation = error["audit"]["model_invocations"][-1]
    assert invocation["purpose"] == "character_planner_v1"
    assert invocation["provider"] == "deepseek"
    assert invocation["outcome"] == "success"
    assert invocation["usage"]["total_tokens"] == 12


@pytest.mark.parametrize(
    ("response_mode", "reason_code", "field_path", "rule_id", "missing_fields", "extra_fields"),
    (
        (
            "invalid_naming",
            "naming_candidate_reference_invalid",
            "character_naming.selected_candidate_index",
            "NAMING.SELECTED_CANDIDATE",
            None,
            None,
        ),
        (
            "naming_object_fields_invalid",
            "naming_object_fields_invalid",
            "character_naming.selected_candidate_index",
            "NAMING.OBJECT_FIELDS",
            ["selected_candidate_index"],
            ["notes"],
        ),
    ),
)
def test_naming_rule_diagnostic_survives_acceptance_process_restart(
    tmp_path, caplog, response_mode, reason_code, field_path, rule_id, missing_fields, extra_fields
):
    """Exercise real typed validation, error mapping, and the SQLite JSON allowlist."""

    application, provider = _build_live_application(response_mode)
    database = tmp_path / "naming-acceptance.sqlite3"
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=25)
    app = create_app(
        generation_service=application,
        live_job_registry=registry,
        live_acceptance_enabled=True,
        database_path=database,
    )
    try:
        with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
            run_id = client.post("/api/dev/live-acceptance/runs").json()["acceptance_run_id"]
            accepted = client.post(
                f"/api/dev/live-acceptance/runs/{run_id}/submit",
                json={
                    "mode": "live",
                    "confirmation": "I_CONFIRM_ONE_LIVE_ROLE_GENERATION",
                    "request": {"brief": "synthetic naming diagnostic request"},
                },
            )
            assert accepted.status_code == 202
            job_id = accepted.json()["job_id"]
            failed = _wait_for_terminal(client, job_id)
            assert failed["status"] == "FAILED"
            persisted = client.get(f"/api/dev/live-acceptance/runs/{run_id}").json()
            diagnostic = persisted["failure_diagnostic"]
            assert diagnostic["failed_phase"] == "planner.naming"
            assert (
                diagnostic["exception_type"]
                == "character_intelligence.naming_design.NamingDesignError"
            )
            assert diagnostic["reason_code"] == reason_code
            assert diagnostic["field_path"] == field_path
            assert diagnostic["validation_rule_id"] == rule_id
            assert diagnostic["response_contract"] == "character_planner_proposal"
            assert diagnostic["job_id"] == job_id
            if missing_fields is not None:
                assert diagnostic["missing_fields"] == missing_fields
                assert diagnostic["extra_fields"] == extra_fields
            for sentinel in (
                "sensitive-synthetic-supplemental-note",
            ):
                assert sentinel not in json.dumps(persisted)
                assert sentinel not in caplog.text
    finally:
        registry.shutdown()

    replacement = LiveJobRegistry(max_workers=1, max_in_flight=1)
    reopened = create_app(
        generation_service=application,
        live_job_registry=replacement,
        live_acceptance_enabled=True,
        database_path=database,
    )
    try:
        with TestClient(
            reopened, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)
        ) as client:
            assert client.get(f"/api/characters/generate/jobs/{job_id}").status_code == 404
            restored = client.get(f"/api/dev/live-acceptance/runs/{run_id}").json()
            assert restored["status"] == "FAILED"
            assert restored["failure_diagnostic"] == diagnostic
            assert len(provider.calls) == 3
    finally:
        replacement.shutdown()


def test_invalid_concept_search_json_stays_failed_with_field_and_attempt_audit(
    tmp_path,
) -> None:
    application, provider = _build_live_application("invalid_concept_search")
    failed = _submit_job(
        application,
        tmp_path / "live-invalid-concept.sqlite3",
        "Create a female support character for contract validation.",
    )

    assert failed["status"] == "FAILED"
    assert failed["result"] is None
    error = failed["error"]
    assert error["code"] == "MODEL_RESPONSE_INVALID"
    assert error["status_code"] == 502
    assert error["stage"] == "concept_search"
    assert error["details"]["reason_code"] == "concept_field_invalid"
    assert error["details"]["field_path"] == "concepts[*].differentiation_basis"
    assert error["details"]["response_contract"] == "character_concept_search"
    assert error["details"]["response_mode"] == "json_object"
    assert len(provider.calls) == 1
    audit = error["audit"]
    assert audit["stage"] == "concept_search"
    assert len(audit["model_invocations"]) == 1
    invocation = audit["model_invocations"][0]
    assert invocation["provider"] == "deepseek"
    assert invocation["model"] == "deepseek-flash"
    assert invocation["purpose"] == "character_concept_search_v2"
    assert invocation["usage"]["input_tokens"] == 5
    assert invocation["usage"]["output_tokens"] == 7
    assert invocation["usage"]["total_tokens"] == 12
    assert "two contrast points" not in json.dumps(failed)


def test_malformed_concept_search_json_is_distinct_from_domain_schema_failure(
    tmp_path,
) -> None:
    application, provider = _build_live_application("malformed_concept_search")
    failed = _submit_job(
        application,
        tmp_path / "live-malformed-concept.sqlite3",
        "Create a female support character for malformed JSON handling.",
    )

    assert failed["status"] == "FAILED"
    error = failed["error"]
    assert error["code"] == "MODEL_RESPONSE_INVALID"
    assert error["status_code"] == 502
    assert error["stage"] == "concept_search"
    assert error["details"]["response_contract"] == "character_concept_search"
    assert error["details"]["response_mode"] == "json_object"
    assert error["details"]["diagnostic_reason_code"] == "model_response_invalid"
    assert len(provider.calls) == 1
    audit = error["audit"]
    assert audit["stage"] == "concept_search"
    assert len(audit["model_invocations"]) == 1
    invocation = audit["model_invocations"][0]
    assert invocation["purpose"] == "character_concept_search_v2"
    assert invocation["usage"]["total_tokens"] == 12
    assert "{not-json" not in json.dumps(failed)


@pytest.mark.parametrize(
    ("response_format", "failure_phase", "expected_calls"),
    (
        ("character_concept_search", "concept_search", 1),
        ("character_concept_selection", "selector", 2),
        ("character_planner_proposal", "planner", 3),
        ("character_draft_proposal_v1", "generator", 4),
    ),
)
def test_fake_live_provider_exception_preserves_the_active_workflow_stage(
    tmp_path,
    caplog,
    response_format: str,
    failure_phase: str,
    expected_calls: int,
) -> None:
    application, provider = _build_live_application(f"raise:{response_format}")
    failed = _submit_job(
        application,
        tmp_path / f"live-{failure_phase}-exception.sqlite3",
        "Create a female support character for stage diagnostics.",
    )

    assert failed["status"] == "FAILED"
    assert failed["result"] is None
    error = failed["error"]
    assert error["code"] == "INTERNAL_ERROR"
    assert error["details"]["failure_phase"] == failure_phase
    assert error["details"]["reason_code"] == "unhandled_generation_exception"
    assert error["details"]["provider_call_status"] == "YES"
    assert len(provider.calls) == expected_calls
    assert "synthetic provider failure text" not in caplog.text
    assert "_SyntheticProviderCrash" in caplog.text
