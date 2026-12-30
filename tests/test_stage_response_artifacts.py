from __future__ import annotations

import base64
import os
import pytest
from datetime import datetime, timedelta, timezone

from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
)
from character_intelligence.combat_skillkit_mechanism_intent import (
    COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
)
from web.services.stage_response_artifacts import (
    StageResponseArtifactError,
    StageResponseArtifactStore,
)


class TestProtector:
    def protect(self, value: str) -> str:
        return base64.b64encode(value.encode("utf-8")).decode("ascii")

    def unprotect(self, value: str) -> str:
        return base64.b64decode(value).decode("utf-8")


def test_stage_c_artifact_is_protected_run_scoped_expiring_and_deletable(tmp_path) -> None:
    now = [datetime(2026, 10, 26, tzinfo=timezone.utc)]
    store = StageResponseArtifactStore(
        tmp_path / "private-artifacts",
        TestProtector(),
        clock=lambda: now[0],
    )
    response = {
        "schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V2,
        "values": {"damage_e_main_0": "220"},
        "growth_curve_overrides": [],
        "constellations": [],
    }

    reference = store.save(
        run_id="numeric-run-01",
        stage="numeric_constellations",
        response_contract=COMBAT_SKILLKIT_NUMERIC_IR_V2,
        structured_output=response,
        provider="deepseek",
        model="deepseek-flash",
        request_id="request-123",
        usage={"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
        finish_reason="stop",
    )
    path = tmp_path / "private-artifacts" / f"{reference.artifact_id}.dpapi"
    # The injected clock and filesystem mtime must share the same epoch.
    os.utime(path, (now[0].timestamp(), now[0].timestamp()))

    assert path.exists()
    ciphertext = path.read_text(encoding="ascii")
    assert "damage_e_main_0" not in ciphertext
    assert "220" not in ciphertext
    assert store.status(reference.artifact_id) == "AVAILABLE"
    loaded = store.load(reference.artifact_id, expected_run_id="numeric-run-01")
    assert loaded["structured_output"] == response
    assert loaded["stage"] == "numeric_constellations"
    assert loaded["provider"] == "deepseek"
    assert loaded["usage"]["total_tokens"] == 15
    assert loaded["truncated"] is False

    try:
        store.load(reference.artifact_id, expected_run_id="another-run")
    except StageResponseArtifactError as error:
        assert error.reason_code == "ARTIFACT_METADATA_INVALID"
    else:
        raise AssertionError("artifact must not load for a different run")

    now[0] += timedelta(days=15)
    assert store.status(reference.artifact_id) == "EXPIRED"
    assert path.exists()  # Expiry blocks normal loading but does not erase historical evidence.
    recovered = store.load(reference.artifact_id, expected_run_id="numeric-run-01", preserve_expired=True, allow_expired=True)
    assert recovered["structured_output"] == response
    assert path.exists()


def test_stage_c_artifact_rejects_unapproved_contract_and_explicit_delete(tmp_path) -> None:
    store = StageResponseArtifactStore(tmp_path / "private-artifacts", TestProtector())
    try:
        store.save(
            run_id="numeric-run-02",
            stage="numeric_constellations",
            response_contract="grounded_response",
            structured_output={"segments": []},
        )
    except StageResponseArtifactError as error:
        assert error.reason_code == "ARTIFACT_CONTRACT_UNSUPPORTED"
    else:
        raise AssertionError("only numeric IR responses may be stored")

    reference = store.save(
        run_id="numeric-run-02",
        stage="numeric_constellations",
        response_contract=COMBAT_SKILLKIT_NUMERIC_IR_V2,
        structured_output={"schema_version": COMBAT_SKILLKIT_NUMERIC_IR_V2},
    )
    assert store.delete(reference.artifact_id) is True
    assert store.status(reference.artifact_id) == "MISSING"


def test_typed_intent_artifacts_are_recoverable_for_each_authoring_scope(tmp_path) -> None:
    store = StageResponseArtifactStore(tmp_path / "private-artifacts", TestProtector())
    for index, contract in enumerate((
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
        COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
        COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    )):
        run_id = f"intent-run-{index}"
        reference = store.save(
            run_id=run_id,
            stage="skill_mechanics",
            response_contract=contract,
            structured_output={"schema_version": contract},
        )
        loaded = store.load(reference.artifact_id, expected_run_id=run_id)
        assert loaded["response_contract"] == contract
        assert loaded["structured_output"]["schema_version"] == contract


@pytest.mark.parametrize("stage", ["initial_numeric_design", "numeric_constellations"])
def test_numeric_design_basis_artifact_is_recoverable_under_the_numeric_stage(tmp_path, stage) -> None:
    store = StageResponseArtifactStore(tmp_path / "private-artifacts", TestProtector())
    reference = store.save(
        run_id="numeric-basis-run",
        stage=stage,
        response_contract=COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        structured_output={"schema_version": COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2},
    )

    loaded = store.load(reference.artifact_id, expected_run_id="numeric-basis-run")
    assert loaded["stage"] == stage
    assert loaded["response_contract"] == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
    with pytest.raises(StageResponseArtifactError):
        store.save(run_id="other", stage="skill_mechanics",
                   response_contract=COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2, raw_response="{}")
    with pytest.raises(StageResponseArtifactError):
        store.save(run_id="other", stage="initial_numeric_design",
                   response_contract=COMBAT_SKILLKIT_NUMERIC_IR_V2, raw_response="{}")


def test_stage_a_raw_truncated_response_is_encrypted_and_retains_safe_metadata(tmp_path) -> None:
    store = StageResponseArtifactStore(tmp_path / "private-artifacts", TestProtector())
    raw_response = '{"schema_version":"combat_skillkit_concept_ir_v2", "private": "design"'

    reference = store.save(
        run_id="concept-run-01",
        stage="core_concept",
        response_contract=COMBAT_SKILLKIT_CONCEPT_IR_V2,
        raw_response=raw_response,
        truncated=True,
        provider="deepseek",
        model="deepseek-flash",
        request_id="request-456",
        usage={"input_tokens": 50, "output_tokens": 100, "total_tokens": 150},
        finish_reason="length",
    )

    path = tmp_path / "private-artifacts" / f"{reference.artifact_id}.dpapi"
    ciphertext = path.read_text(encoding="ascii")
    assert raw_response not in ciphertext
    loaded = store.load(reference.artifact_id, expected_run_id="concept-run-01")
    assert loaded["stage"] == "core_concept"
    assert loaded["raw_response"] == raw_response
    assert loaded["truncated"] is True
    assert loaded["finish_reason"] == "length"
