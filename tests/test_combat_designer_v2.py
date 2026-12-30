from __future__ import annotations

from synthetic_combat_world import _native_profile

import copy
import json
import os
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from pydantic import TypeAdapter
from fastapi.testclient import TestClient
from test_combat_skillkit_compact_generation import (
    _base_kit as _creative_base_kit,
)
from test_combat_skillkit_compact_generation import (
    _concept_v2 as _creative_concept_v2,
)
from test_combat_skillkit_compact_generation import (
    _mechanics_v2 as _creative_mechanics_v2,
)
from test_combat_skillkit_compact_generation import _numeric as _creative_numeric
from combat_typed_fixtures import bound_draft, synthetic_concept, typed_damage, typed_skill

from agents import (
    LiveLLMAdapter,
    ModelInvocationAudit,
    ModelUsage,
    ProviderClientError,
    ProviderCompletion,
)
from agents.models import ModelAttemptAudit, ModelTurn
from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
    AuthoringConstellation,
    AuthoringDraftSkill,
    AuthoringNumericEntry,
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    CombatSkillKitConceptIRV2,
    StateMechanicIRV2,
    bind_authoring_mechanic_program,
    bind_authoring_typed_states,
    compile_creative_ir_to_skillkit_v2,
    extract_authoring_draft,
)
from combat_semantics.mechanic_ir import MechanicProgramProposalV1
from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from character_intelligence.combat_skillkit_v2 import (
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_LEVEL_BONUS,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
    CombatSkillKitV2,
)
from persistence import CURRENT_SCHEMA_VERSION, PersistenceUnitOfWork
from persistence.errors import PersistenceWriteConflictError
import web.app as web_app_module
from web.app import create_app, create_production_app
from web.services.combat_designer import (
    CombatSkillKitDesignerApplication,
    _authoring_canon_snapshot,
    _authoring_draft_matches_formal_design,
    _content_sha256,
    _effective_skill_level,
    evaluate_combat_skillkit,
)
from web.services.combat_world import CombatWorldError, LocalCombatWorldAdapter
from web.services import combat_world as combat_world_module

LEVEL_KEYS = (
    "normal_attack_1",
    "normal_attack_2",
    "normal_attack_3",
    "e_direct",
    "q_direct",
    "passive_q_followup",
    "q_afterglow_followup",
    "support_entry",
    "c6_followup",
)


def test_c3_levels_only_normal_attack_e_q_and_configured_r():
    level_map = {
        "actor": {
            "basic_attack": 12,
            "passive": 12,
            "e": 12,
            "q": 12,
            "support": 12,
            "r": 12,
        }
    }

    assert _effective_skill_level(level_map, "actor", "basic_attack", 3) == 15
    assert _effective_skill_level(level_map, "actor", "e", 3) == 15
    assert _effective_skill_level(level_map, "actor", "q", 3) == 15
    assert _effective_skill_level(level_map, "actor", "passive", 3) == 12
    assert _effective_skill_level(level_map, "actor", "support", 3) == 12
    assert _effective_skill_level(level_map, "actor", "r", 3) == 12
    assert _effective_skill_level(level_map, "actor", "r", 3, r_configured=True) == 15


def test_skillkit_evaluation_reports_noncompliant_c3_and_other_level_bonus_slots():
    concept = _creative_concept_v2()
    mechanics = _creative_mechanics_v2()
    numeric = _creative_numeric(concept, mechanics)
    kit = compile_creative_ir_to_skillkit_v2(
        concept,
        mechanics,
        numeric,
        base_kit=_creative_base_kit(),
    )

    valid_codes = {item["code"] for item in evaluate_combat_skillkit(kit)["findings"]}
    assert "C3_FIXED_LEVEL_RULE_MISSING" not in valid_codes
    assert "C3_FIXED_EFFECT_MISMATCH" not in valid_codes

    invalid_payload = kit.model_dump(mode="json")
    invalid_payload["constellations"][2]["effect"] = "C3 额外造成伤害。"
    invalid_payload["constellations"][4]["progression_modifiers"] = {
        "skill_level_bonus": 3,
        "skill_slots": ["q"],
    }
    invalid = CombatSkillKitV2.model_validate(invalid_payload)
    invalid_codes = {item["code"] for item in evaluate_combat_skillkit(invalid)["findings"]}
    assert "C3_FIXED_EFFECT_MISMATCH" in invalid_codes
    assert "SKILL_LEVEL_RULE_OUTSIDE_C3" in invalid_codes


def test_c3_fixed_effect_uses_saved_skill_names_with_generic_fallback():
    from character_intelligence.combat_skillkit_v2 import (
        CONSTELLATION_3_FIXED_EFFECT_WITH_R,
        CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
        format_constellation_3_fixed_effect,
    )
    from web.services.combat_designer import _authoring_c3_effect_complies

    skills = {
        "basic_attack": {"name": "铭阖·压进"},
        "passive": {"name": "铭阖·祝语规程"},
        "e": {"name": "缄口·封缄 / 祝语·落缄成线"},
        "q": {"name": "终末正典·落章"},
        "support": {"name": "合页·封缄入席"},
        "r": {"name": "终局复校"},
    }
    without_r = format_constellation_3_fixed_effect(include_r=False, skills=skills)
    assert without_r == (
        "「铭阖·压进」、「缄口·封缄 / 祝语·落缄成线」和「终末正典·落章」"
        "的等级分别提高 3 级；技能等级最高不超过 15 级。"
        "「铭阖·祝语规程」与「合页·封缄入席」不受影响。"
    )
    with_r = format_constellation_3_fixed_effect(include_r=True, skills=skills)
    assert with_r == (
        "「铭阖·压进」、「缄口·封缄 / 祝语·落缄成线」、「终末正典·落章」和「终局复校」"
        "的等级分别提高 3 级；技能等级最高不超过 15 级。"
        "「铭阖·祝语规程」与「合页·封缄入席」不受影响。"
    )
    assert format_constellation_3_fixed_effect(include_r=False, skills=None) == CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    assert format_constellation_3_fixed_effect(include_r=True, skills=None) == CONSTELLATION_3_FIXED_EFFECT_WITH_R
    assert _authoring_c3_effect_complies(without_r, include_r=False, skills=skills)
    assert _authoring_c3_effect_complies(CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R, include_r=False, skills=skills)
    assert not _authoring_c3_effect_complies("C3 随便改。", include_r=False, skills=skills)




def _world_root(tmp_path: Path) -> Path:
    root = tmp_path / "canon-data"
    characters = root / "characters"
    characters.mkdir(parents=True)
    data = {
        "version": "test-canon-v1",
        "schema_version": "test-characters/1.0",
        "characters": [
            {
                "id": "char_kinetic",
                "name": {"display_name": "动能角色"},
                "identity": {"public": "preserve this"},
                "ability": {"description": "非战斗字段不能被改写"},
                "combat": _native_profile(role="sub_dps", element="kinetic", profession="coordinator"),
            },
            {
                "id": "char_frost",
                "name": {"display_name": "凝霜队友"},
                "personality": ["冷静"],
                "combat": _native_profile(role="support", element="frost", profession="amplifier"),
            },
            {
                "id": "char_axis",
                "name": {"display_name": "排轴角色"},
                "narrative": {"history": "仅用于测试结构保留"},
                "combat": _native_profile(role="support", element="frost", profession="amplifier", axis=True),
            },
        ],
    }
    registry = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    (characters / "characters.yaml").write_text("# Registry comment must survive.\n" + registry, encoding="utf-8")
    protagonist = {
        "id": "player_defined_protagonist",
        "title": "测试主角身份",
        "identity": {"default_names": {"male": "测试甲", "female": "测试乙"}, "name": {"value": None}},
        "summary": {"life": "player identity stays in the same record"},
        "combat_profile": _native_profile(role="sub_dps", element="kinetic", profession="coordinator"),
    }
    (characters / "player_protagonist.yaml").write_text(
        yaml.safe_dump(protagonist, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return root


def _authoring_finalization_app(
    tmp_path: Path, *, executable_program: bool = False, unresolved_identity: bool = False,
):
    """Build a complete Typed Authoring Draft against an isolated synthetic Canon."""

    root = _world_root(tmp_path)
    adapter = LocalCombatWorldAdapter(root=root)
    character = adapter.get_character("char_kinetic")
    planned_identity = copy.deepcopy(character.kit["combat_identity"])
    if unresolved_identity:
        # Only the draft knows these values until its creative design is published.
        path = root / "characters" / "characters.yaml"
        registry = yaml.safe_load(path.read_text(encoding="utf-8"))
        profile = registry["characters"][0]["combat"]
        for key in ("element", "profession_mechanic", "combat_role"):
            del profile[key]
        path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
        character = adapter.get_character("char_kinetic")
    database_path = tmp_path / "studio.sqlite3"
    service = CombatSkillKitDesignerApplication(database_path, world_adapter=adapter)
    run_id = "authoring-finalization-run"
    skills = {
        slot: typed_skill(slot, [typed_damage(f"{slot} 的直接命中")])
        for slot in ("basic_attack", "passive", "e", "q", "support")
    }
    draft = bound_draft(skills=skills, run_id=run_id)
    draft.character_name = character.display_name
    draft.combat_identity = planned_identity
    draft.core_concept = synthetic_concept()
    draft.core_concept["combat_identity"] = copy.deepcopy(planned_identity)
    draft.r_status = "NO_SKILL"
    for slot in skills:
        skill = draft.skills[slot]
        draft.skills[slot] = skill.model_copy(update={
            "name": f"{slot} 正式名称",
            "description": f"{slot} 的完整正式说明。",
        })
    if executable_program:
        draft.core_concept["core_mechanic"]["mechanic_features"] = ["state_lifecycle"]
        typed_state = TypeAdapter(StateMechanicIRV2).validate_python({
            "state_id": "ready",
            "name": "准备",
            "purpose": "验证 E 输入后可创建状态。",
            "lifecycle": "persistent",
        })
        draft.states = extract_authoring_draft(
            {"states": [typed_state.model_dump(mode="json")]}, run_id
        ).states
        draft = bind_authoring_typed_states(draft, [typed_state])
        program = MechanicProgramProposalV1.model_validate({
            "states": [{"state_id": "ready", "state_type": "qualification"}],
            "parameters": [],
            "rules": [{
                "rule_id": "grant_ready",
                "event_type": "skill_used",
                "conditions": [{
                    "condition_id": "e_only",
                    "expression": {
                        "operator": "skill_slot",
                        "actor_scope": "owner",
                        "expected_skill_slot": "e",
                    },
                }],
                "operations": [{
                    "operation_id": "create_ready",
                    "operation": "state_create",
                    "state_id": "ready",
                    "source_field": "event_id",
                }],
                "actor_scope": "owner",
            }],
            "capability_gaps": [],
            "represented_feature_ids": ["state_lifecycle"],
            "feature_bindings": [{
                "feature_id": "state_lifecycle",
                "rule_id": "grant_ready",
                "operation_ids": ["create_ready"],
                "acceptance_expectation_ids": ["ready_created"],
            }],
        })
        draft = bind_authoring_mechanic_program(draft, program)

    standard_curve = {
        "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
        "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
    }
    draft.standard_growth_curve = standard_curve
    reference_catalog = build_authoring_numeric_catalog(draft)
    numeric_entries = []
    for index, (target_id, target) in enumerate(sorted(reference_catalog.targets.items())):
        value = Decimal("30") if target["kind"] == "damage" else Decimal("10")
        level_values = []
        if target["growth_policy"] == "REQUIRED":
            level_values = [
                value * Decimal(str(factor))
                for factor in standard_curve["factors"]
            ]
        numeric_entries.append(AuthoringNumericEntry(
            authoring_id=f"value_{index}",
            label=str(target["purpose"]),
            value=value,
            unit=str(target["unit"]),
            target_id=target_id,
            target_fingerprint=target["source_fingerprint"],
            level_values=level_values,
        ))

    draft.numeric = CombatAuthoringNumericIRV1(
        values=numeric_entries,
        constellations=[
            AuthoringConstellation(
                id=f"C{index}",
                name=f"第{index}命正式名",
                effect=(
                    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
                    if index == 3
                    else f"第{index}命正式效果。"
                ),
                progression_modifiers=(
                    {
                        "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
                        "skill_slots": list(CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R),
                    }
                    if index == 3
                    else None
                ),
            )
            for index in range(1, 7)
        ],
        rotations=["普攻 → E → Q"],
    )

    with PersistenceUnitOfWork(database_path) as unit:
        unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=character.character_id,
            source_fingerprint=character.source_fingerprint,
            brief="Complete authoring draft finalization test.",
            character_context=character.context if unresolved_identity else {},
            provider="fake",
            model="offline-fake",
            scope=["all", "product_workbench_vnext"],
            base_kit=character.kit,
            pipeline_version=4,
        )
        unit.combat_skillkit_generation_runs.update(
            run_id,
            status="FAILED",
            current_stage="human_review",
        )
        draft_record = unit.combat_skillkit_drafts.create(
            character.character_id,
            draft.schema_version,
            character.source_fingerprint,
            draft.model_dump(mode="json"),
        )
    client = TestClient(create_app(database_path=database_path, combat_designer_service=service))
    return client, adapter, database_path, character, run_id, draft_record


def test_local_world_adapter_normalizes_current_profile_shapes_and_preserves_r_no_skill(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    roster = adapter.list_characters()
    assert {item["character_id"] for item in roster} == {
        "char_kinetic", "char_frost", "char_axis", "player_defined_protagonist"
    }
    protagonist = adapter.get_character("player_defined_protagonist")
    axis = adapter.get_character("char_axis")
    assert protagonist.character_id == "player_defined_protagonist"
    assert protagonist.display_name == "测试甲／测试乙"
    assert protagonist.kit["skills"]["r"]["status"] == "NO_SKILL"
    assert protagonist.kit["skills"]["e"]["charges"] == 2
    assert len(protagonist.kit["skills"]["e"]["level_scaling"]["e_direct"]) == 15
    assert set(axis.kit["skills"]["q"]["modes"]) == {"tap", "hold"}
    assert {
        "quick_first", "quick_second", "steady_first", "steady_second", "crystallize_harmony"
    } <= axis.kit["skills"]["q"]["level_scaling"].keys()
    assert len(axis.kit["skills"]["q"]["level_scaling"]["quick_first"]) == 15
    assert len(axis.kit["constellations"]) == 6


def test_roster_distinguishes_a_retired_design_from_its_replacement(tmp_path):
    root = _world_root(tmp_path)
    adapter = LocalCombatWorldAdapter(root=root)
    path = root / "characters" / "characters.yaml"
    registry = yaml.safe_load(path.read_text(encoding="utf-8"))
    profile = registry["characters"][0]["combat"]
    kit = adapter.get_character("char_kinetic").kit
    kit["authoring_design"] = {
        "design_id": "historical-design",
        "project_id": "test-project",
        "source_authoring_draft_id": "old-draft",
        "source_authoring_revision": 1,
        "content_version": 1,
        "content_digest": "a" * 64,
        "finalized_at": "2026-12-01T00:00:00Z",
        "r_status": "NO_SKILL",
        "runtime_validation_status": "NOT_RUN",
        "mechanism_gap": False,
        "skill_ids": {slot: f"historic-{slot}" for slot in kit["skills"]},
        "authoring_snapshot": {"schema_version": "combat_authoring_draft_v1"},
    }
    profile["skillkit_v2"] = kit

    def read_progress():
        path.write_text(yaml.safe_dump(registry), encoding="utf-8")
        item = next(item for item in adapter.list_characters() if item["character_id"] == "char_kinetic")
        return item["skill_design_status"], item["published_design_draft_id"]

    assert read_progress() == ("CANON_FINALIZED", "old-draft")
    profile["retired_skill_design_id"] = "historical-design"
    assert read_progress() == ("REDESIGN_REQUIRED", None)
    profile["creative_design"] = {
        "status": "CREATIVE_FINALIZED",
        "design_id": "replacement-design",
        "source_authoring_draft_id": "new-draft",
        "runtime_status": "NOT_VERIFIED",
    }
    assert read_progress() == ("CANON_FINALIZED", "new-draft")


def test_default_world_adapter_is_read_only_and_production_factory_uses_explicit_root(
    tmp_path, monkeypatch
):
    """Keep tests away from the packaged Canon while retaining production writeback."""

    monkeypatch.delenv("ALONG_STREET_DATA_ROOT", raising=False)
    read_only_adapter = LocalCombatWorldAdapter()
    assert read_only_adapter._write_enabled is False
    monkeypatch.setattr(
        read_only_adapter,
        "_record",
        lambda *_args: pytest.fail("read-only guard must run before Canon access"),
    )
    with pytest.raises(CombatWorldError, match="创作定稿只保存在 Authoring Draft"):
        read_only_adapter.write_authoring_design(
            "char_kinetic", {}, expected_fingerprint="not-used"
        )

    isolated_canon_root = tmp_path / "isolated-canon"
    monkeypatch.setattr(web_app_module, "data_root", lambda: isolated_canon_root)
    default_app = create_app(database_path=tmp_path / "read-only-studio.sqlite3")
    assert default_app.state.combat_designer.world._write_enabled is False

    # Production must reject a missing explicit database, never create a replacement.
    production_path = tmp_path / "production-studio.sqlite3"
    with pytest.raises(RuntimeError, match="explicitly configured Studio database is unavailable"):
        create_production_app(database_path=production_path)
    assert not production_path.exists()
    with PersistenceUnitOfWork(production_path) as unit:
        assert unit.schema_version == CURRENT_SCHEMA_VERSION
    production_app = create_production_app(database_path=production_path)
    production_adapter = production_app.state.combat_designer.world
    assert production_adapter._write_enabled is True
    assert production_adapter._root == isolated_canon_root.resolve()


def test_standard_growth_curve_is_loaded_only_when_allowlisted_canon_copies_agree(tmp_path):
    root = _world_root(tmp_path)
    curve = {level: float(Decimal("1") + Decimal(level - 1) / Decimal("10")) for level in range(1, 16)}
    registry_path = root / "characters" / "characters.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    registry_character = next(item for item in registry["characters"] if item["id"] == "char_frost")
    registry_character["combat"]["progression"] = {"level_scale": curve}
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")

    protagonist_path = root / "characters" / "player_protagonist.yaml"
    protagonist = yaml.safe_load(protagonist_path.read_text(encoding="utf-8"))
    protagonist["combat_profile"]["progression"] = {"level_scale": curve}
    protagonist_path.write_text(yaml.safe_dump(protagonist, allow_unicode=True, sort_keys=False), encoding="utf-8")

    adapter = LocalCombatWorldAdapter(root=root)
    standard = adapter.standard_skill_growth_curve()
    assert standard["curve_id"] == CANON_STANDARD_GROWTH_CURVE_ID
    assert len(standard["factors"]) == 15
    assert standard["factors"][0] == "1.0"

    protagonist["combat_profile"]["progression"]["level_scale"][15] = 3.0
    protagonist_path.write_text(yaml.safe_dump(protagonist, allow_unicode=True, sort_keys=False), encoding="utf-8")
    assert adapter.standard_skill_growth_curve() is None
    selected_curve = adapter.standard_skill_growth_curve("char_frost")
    assert selected_curve is not None
    assert selected_curve["curve_id"] == CANON_STANDARD_GROWTH_CURVE_ID


def test_sqlite_draft_reopens_after_connection_close_and_checks_revision(tmp_path):
    database_path = tmp_path / "studio.db"
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    kit = adapter.get_character("char_kinetic").kit
    with PersistenceUnitOfWork(database_path) as unit:
        assert unit.schema_version == CURRENT_SCHEMA_VERSION == 11
        record = unit.combat_skillkit_drafts.create(
            kit["character_id"], kit["schema_version"], kit["source_fingerprint"], kit
        )
        draft_id = record.draft_id
    with PersistenceUnitOfWork(database_path) as unit:
        reopened = unit.combat_skillkit_drafts.get(draft_id)
        assert reopened.payload == kit
        with pytest.raises(PersistenceWriteConflictError):
            unit.combat_skillkit_drafts.update(
                draft_id, 0, payload=kit, source_fingerprint=reopened.source_fingerprint
            )


def test_local_candidate_has_no_canon_publication_but_a_missing_canon_role_is_unavailable(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    database = tmp_path / "studio.db"
    service = CombatSkillKitDesignerApplication(database, world_adapter=adapter)
    kit = adapter.get_character("char_kinetic").kit
    with TestClient(create_app(database_path=database, combat_designer_service=service)) as client:
        candidate = {**kit, "character_id": "combat_candidate_local", "source_world": "new_character"}
        created = client.post("/api/combat-designer/drafts", json={
            "kit": candidate, "source_fingerprint": candidate["source_fingerprint"],
        })
        assert created.status_code == 201, created.text
        saved = client.get(f"/api/combat-designer/drafts/{created.json()['draft_id']}").json()
        assert saved["canon_publication_status"] == "NOT_PUBLISHED"
        assert "canon_publication_error" not in saved

        missing = {**kit, "character_id": "missing_formal_role"}
        with PersistenceUnitOfWork(database) as unit:
            historic = unit.combat_skillkit_drafts.create(
                missing["character_id"], missing["schema_version"], missing["source_fingerprint"], missing,
            )
        unavailable = client.get(f"/api/combat-designer/drafts/{historic.draft_id}").json()
        assert unavailable["canon_publication_status"] == "UNAVAILABLE"
        assert "未找到" in unavailable["canon_publication_error"]


def test_stale_draft_revision_returns_http_conflict_without_overwriting(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)
    client = TestClient(create_app(database_path=tmp_path / "studio.db", combat_designer_service=service))
    character = client.get("/api/combat-designer/characters/char_kinetic").json()
    created = client.post(
        "/api/combat-designer/drafts",
        json={"kit": character["kit"], "source_fingerprint": character["source_fingerprint"]},
    )
    assert created.status_code == 201
    record = created.json()

    stale = client.put(
        f"/api/combat-designer/drafts/{record['draft_id']}",
        json={"expected_revision": 0, "kit": record["kit"]},
    )

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "COMBAT_SKILLKIT_CONFLICT"
    current = client.get(f"/api/combat-designer/drafts/{record['draft_id']}").json()
    assert current["revision"] == 1
    assert current["kit"] == record["kit"]


def test_confirmed_writeback_changes_only_the_allowlisted_nested_kit(tmp_path):
    root = _world_root(tmp_path)
    adapter = LocalCombatWorldAdapter(root=root)
    character = adapter.get_character("char_kinetic")
    kit = copy.deepcopy(character.kit)
    kit["validation_metadata"] = {"review_state": "VALIDATED", "findings": []}
    preview = adapter.preview_writeback(
        character.character_id, kit, expected_fingerprint=character.source_fingerprint
    )
    assert preview["previous_v2_kit"] is None
    saved = adapter.writeback(
        character.character_id,
        kit,
        expected_fingerprint=character.source_fingerprint,
        confirmation=preview["writeback_confirmation"],
    )
    source = (root / "characters" / "characters.yaml").read_text(encoding="utf-8")
    registry = yaml.safe_load(source)
    record = next(item for item in registry["characters"] if item["id"] == character.character_id)
    assert "# Registry comment must survive." in source
    assert record["ability"]["description"] == "非战斗字段不能被改写"
    assert record["combat"]["skillkit_v2"]["schema_version"] == "combat-skillkit/2.0"
    assert saved.kit["validation_metadata"]["review_state"] == "VALIDATED"


def test_writeback_rejects_stale_source_fingerprint_without_touching_file(tmp_path):
    root = _world_root(tmp_path)
    adapter = LocalCombatWorldAdapter(root=root)
    character = adapter.get_character("char_kinetic")
    kit = copy.deepcopy(character.kit)
    kit["validation_metadata"] = {"review_state": "VALIDATED", "findings": []}
    path = root / "characters" / "characters.yaml"
    original = path.read_text(encoding="utf-8")
    path.write_text(original + "\n# external edit\n", encoding="utf-8")
    changed = path.read_text(encoding="utf-8")
    with pytest.raises(CombatWorldError, match="已变化"):
        adapter.writeback(
            character.character_id,
            kit,
            expected_fingerprint=character.source_fingerprint,
            confirmation="CONFIRM_COMBAT_SKILLKIT_V2_CANON_WRITEBACK",
        )
    assert path.read_text(encoding="utf-8") == changed


def test_creative_finalization_stays_in_authoring_draft_and_preserves_canon(tmp_path):
    client, _adapter, _database_path, character, run_id, draft_record = _authoring_finalization_app(tmp_path)
    registry_path = tmp_path / "canon-data" / "characters" / "characters.yaml"
    before_registry = registry_path.read_bytes()
    before_kit = copy.deepcopy(character.kit)

    response = client.post(
        f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/finalize",
        json={"expected_revision": draft_record.revision, "accept_runtime_gaps": True},
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["creative_finalized"] is True
    assert result["creative_status"] == "FINALIZED"
    assert result["canon_finalized"] is False
    assert result["runtime_status"] == "NOT_COMPILED"
    assert result["runtime_candidate"] is None
    assert result["draft"]["finalization"]["status"] == "FINALIZED"
    assert result["draft"]["finalization"]["finalized_revision"] == 2
    assert result["draft"]["finalization"]["source_revision"] == 1
    assert result["draft"]["finalization"]["runtime_gap_acknowledgement_digest"] == result["runtime_gap_digest"]
    assert result["current_formal_combat_design"] == before_kit
    assert registry_path.read_bytes() == before_registry

    reloaded = client.get(f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}")
    assert reloaded.status_code == 200
    assert reloaded.json()["draft"]["finalization"] == result["draft"]["finalization"]
    assert reloaded.json()["creative_finalized"] is True
    assert registry_path.read_bytes() == before_registry

    replay = client.post(
        f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}/finalize",
        json={"expected_revision": result["revision"], "accept_runtime_gaps": True},
    )
    assert replay.status_code == 200
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["revision"] == result["revision"]
    assert registry_path.read_bytes() == before_registry


def test_authoring_refinalization_versions_local_design_without_replacing_canon(tmp_path):
    client, _adapter, _database_path, _character, _run_id, draft_record = _authoring_finalization_app(tmp_path)
    path = f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}"
    original_canon = (tmp_path / "canon-data" / "characters" / "characters.yaml").read_bytes()
    first_response = client.post(
        f"{path}/finalize",
        json={"expected_revision": draft_record.revision, "accept_runtime_gaps": True},
    )
    assert first_response.status_code == 200, first_response.text
    first = first_response.json()

    next_draft = copy.deepcopy(first["draft"])
    next_draft["skills"]["e"]["name"] = "接受后的 E 名称"
    updated = client.put(
        path,
        json={"expected_revision": first["revision"], "base_draft": first["draft"], "draft": next_draft},
    )
    assert updated.status_code == 200
    updated_record = updated.json()
    assert updated_record["creative_finalized"] is False
    assert updated_record["runtime_status"] == "NOT_FINALIZED"

    second_response = client.post(
        f"{path}/finalize",
        json={"expected_revision": updated_record["revision"], "accept_runtime_gaps": True},
    )
    assert second_response.status_code == 200, second_response.text
    second = second_response.json()
    assert second["draft"]["finalization"]["design_id"] == first["draft"]["finalization"]["design_id"]
    assert second["draft"]["finalization"]["content_version"] == 2
    assert second["draft"]["skills"]["e"]["name"] == "接受后的 E 名称"
    assert second["draft"]["numeric"] == first["draft"]["numeric"]
    assert second["current_formal_combat_design"] == first["current_formal_combat_design"]
    assert (tmp_path / "canon-data" / "characters" / "characters.yaml").read_bytes() == original_canon


def test_compiled_candidate_uses_existing_skillkit_review_and_becomes_stale_after_design_edit(tmp_path):
    client, _adapter, _database_path, character, _run_id, draft_record = _authoring_finalization_app(tmp_path)
    registry_path = tmp_path / "canon-data" / "characters" / "characters.yaml"
    original_canon = registry_path.read_bytes()
    finalize = client.post(
        f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}/finalize",
        json={"expected_revision": draft_record.revision, "accept_runtime_gaps": True},
    )
    assert finalize.status_code == 200, finalize.text
    finalized = finalize.json()

    compile_path = f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}/compile"
    compiled_response = client.post(compile_path, json={"expected_revision": finalized["revision"]})
    assert compiled_response.status_code == 200, compiled_response.text
    compiled = compiled_response.json()
    runtime_draft = compiled["runtime_draft"]
    assert runtime_draft["schema_version"] == "combat-skillkit-draft-record/2.0"
    assert runtime_draft["review_state"] == "REVIEW_REQUIRED"
    assert runtime_draft["kit"]["schema_version"] == "combat-skillkit/2.0"
    assert runtime_draft["kit"]["authoring_source"]["authoring_draft_id"] == draft_record.draft_id
    assert runtime_draft["kit"]["authoring_source"]["authoring_draft_revision"] == finalized["revision"]
    assert runtime_draft["kit"]["authoring_source"]["content_digest"] == finalized["draft"]["finalization"]["content_digest"]
    assert runtime_draft["kit"]["execution_backend"] == "generic"
    assert runtime_draft["kit"]["mechanic_program"] is None
    assert runtime_draft["kit"]["validation_metadata"]["review_state"] == "REVIEW_REQUIRED"
    assert runtime_draft["kit"]["validation_metadata"].get("mechanism_scenarios", []) == []
    assert registry_path.read_bytes() == original_canon

    replay = client.post(compile_path, json={"expected_revision": finalized["revision"]})
    assert replay.status_code == 200
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["runtime_draft"]["draft_id"] == runtime_draft["draft_id"]

    evaluation = client.post("/api/combat-designer/evaluate", json={"kit": runtime_draft["kit"]})
    assert evaluation.status_code == 200, evaluation.text
    evaluated = evaluation.json()
    assert evaluated["mechanism_verification"]["status"] == "STRUCTURAL_ONLY"
    assert evaluated["mechanism_verification"]["verified"] is False
    assert evaluated["review_state"] != "VALIDATED"
    assert "draft" not in evaluated
    unchanged_draft = client.get(f"/api/combat-designer/drafts/{runtime_draft['draft_id']}").json()
    assert unchanged_draft["revision"] == runtime_draft["revision"]
    assert unchanged_draft["review"] is None

    review_response = client.post(
        f"/api/combat-designer/drafts/{runtime_draft['draft_id']}/review",
        json={"expected_revision": runtime_draft["revision"]},
    )
    assert review_response.status_code == 200, review_response.text
    reviewed_draft = review_response.json()["draft"]
    assert reviewed_draft["revision"] == runtime_draft["revision"] + 1
    assert reviewed_draft["review"] is not None

    authoring_payload = copy.deepcopy(finalized["draft"])
    authoring_payload["skills"]["e"]["name"] = "修改后的 E 名称"
    updated = client.put(
        f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}",
        json={"expected_revision": finalized["revision"], "base_draft": finalized["draft"], "draft": authoring_payload},
    )
    assert updated.status_code == 200
    stale_evaluation = client.post(
        "/api/combat-designer/evaluate",
        json={"kit": evaluated["kit"]},
    )
    assert stale_evaluation.status_code == 409
    assert "创作定稿已修改" in stale_evaluation.json()["error"]["message"]
    for operation in ("writeback-preview", "writeback"):
        stale_write = client.post(
            f"/api/combat-designer/drafts/{runtime_draft['draft_id']}/{operation}",
            json={
                "expected_revision": reviewed_draft["revision"],
                "confirmation": "CONFIRM_COMBAT_SKILLKIT_V2_CANON_WRITEBACK",
            },
        )
        assert stale_write.status_code == 409, stale_write.text
    assert registry_path.read_bytes() == original_canon


def test_runtime_candidate_only_reports_verified_after_real_scenario_replay(tmp_path):
    client, _adapter, _database_path, character, _run_id, draft_record = _authoring_finalization_app(
        tmp_path,
        executable_program=True,
    )
    finalized = client.post(
        f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}/finalize",
        json={"expected_revision": draft_record.revision},
    )
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()["runtime_gaps"] == []
    compiled = client.post(
        f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}/compile",
        json={"expected_revision": finalized.json()["revision"]},
    )
    assert compiled.status_code == 200, compiled.text
    runtime_draft = compiled.json()["runtime_draft"]
    assert runtime_draft["kit"]["mechanic_program"]["rules"]
    assert runtime_draft["kit"]["validation_metadata"].get("mechanism_scenarios", []) == []

    simulation = client.post(
        "/api/combat-designer/simulate",
        json={
            "kits": [runtime_draft["kit"]],
            "events": [{
                "kind": "use_skill",
                "actor_id": character.character_id,
                "skill_id": "e",
                "at_ms": 0,
                "source_action_id": "e_setup",
                "target_id": "enemy_1",
            }],
            "team_rules": {
                "expected_behaviors": [{
                    "expectation_id": "ready_created",
                    "feature_id": "state_lifecycle",
                    "kind": "state_exists",
                    "reference_id": "ready",
                    "expected_value": True,
                }],
            },
            "initial_active_actor_id": character.character_id,
            "initial_support_meter": 0,
            "constellations": {},
        },
    )
    assert simulation.status_code == 200, simulation.text
    evidence = simulation.json()["mechanism_evidence_by_actor"][character.character_id]
    kit_with_evidence = copy.deepcopy(runtime_draft["kit"])
    kit_with_evidence["validation_metadata"]["mechanism_scenarios"] = [evidence]

    saved_evidence = client.put(
        f"/api/combat-designer/drafts/{runtime_draft['draft_id']}",
        json={"expected_revision": runtime_draft["revision"], "kit": kit_with_evidence},
    )
    assert saved_evidence.status_code == 200, saved_evidence.text
    evidence_draft = saved_evidence.json()

    evaluation = client.post("/api/combat-designer/evaluate", json={"kit": evidence_draft["kit"]})
    assert evaluation.status_code == 200, evaluation.text
    verified = evaluation.json()
    assert verified["mechanism_verification"]["status"] == "MECHANISM_VERIFIED", json.dumps(verified["mechanism_verification"], ensure_ascii=False, indent=2)
    assert verified["mechanism_verification"]["verified"] is True
    assert verified["review_state"] == "VALIDATED", json.dumps(verified["findings"], ensure_ascii=False)
    assert "draft" not in verified
    assert client.get(f"/api/combat-designer/drafts/{runtime_draft['draft_id']}").json()["revision"] == evidence_draft["revision"]

    saved_review = client.post(
        f"/api/combat-designer/drafts/{runtime_draft['draft_id']}/review",
        json={"expected_revision": evidence_draft["revision"]},
    )
    assert saved_review.status_code == 200, saved_review.text
    verified = saved_review.json()
    assert verified["mechanism_verification"]["verified"] is True
    authoring = client.get(
        f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}"
    ).json()
    assert authoring["runtime_status"] == "VERIFIED"
    assert authoring["canon_publication_status"] == "NOT_PUBLISHED"
    assert authoring["runtime_candidate"]["draft_id"] == runtime_draft["draft_id"]
    reviewed = verified["draft"]
    preview = client.post(
        f"/api/combat-designer/drafts/{reviewed['draft_id']}/writeback-preview",
        json={"expected_revision": reviewed["revision"]},
    )
    assert preview.status_code == 200, preview.text
    written = client.post(
        f"/api/combat-designer/drafts/{reviewed['draft_id']}/writeback",
        json={"expected_revision": reviewed["revision"], "confirmation": "CONFIRM_COMBAT_SKILLKIT_V2_CANON_WRITEBACK"},
    )
    assert written.status_code == 200, written.text
    reread = client.get(f"/api/combat-designer/characters/{character.character_id}").json()
    assert reread["kit"]["authoring_source"] == runtime_draft["kit"]["authoring_source"]
    checked = client.post("/api/combat-designer/evaluate", json={"kit": reread["kit"]})
    assert checked.status_code == 200, checked.text
    assert checked.json()["mechanism_verification"]["verified"] is True, checked.json()["mechanism_verification"]
    published = client.get(f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}").json()
    assert published["runtime_status"] == "VERIFIED"
    assert published["canon_publication_status"] == "RUNTIME_KIT_WRITTEN"
    assert published["source_compatibility"]["formal_design_association"] == "THIS_DRAFT"
    assert published["source_compatibility"]["skill_design_status"] == "CANON_FINALIZED"
    assert client.get(f"/api/combat-designer/drafts/{reviewed['draft_id']}").json()["canon_publication_status"] == "RUNTIME_KIT_WRITTEN"
    forged = copy.deepcopy(reread["kit"])
    forged["skills"]["e"]["name"] += "伪造"
    rejected = client.post("/api/combat-designer/evaluate", json={"kit": forged})
    assert rejected.status_code == 409

    # Retirement preserves the verified artifact but removes its active publication.
    canon_path = tmp_path / "canon-data" / "characters" / "characters.yaml"
    registry = yaml.safe_load(canon_path.read_text(encoding="utf-8"))
    profile = registry["characters"][0]["combat"]
    source = reread["kit"]["authoring_source"]
    # A new creative revision can keep the design and draft IDs of an older kit.
    profile["creative_design"] = {
        "status": "CREATIVE_FINALIZED", "design_id": source["design_id"],
        "source_authoring_draft_id": source["authoring_draft_id"],
        "content_version": source["content_version"], "content_digest": source["content_digest"],
    }
    runtime_url = f"/api/combat-designer/drafts/{reviewed['draft_id']}"
    canon_path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    assert client.get(runtime_url).json()["canon_publication_status"] == "RUNTIME_KIT_WRITTEN"
    profile["creative_design"]["content_version"] += 1
    canon_path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    assert client.get(runtime_url).json()["canon_publication_status"] == "NOT_PUBLISHED"
    profile["creative_design"]["content_version"] = source["content_version"]
    profile["creative_design"]["content_digest"] = "f" * 64
    canon_path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    assert client.get(runtime_url).json()["canon_publication_status"] == "NOT_PUBLISHED"
    profile["retired_skill_design_id"] = source["design_id"]
    canon_path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    retired = client.get(f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}").json()
    assert retired["source_compatibility"]["skill_design_status"] == "REDESIGN_REQUIRED"
    assert retired["source_compatibility"]["formal_design_association"] == "NO_FORMAL_DESIGN"
    assert retired["runtime_candidate"]["canon_written"] is False
    assert retired["canon_publication_status"] == "NOT_PUBLISHED"
    runtime = client.get(f"/api/combat-designer/drafts/{reviewed['draft_id']}").json()
    assert runtime["canon_publication_status"] == "NOT_PUBLISHED"


def test_runtime_compile_failure_preserves_the_finalized_design(tmp_path, monkeypatch):
    """A compiler GAP is not a creative rollback and never writes Canon."""
    from character_intelligence.combat_skillkit_creative_ir import CreativeIRValidationError
    from web.services import combat_designer as service_module

    client, _adapter, _database, _character, _run, record = _authoring_finalization_app(
        tmp_path, executable_program=True,
    )
    path = f"/api/combat-designer/authoring-drafts/{record.draft_id}"
    finalized = client.post(path + "/finalize", json={"expected_revision": record.revision})
    assert finalized.status_code == 200, finalized.text
    before = client.get(path).json()
    canon_path = tmp_path / "canon-data/characters/characters.yaml"
    canon_before = canon_path.read_bytes()

    def unavailable_compilation(*args, **kwargs):
        raise CreativeIRValidationError("RUNTIME_GAP", ["mechanic_program.rules"])

    monkeypatch.setattr(service_module, "compile_creative_ir_to_skillkit_v2", unavailable_compilation)
    failed = client.post(path + "/compile", json={"expected_revision": before["revision"]})
    assert failed.status_code == 422
    assert failed.json()["error"]["details"]["reason_code"] == "RUNTIME_GAP"
    after = client.get(path).json()
    assert after["draft"] == before["draft"]
    assert after["revision"] == before["revision"]
    assert after["creative_status"] == "FINALIZED"
    assert after["runtime_candidate"] is None
    assert after["canon_publication_status"] == "NOT_PUBLISHED"
    assert canon_path.read_bytes() == canon_before


def test_publish_creative_design_writes_separate_canon_block_without_faking_runtime_verification(tmp_path):
    client, adapter, _database_path, character, _run_id, draft_record = _authoring_finalization_app(tmp_path)
    canon_path = tmp_path / "canon-data" / "characters" / "characters.yaml"
    original_canon = canon_path.read_bytes()
    base = f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}"

    # Must be finalized first.
    unfinalized = client.post(
        f"{base}/publish-creative-design",
        json={
            "expected_revision": draft_record.revision,
            "confirmation": "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK",
        },
    )
    assert unfinalized.status_code == 409
    assert canon_path.read_bytes() == original_canon

    finalized = client.post(
        f"{base}/finalize",
        json={"expected_revision": draft_record.revision, "accept_runtime_gaps": True},
    )
    assert finalized.status_code == 200, finalized.text
    fin_body = finalized.json()

    # Must carry explicit confirmation.
    bad_confirm = client.post(
        f"{base}/publish-creative-design",
        json={"expected_revision": fin_body["revision"], "confirmation": "WRONG"},
    )
    assert bad_confirm.status_code == 422
    assert canon_path.read_bytes() == original_canon

    # Explicit confirmation writes combat.creative_design only, never skillkit_v2.
    published = client.post(
        f"{base}/publish-creative-design",
        json={
            "expected_revision": fin_body["revision"],
            "confirmation": "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK",
        },
    )
    assert published.status_code == 200, published.text
    pub_body = published.json()
    assert pub_body["canon_publication_status"] == "CREATIVE_DESIGN_WRITTEN"
    assert pub_body["creative_finalized"] is True

    reloaded_char = adapter.get_character(character.character_id)
    assert reloaded_char.creative_design is not None
    assert reloaded_char.creative_design["schema_version"] == "combat-creative-design-canon/1.0"
    assert reloaded_char.creative_design["status"] == "CREATIVE_FINALIZED"
    assert reloaded_char.creative_design["runtime_status"] == "NOT_VERIFIED"
    assert reloaded_char.creative_design["source_authoring_draft_id"] == draft_record.draft_id
    roster = client.get("/api/combat-designer/characters")
    assert roster.status_code == 200
    entry = next(row for row in roster.json()["characters"] if row["character_id"] == character.character_id)
    assert entry["skill_design_status"] == "CANON_FINALIZED"
    assert entry["published_design_draft_id"] == draft_record.draft_id
    assert len(reloaded_char.creative_design["constellations"]) == 6
    assert reloaded_char.creative_design["numeric"]["values"]
    assert reloaded_char.kit["combat_identity"] == pub_body["draft"]["combat_identity"]
    # Formal skillkit_v2 was NOT written or faked.
    parsed_yaml = yaml.safe_load(canon_path.read_text(encoding="utf-8"))
    char_entry = next(item for item in parsed_yaml["characters"] if item["id"] == character.character_id)
    assert "creative_design" in char_entry["combat"]
    assert "skillkit_v2" not in char_entry["combat"]

    reopened = client.get(base).json()
    assert reopened["source_compatibility"]["skill_design_status"] == entry["skill_design_status"]
    assert reopened["source_compatibility"]["formal_design_association"] == "THIS_DRAFT"
    assert reopened["source_compatibility"]["formal_design_source_draft_id"] == draft_record.draft_id
    assert reopened["canon_publication_status"] == "CREATIVE_DESIGN_WRITTEN"
    changed = copy.deepcopy(reopened["draft"])
    changed["skills"]["e"]["name"] = "尚未发布的新版 E"
    saved = client.put(base, json={
        "expected_revision": reopened["revision"], "base_draft": reopened["draft"], "draft": changed,
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["source_compatibility"]["formal_design_association"] == "OTHER_REVISION"
    assert saved.json()["canon_publication_status"] == "NOT_PUBLISHED"
    assert client.get(base).json()["source_compatibility"] == saved.json()["source_compatibility"]


@pytest.mark.parametrize("edit_skill_after_publication", [False, True])
def test_creative_design_filled_identity_is_not_an_external_profile_conflict(tmp_path, edit_skill_after_publication):
    client, adapter, _, character, _, record = _authoring_finalization_app(
        tmp_path, unresolved_identity=True,
    )
    assert set(character.kit["combat_identity"].values()) == {"unresolved"}
    base = f"/api/combat-designer/authoring-drafts/{record.draft_id}"
    finalized = client.post(
        f"{base}/finalize",
        json={"expected_revision": record.revision, "accept_runtime_gaps": True},
    )
    assert finalized.status_code == 200, finalized.text
    published = client.post(f"{base}/publish-creative-design", json={
        "expected_revision": finalized.json()["revision"],
        "confirmation": "CONFIRM_COMBAT_CREATIVE_DESIGN_CANON_WRITEBACK",
    })
    assert published.status_code == 200, published.text
    assert published.json()["source_compatibility"]["changed_fields"] == []
    assert adapter.get_character(character.character_id).kit["combat_identity"] == record.payload["combat_identity"]

    # The registry fingerprint also changes when another character is edited.
    path = tmp_path / "canon-data" / "characters" / "characters.yaml"
    registry = yaml.safe_load(path.read_text(encoding="utf-8"))
    registry["characters"][1]["personality"] = ["沉稳"]
    path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    source = client.get(base).json()["source_compatibility"]
    assert source["draft_source_matches_current"] is False
    assert source["status"] == "SOURCE_VERSION_CHANGED"
    assert source["changed_fields"] == []
    assert source["formal_design_association"] == "THIS_DRAFT"
    assert source["can_reassociate"] is False

    if edit_skill_after_publication:
        # Changing a skill makes a new draft revision, not a new character identity.
        current = client.get(base).json()
        changed = copy.deepcopy(current["draft"])
        changed["skills"]["e"]["name"] = "新版技能"
        saved = client.put(base, json={
            "expected_revision": current["revision"], "base_draft": current["draft"], "draft": changed,
        })
        assert saved.status_code == 200, saved.text
        revised = saved.json()["source_compatibility"]
        assert revised["formal_design_association"] == "OTHER_REVISION"
        assert revised["status"] == "SOURCE_VERSION_CHANGED"
        assert revised["changed_fields"] == []
        assert revised["can_reassociate"] is False
        assert saved.json()["canon_publication_status"] == "NOT_PUBLISHED"

    # A concrete, conflicting Canon value must still override the published fallback.
    profile = registry["characters"][0]["combat"]
    profile["element"] = "frost"
    path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    conflict = client.get(base).json()["source_compatibility"]
    assert conflict["status"] == "PROFILE_CONFLICT"
    assert conflict["changed_fields"] == [{"field_path": "combat_identity.element", "change_kind": "CHANGED"}]
    assert conflict["can_reassociate"] is False

    profile["retired_skill_design_id"] = profile["creative_design"]["design_id"]
    path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    retired = client.get(base).json()
    assert retired["canon_publication_status"] == "NOT_PUBLISHED"
    assert retired["source_compatibility"]["skill_design_status"] == "REDESIGN_REQUIRED"
    assert retired["source_compatibility"]["formal_design_association"] == "NO_FORMAL_DESIGN"
    assert retired["source_compatibility"]["formal_design_id"] is None
    assert adapter.get_character(character.character_id).kit["combat_identity"]["team_role"] == "unresolved"


def test_explicit_runtime_gap_ack_is_required_but_does_not_bypass_typed_structure(tmp_path):
    client, _adapter, database_path, _character, _run_id, draft_record = _authoring_finalization_app(tmp_path)
    registry_path = tmp_path / "canon-data" / "characters" / "characters.yaml"
    original_canon = registry_path.read_bytes()
    path = f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}/finalize"

    missing_ack = client.post(path, json={"expected_revision": draft_record.revision})
    assert missing_ack.status_code == 422
    assert missing_ack.json()["error"]["code"] == "COMBAT_AUTHORING_RUNTIME_GAP_ACK_REQUIRED"
    assert missing_ack.json()["error"]["details"]["runtime_gaps"]
    unchanged = client.get(f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}").json()
    assert unchanged["revision"] == draft_record.revision
    assert unchanged["creative_finalized"] is False

    with PersistenceUnitOfWork(database_path) as unit:
        current = unit.combat_skillkit_drafts.get(draft_record.draft_id)
        broken = copy.deepcopy(current.payload)
        broken["skills"]["e"]["typed_mechanic"] = None
        broken["skills"]["e"]["mechanic_binding_fingerprint"] = None
        unit.combat_skillkit_drafts.update(
            current.draft_id,
            current.revision,
            payload=broken,
            source_fingerprint=current.source_fingerprint,
        )
    stale_typed = client.post(
        path,
        json={"expected_revision": draft_record.revision + 1, "accept_runtime_gaps": True},
    )
    assert stale_typed.status_code == 422
    issues = stale_typed.json()["error"]["details"]["issues"]
    assert any(issue["rule_code"] == "TYPED_MECHANIC_SOURCE_MISSING" for issue in issues)
    assert registry_path.read_bytes() == original_canon


def test_authoring_formal_association_accepts_legacy_snapshot_without_new_optional_fields(tmp_path):
    """A legacy snapshot digest remains authoritative after optional IR fields are added."""

    _client, _adapter, _database_path, _character, _run_id, draft_record = (
        _authoring_finalization_app(tmp_path)
    )
    payload = copy.deepcopy(draft_record.payload)
    for constellation in payload["numeric"]["constellations"]:
        constellation.pop("progression_modifiers", None)
    snapshot = {
        key: copy.deepcopy(value)
        for key, value in payload.items()
        if key not in {"source_artifact_id", "finalization", "creative_brief"}
    }
    legacy_digest = _content_sha256(snapshot)
    payload["finalization"] = {
        "status": "FINALIZED",
        "finalized_at": "2026-10-29T13:04:46.625703+00:00",
        "finalized_revision": 29,
        "source_revision": 28,
        "design_id": "combat-design-legacy-snapshot",
        "content_version": 1,
        "content_digest": legacy_digest,
    }
    record = SimpleNamespace(
        draft_id=draft_record.draft_id,
        revision=29,
        payload=payload,
    )
    normalized = CombatAuthoringDraftV1.model_validate(payload)
    assert _content_sha256(_authoring_canon_snapshot(normalized)) != legacy_digest
    formal_kit = {
        "authoring_design": {
            "status": "CANON_FINALIZED",
            "source_authoring_draft_id": draft_record.draft_id,
            "source_authoring_revision": 28,
            "content_digest": legacy_digest,
        }
    }

    assert _authoring_draft_matches_formal_design(record, formal_kit) is True


def test_authoring_finalization_never_calls_canon_atomic_writer(tmp_path, monkeypatch):
    client, _adapter, _database_path, _character, run_id, draft_record = _authoring_finalization_app(tmp_path)
    registry_path = tmp_path / "canon-data" / "characters" / "characters.yaml"
    original = registry_path.read_bytes()

    def fail_atomic_write(*_args, **_kwargs):
        raise AssertionError("creative finalization must not call the Canon writer")

    with monkeypatch.context() as patcher:
        patcher.setattr(combat_world_module, "_atomic_write", fail_atomic_write)
        finalized = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/finalize",
            json={"expected_revision": draft_record.revision, "accept_runtime_gaps": True},
        )
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()["creative_finalized"] is True
    assert finalized.json()["canon_finalized"] is False
    assert registry_path.read_bytes() == original
    stored = client.get(
        f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}"
    ).json()
    assert stored["creative_finalized"] is True
    assert stored["draft"]["finalization"]["status"] == "FINALIZED"


@pytest.mark.combat_browser
@pytest.mark.skipif(
    os.environ.get("COMBAT_AUTHORING_PHASE3_BROWSER") != "1",
    reason="Requires the isolated Combat browser frontend",
)
def test_authoring_finalization_and_runtime_status_are_distinct_in_browser(tmp_path, combat_browser_url):
    """Use real UI clicks while all data requests stay in temporary TestClient state."""
    from playwright.sync_api import expect, sync_playwright

    client, _adapter, _database_path, character, _run_id, draft_record = (
        _authoring_finalization_app(tmp_path)
    )
    canon_path = tmp_path / "canon-data" / "characters" / "characters.yaml"
    canon_before = canon_path.read_bytes()
    request_paths: list[tuple[str, str]] = []
    client.__enter__()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1600, "height": 1100})

            def route_api(route):
                request = route.request
                path = "/api/" + request.url.split("/api/", 1)[1]
                request_paths.append((request.method, path))
                if path == "/api/settings/llm":
                    route.fulfill(json={
                        "schema_version": "web-llm-provider-settings/0.1",
                        "configuration_source": "user_settings",
                        "configuration_status": "ready",
                        "provider": "fake",
                        "model": "offline-fake",
                        "base_url": "http://fake.invalid",
                        "api_key_configured": False,
                        "api_key_masked": None,
                        "credential_source": "none",
                        "providers": [],
                        "error_code": None,
                    })
                    return
                response = client.request(
                    request.method,
                    path,
                    content=request.post_data_buffer,
                    headers={"Content-Type": "application/json"},
                )
                route.fulfill(
                    status=response.status_code,
                    body=response.content,
                    content_type="application/json",
                )

            page.route("**/api/**", route_api)
            page.goto(
                combat_browser_url(
                    f"/skills?character_id={character.character_id}&draft_id={draft_record.draft_id}"
                )
            )

            editor = page.get_by_label("可编辑创作草稿")
            try:
                expect(editor).to_be_visible(timeout=30000)
            except AssertionError as error:
                raise AssertionError(f"Authoring Draft UI did not load; API requests: {request_paths}") from error
            status = editor.get_by_label("完整角色设计审核")
            expect(status).to_contain_text("草稿已保存 · 可创作定稿")
            expect(status.get_by_role("checkbox")).to_be_visible()
            status.get_by_role("checkbox").check()

            with page.expect_response(
                lambda response: response.request.method == "POST"
                and response.url.endswith(
                    f"/authoring-drafts/{draft_record.draft_id}/finalize"
                ),
                timeout=15000,
            ) as finalize_response:
                status.get_by_role("button", name="确认创作定稿").click()
            assert finalize_response.value.ok, finalize_response.value.text()
            expect(status).to_contain_text("创作已定稿")
            expect(status).to_contain_text("Runtime 状态：尚未编译或验证")
            assert canon_path.read_bytes() == canon_before

            status.get_by_text("高级操作 · Runtime 候选", exact=True).click()

            with page.expect_response(
                lambda response: response.request.method == "POST"
                and response.url.endswith(
                    f"/authoring-drafts/{draft_record.draft_id}/compile"
                ),
                timeout=15000,
            ) as compile_response:
                status.get_by_role("button", name="编译为 Runtime 候选").click()
            assert compile_response.value.ok, compile_response.value.text()
            expect(status).to_contain_text("候选已编译，尚未验证")
            expect(status.get_by_role("button", name="打开 Runtime 验证")).to_be_visible()
            candidate_id = client.get(
                f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}"
            ).json()["runtime_candidate"]["draft_id"]
            expect(status).to_contain_text(candidate_id)
            assert canon_path.read_bytes() == canon_before

            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            status = editor.get_by_label("完整角色设计审核")
            expect(status).to_contain_text("创作已定稿")
            expect(status).to_contain_text("候选已编译，尚未验证")
            expect(status).to_contain_text(candidate_id)
            assert (
                "POST",
                f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}/finalize",
            ) in request_paths
            assert (
                "POST",
                f"/api/combat-designer/authoring-drafts/{draft_record.draft_id}/compile",
            ) in request_paths
            assert canon_path.read_bytes() == canon_before
            browser.close()
    finally:
        client.__exit__(None, None, None)


def test_protagonist_loop_consumes_seam_once_and_triggers_single_afterglow(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    protagonist = adapter.get_character("player_defined_protagonist").kit
    frost = adapter.get_character("char_frost").kit
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)
    events = [
        {"at_ms": 0, "kind": "use_skill", "actor_id": protagonist["character_id"], "skill_id": "e", "source_action_id": "e_1", "target_id": "dummy"},
        {"at_ms": 350, "kind": "direct_hit", "source_action_id": "e_1", "target_id": "dummy", "legal": True, "cause_damage_id": "damage_e_1"},
        {"at_ms": 351, "kind": "use_skill", "actor_id": protagonist["character_id"], "skill_id": "e", "source_action_id": "e_2", "target_id": "dummy"},
        {"at_ms": 701, "kind": "direct_hit", "source_action_id": "e_2", "target_id": "dummy", "legal": True, "cause_damage_id": "damage_e_2"},
        {"at_ms": 702, "kind": "use_skill", "actor_id": protagonist["character_id"], "skill_id": "q", "source_action_id": "q_1", "target_id": "dummy"},
        {"at_ms": 1252, "kind": "direct_hit", "source_action_id": "q_1", "target_id": "dummy", "legal": True, "cause_damage_id": "damage_q_1"},
        {"at_ms": 1300, "kind": "support_switch", "actor_id": frost["character_id"], "source_action_id": "frost_support", "target_id": "dummy", "cause_damage_id": "damage_frost_support"},
    ]
    result = service.simulate({
        "kits": [protagonist, frost], "events": events,
        "team_rules": {"support_meter_cost": 100}, "initial_active_actor_id": protagonist["character_id"],
        "initial_support_meter": 0, "constellations": {protagonist["character_id"]: 0},
    })
    hits = [item for item in result["events"] if item["kind"] == "direct_hit"]
    assert [item["resource_gain"]["support_meter"] for item in hits[:3]] == [30, 40, 30]
    support_event = result["events"][-1]
    assert sum(1 for item in support_event["damage"] if item.get("effect_id", "").endswith("afterglow")) == 1
    assert result["support_meter"]["value"] == 0
    assert "afterglow" not in result["states"]


def test_severine_axis_modes_require_mark_and_real_reaction_evidence_for_c6(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    axis = adapter.get_character("char_axis").kit
    protagonist = adapter.get_character("player_defined_protagonist").kit
    frost = copy.deepcopy(adapter.get_character("char_frost").kit)
    frost["character_id"] = "frost_entry_actor"
    frost["display_name"] = "凝霜切入角色"
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)
    events = [
        {"at_ms": 0, "kind": "use_skill", "actor_id": axis["character_id"], "skill_id": "e", "source_action_id": "axis_e", "target_id": "enemy_1"},
        {"at_ms": 450, "kind": "direct_hit", "source_action_id": "axis_e", "target_id": "enemy_1", "legal": True, "cause_damage_id": "axis_e_damage"},
        {"at_ms": 500, "kind": "use_skill", "actor_id": axis["character_id"], "skill_id": "q", "mode": "tap", "source_action_id": "axis_q", "target_id": "enemy_1"},
        {"at_ms": 1050, "kind": "direct_hit", "source_action_id": "axis_q", "target_id": "enemy_1", "legal": True, "cause_damage_id": "axis_q_damage"},
        {"at_ms": 1100, "kind": "switch", "actor_id": protagonist["character_id"]},
        {"at_ms": 1101, "kind": "use_skill", "actor_id": protagonist["character_id"], "skill_id": "e", "source_action_id": "protagonist_e", "target_id": "enemy_1"},
        {"at_ms": 1451, "kind": "direct_hit", "source_action_id": "protagonist_e", "target_id": "enemy_1", "legal": True, "cause_damage_id": "protagonist_e_damage"},
        {"at_ms": 1452, "kind": "reaction", "actor_id": protagonist["character_id"], "reaction_id": "crystal_candidate", "rule_version": "experiment/crystal-candidate-v1", "rule_source_id": "crystal-rule-test", "source_action_id": "protagonist_e", "cause_damage_id": "protagonist_e_damage", "target_id": "enemy_1"},
        {"at_ms": 1500, "kind": "support_switch", "actor_id": frost["character_id"], "source_action_id": "frost_support", "target_id": "enemy_1"},
    ]
    result = service.simulate({
        "kits": [axis, protagonist, frost], "events": events,
        "team_rules": {"support_meter_cap": 100, "support_meter_cost": 100, "reaction_rule_version": "experiment/crystal-candidate-v1", "allowed_reaction_rule_ids": ["crystal-rule-test"]},
        "initial_active_actor_id": axis["character_id"], "initial_support_meter": 100,
        "constellations": {axis["character_id"]: 6, protagonist["character_id"]: 0, frost["character_id"]: 0},
    })
    assert result["events"][3]["axis_state"]["mode"] == "tap"
    assert result["events"][6]["axis_event"] == "FIRST_BEAT"
    assert any(
        item.get("bonus_key") == "quick_first" and item["damage_bonus_percent"] == 32.0
        for item in result["events"][6]["damage"]
    )
    assert result["events"][7]["outcome"] == "EXPERIMENTAL"
    assert result["events"][7]["damage_bonus"][0]["bonus_key"] == "crystallize_harmony"
    assert result["events"][8]["axis_event"] == "SECOND_BEAT"
    assert any(
        item.get("bonus_key") == "quick_second" and item["damage_bonus_percent"] == 80.0
        for item in result["events"][8]["damage"]
    )
    assert any(item["effect_id"] == "c6-followup" for item in result["events"][8]["damage"])
    assert "axis" not in result["states"]

    without_reaction = service.simulate({
        "kits": [axis, protagonist, frost],
        "events": [event for event in events if event["kind"] != "reaction"],
        "team_rules": {"support_meter_cap": 100, "support_meter_cost": 100},
        "initial_active_actor_id": axis["character_id"],
        "initial_support_meter": 100,
        "constellations": {axis["character_id"]: 6, protagonist["character_id"]: 0, frost["character_id"]: 0},
    })
    first_without_reaction = next(
        item for item in without_reaction["events"] if item.get("axis_event") == "FIRST_BEAT"
    )
    second_without_reaction = next(
        item for item in without_reaction["events"] if item.get("axis_event") == "SECOND_BEAT"
    )
    assert any(item.get("bonus_key") == "quick_first" for item in first_without_reaction["damage"])
    assert any(item.get("bonus_key") == "quick_second" for item in second_without_reaction["damage"])
    assert not any(
        bonus.get("bonus_key") == "crystallize_harmony"
        for item in without_reaction["events"]
        for bonus in item.get("damage_bonus", []) + item.get("damage", [])
    )
    assert not any(
        damage.get("effect_id") == "c6-followup"
        for item in without_reaction["events"]
        for damage in item.get("damage", [])
    )


def test_stage_b_c_compiler_output_executes_axis_and_c6_events(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    axis_base = adapter.get_character("char_axis").kit
    axis_base["_numeric_growth_curve_snapshot"] = {
        "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
        "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
    }
    concept = _creative_concept_v2(severine=True)
    from character_intelligence.combat_skillkit_creative_ir import (
        CombatSkillKitMechanicIRV2, CreativeIRValidationError,
        validate_mechanics_against_concept,
    )
    # This regression covers the existing legacy axis/C6 consumer. The Generic
    # candidate is checked separately and cannot inherit legacy execution proof.
    legacy_mechanics = _creative_mechanics_v2(severine=True, has_r=True)
    with pytest.raises(CreativeIRValidationError) as unsupported:
        validate_mechanics_against_concept(concept, legacy_mechanics)
    assert any(
        issue["field_path"] == "skills.passive.actions[0].machine_event"
        and issue["rule_code"] == "ACTION_EVENT_UNSUPPORTED"
        for issue in unsupported.value.details["issues"]
    )
    mechanics_payload = legacy_mechanics.model_dump(mode="json")
    # Preserve the unsupported passive idea as an explicit GAP. It must not
    # masquerade as an executable state producer while testing the legal axis.
    passive_action = mechanics_payload["skills"]["passive"]["actions"][0]
    passive_action["machine_event"] = None
    passive_action["detail"] = "Runtime GAP：被动支援入场建立交接状态缺少事件消费者。"
    mechanics = CombatSkillKitMechanicIRV2.model_validate(mechanics_payload)
    numeric = _creative_numeric(concept, mechanics)
    axis = compile_creative_ir_to_skillkit_v2(
        concept, mechanics, numeric, base_kit=axis_base
    )
    assert axis.execution_backend == "generic"
    assert axis.mechanic_program is not None
    assert evaluate_combat_skillkit(axis)["mechanism_verification"]["verified"] is False
    # The legacy projection below exercises its historical axis/C6 rules only;
    # it is never submitted as a verified candidate or used for Canon writeback.
    axis = axis.model_copy(update={"execution_backend": "legacy", "mechanic_program": None})
    assert axis.skills["passive"].source_details["mechanism_execution_status"] == "STRUCTURED_NOT_EXECUTABLE"
    protagonist = adapter.get_character("player_defined_protagonist").kit
    frost = copy.deepcopy(adapter.get_character("char_frost").kit)
    frost["character_id"] = "frost_entry_actor"
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)
    events = [
        {"at_ms": 0, "kind": "use_skill", "actor_id": axis.character_id, "skill_id": "e", "source_action_id": "generated_e", "target_id": "enemy_1"},
        {"at_ms": 350, "kind": "direct_hit", "source_action_id": "generated_e", "target_id": "enemy_1", "legal": True, "cause_damage_id": "generated_e_hit"},
        {"at_ms": 500, "kind": "use_skill", "actor_id": axis.character_id, "skill_id": "q", "mode": "抢轴", "source_action_id": "generated_q", "target_id": "enemy_1"},
        {"at_ms": 1050, "kind": "direct_hit", "source_action_id": "generated_q", "target_id": "enemy_1", "legal": True, "cause_damage_id": "generated_q_hit"},
        {"at_ms": 1100, "kind": "switch", "actor_id": protagonist["character_id"]},
        {"at_ms": 1101, "kind": "use_skill", "actor_id": protagonist["character_id"], "skill_id": "e", "source_action_id": "partner_e", "target_id": "enemy_1"},
        {"at_ms": 1451, "kind": "direct_hit", "source_action_id": "partner_e", "target_id": "enemy_1", "legal": True, "cause_damage_id": "partner_e_hit"},
        {"at_ms": 1452, "kind": "reaction", "actor_id": protagonist["character_id"], "reaction_id": "candidate", "rule_version": "experiment/crystal-candidate-v1", "rule_source_id": "crystal-rule-test", "source_action_id": "partner_e", "cause_damage_id": "partner_e_hit", "target_id": "enemy_1"},
        {"at_ms": 1500, "kind": "support_switch", "actor_id": frost["character_id"], "source_action_id": "frost_support", "target_id": "enemy_1", "cause_damage_id": "frost_support_hit"},
    ]
    result = service.simulate({
        "kits": [axis.model_dump(mode="json"), protagonist, frost],
        "events": events,
        "team_rules": {
            "support_meter_cap": 100,
            "support_meter_cost": 0,
            "reaction_rule_version": "experiment/crystal-candidate-v1",
            "allowed_reaction_rule_ids": ["crystal-rule-test"],
        },
        "initial_active_actor_id": axis.character_id,
        "initial_support_meter": 100,
        "constellations": {
            axis.character_id: 6,
            protagonist["character_id"]: 0,
            frost["character_id"]: 0,
        },
    })

    assert axis.constellations[0]["execution_status"] == "STRUCTURED_AND_CONSUMED"
    assert axis.constellations[1]["combat_modifiers"]["axis"]["target_reassignment_on_target_invalidated"] is True
    assert axis.constellations[4]["execution_status"] == "STRUCTURED_AND_CONSUMED"
    assert axis.constellations[5]["execution_status"] == "STRUCTURED_AND_CONSUMED"
    assert "axis_state" in result["events"][2], json.dumps(result["events"][:3], ensure_ascii=False)
    assert result["events"][2]["axis_state"]["mode"] == "抢轴"
    assert result["events"][2]["axis_state"]["maximum_gap_seconds"] == 11.0
    assert result["events"][6]["axis_event"] == "FIRST_BEAT"
    assert result["events"][7]["outcome"] == "EXPERIMENTAL"
    assert result["events"][8]["axis_event"] == "SECOND_BEAT"
    assert any(item["effect_id"] == "c6-followup" for item in result["events"][8]["damage"])

    c2_result = service.simulate({
        "kits": [axis.model_dump(mode="json")],
        "events": [
            events[0],
            events[1],
            events[2],
            events[3],
            {"at_ms": 1100, "kind": "target_invalidated", "target_id": "enemy_1", "replacement_target_id": "enemy_2"},
        ],
        "team_rules": {"support_meter_cap": 100, "support_meter_cost": 0},
        "initial_active_actor_id": axis.character_id,
        "initial_support_meter": 100,
        "constellations": {axis.character_id: 2},
    })
    assert c2_result["events"][-1]["new_target_id"] == "enemy_2"
    assert c2_result["states"]["axis"]["reassigned"] is True

    c5_result = service.simulate({
        "kits": [axis.model_dump(mode="json")],
        "events": [
            events[0],
            events[1],
            {"at_ms": 500, "kind": "use_skill", "actor_id": axis.character_id, "skill_id": "q", "mode": "稳轴", "source_action_id": "steady_q", "target_id": "enemy_1"},
        ],
        "team_rules": {"support_meter_cap": 100, "support_meter_cost": 0},
        "initial_active_actor_id": axis.character_id,
        "initial_support_meter": 100,
        "constellations": {axis.character_id: 5},
    })
    assert c5_result["states"]["axis"]["first_beat_deadline_ms"] == 2500


def test_mahiru_ir_tracks_resource_and_state_but_marks_unsupported_timing_features(tmp_path):
    concept = _creative_concept_v2()
    mechanics = _creative_mechanics_v2()
    numeric = _creative_numeric(concept, mechanics)
    from character_intelligence.combat_skillkit_creative_ir import build_numeric_targets

    # This focused trace uses Basic Attack to fill the declared cap before Q;
    # keep E's independent gain at zero so the synthetic input stays legal.
    for target in build_numeric_targets(concept, mechanics):
        if target.key.startswith("resource_e_"):
            numeric.values[target.key] = Decimal("0")
    kit = compile_creative_ir_to_skillkit_v2(
        concept, mechanics, numeric, base_kit=_creative_base_kit()
    )
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db")
    events = [
        {"at_ms": 0, "kind": "use_skill", "actor_id": kit.character_id, "skill_id": "basic_attack", "source_action_id": "normal_1", "target_id": "enemy_1"},
        {"at_ms": 100, "kind": "direct_hit", "source_action_id": "normal_1", "target_id": "enemy_1", "legal": True, "cause_damage_id": "normal_hit"},
        {"at_ms": 200, "kind": "use_skill", "actor_id": kit.character_id, "skill_id": "e", "source_action_id": "mahiru_e", "target_id": "enemy_1"},
        {"at_ms": 550, "kind": "direct_hit", "source_action_id": "mahiru_e", "target_id": "enemy_1", "legal": True, "cause_damage_id": "mahiru_e_hit"},
        {"at_ms": 700, "kind": "use_skill", "actor_id": kit.character_id, "skill_id": "q", "source_action_id": "mahiru_q", "target_id": "enemy_1"},
        {"at_ms": 1250, "kind": "direct_hit", "source_action_id": "mahiru_q", "target_id": "enemy_1", "legal": True, "cause_damage_id": "mahiru_q_hit"},
    ]
    result = service.simulate({
        "kits": [kit.model_dump(mode="json")],
        "events": events,
        "team_rules": {
            "support_meter_cap": 100,
            "support_meter_cost": 0,
            "resource_values": {kit.character_id: {"frost_momentum": 0}},
        },
        "initial_active_actor_id": kit.character_id,
        "initial_support_meter": 0,
        "constellations": {kit.character_id: 0},
    })

    json.dumps(result, ensure_ascii=False)
    assert result["status"] == "COMPLETED"
    trace = result["generic_mechanic"]["traces_by_actor"][kit.character_id]
    assert trace["resources_by_actor"][kit.character_id]["frost_momentum"] == 0
    assert trace["execution_evidence"]["rejected_operations"] == 0
    assert any(
        item["effect_type"] == "state_apply"
        and item["state_id"] == "frost_line"
        and item["source"]["skill_slot"] == "e"
        for item in trace["effects"]
    )
    assert any(
        item["effect_type"] == "state_consume"
        and item["state_id"] == "frost_line"
        and item["source"]["skill_slot"] == "q"
        for item in trace["effects"]
    )
    execution = kit.validation_metadata["mechanism_execution"]
    assert execution["status"] == "STRUCTURED_NOT_EXECUTABLE"
    assert kit.mechanic_program is not None
    bound_features = {binding.feature_id for binding in kit.mechanic_program.feature_bindings}
    assert {"resource_tracking", "state_lifecycle"} <= bound_features
    assert execution["unsupported_features"] == [
        "delayed_settlement", "offbeat_timing", "ordered_sampling"
    ]
    evaluation = service.evaluate(kit.model_dump(mode="json"))
    mechanism_finding = next(
        item for item in evaluation["findings"]
        if item["code"] == "MECHANISM_VERIFICATION_REQUIRED"
    )
    assert evaluation["review_state"] == "REVIEW_REQUIRED"
    assert mechanism_finding["blocking"] is True
    assert evaluation["mechanism_verification"]["verified"] is False


def test_axis_structured_constellation_modifiers_change_only_the_selected_mode(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    base_axis = adapter.get_character("char_axis").kit
    protagonist = adapter.get_character("player_defined_protagonist").kit
    frost = adapter.get_character("char_frost").kit
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)

    def run(axis_kit, *, mode, constellation_level, first_beat_at, second_beat_at):
        events = [
            {"at_ms": 0, "kind": "use_skill", "actor_id": axis_kit["character_id"], "skill_id": "e", "source_action_id": "axis_e", "target_id": "enemy_1"},
            {"at_ms": 450, "kind": "direct_hit", "source_action_id": "axis_e", "target_id": "enemy_1", "legal": True, "cause_damage_id": "axis_e_hit"},
            {"at_ms": 500, "kind": "use_skill", "actor_id": axis_kit["character_id"], "skill_id": "q", "mode": mode, "source_action_id": "axis_q", "target_id": "enemy_1"},
            {"at_ms": 501, "kind": "switch", "actor_id": protagonist["character_id"]},
            {"at_ms": first_beat_at - 350, "kind": "use_skill", "actor_id": protagonist["character_id"], "skill_id": "e", "source_action_id": "protagonist_e", "target_id": "enemy_1"},
            {"at_ms": first_beat_at, "kind": "direct_hit", "source_action_id": "protagonist_e", "target_id": "enemy_1", "legal": True, "cause_damage_id": "protagonist_e_hit"},
            {"at_ms": second_beat_at - 1, "kind": "switch", "actor_id": frost["character_id"]},
            {"at_ms": second_beat_at, "kind": "support_switch", "actor_id": frost["character_id"], "source_action_id": "frost_support", "target_id": "enemy_1", "cause_damage_id": "frost_support_hit"},
        ]
        return service.simulate({
            "kits": [axis_kit, protagonist, frost],
            "events": events,
            "team_rules": {"support_meter_cap": 100, "support_meter_cost": 0},
            "initial_active_actor_id": axis_kit["character_id"],
            "initial_support_meter": 100,
            "constellations": {
                axis_kit["character_id"]: constellation_level,
                protagonist["character_id"]: 0,
                frost["character_id"]: 0,
            },
        })

    base_c0 = run(
        base_axis, mode="tap", constellation_level=0,
        first_beat_at=1_000, second_beat_at=5_501,
    )
    c1_axis = copy.deepcopy(base_axis)
    c1_axis["constellations"][0]["combat_modifiers"] = {
        "q": {"modes": {"tap": {"second_beat_gap_bonus_seconds": 1.5}}}
    }
    c1_result = run(
        c1_axis, mode="tap", constellation_level=1,
        first_beat_at=1_000, second_beat_at=5_501,
    )
    # The state expires before the first event after the deadline; here that is
    # the switch immediately preceding the late Support action.
    assert base_c0["events"][-2]["axis_event"] == "AXIS_SECOND_BEAT_WINDOW_EXPIRED"
    assert c1_result["events"][-1]["axis_event"] == "SECOND_BEAT"

    c5_axis = copy.deepcopy(base_axis)
    c5_axis["constellations"][4]["combat_modifiers"] = {
        "q": {
            "modes": {
                "tap": {
                    "action_time_seconds": 0.4,
                    "axis_duration_seconds": 13,
                    "first_beat_window_seconds": 9,
                    "maximum_gap_after_first_beat_seconds": 4,
                }
            }
        }
    }
    c0_late_first = run(
        base_axis, mode="tap", constellation_level=0,
        first_beat_at=9_000, second_beat_at=12_500,
    )
    c5_tap = run(
        c5_axis, mode="tap", constellation_level=5,
        first_beat_at=9_000, second_beat_at=12_500,
    )
    c5_hold = run(
        c5_axis, mode="hold", constellation_level=5,
        first_beat_at=9_000, second_beat_at=10_000,
    )
    # The first attempted action after the total deadline reports expiration.
    assert c0_late_first["events"][4]["axis_event"] == "AXIS_TOTAL_WINDOW_EXPIRED"
    assert c5_tap["events"][2]["action_time_seconds"] == 0.4
    assert c5_tap["events"][2]["axis_state"]["expires_at_ms"] == 13_500
    assert c5_tap["events"][5]["axis_event"] == "FIRST_BEAT"
    assert c5_tap["events"][-1]["axis_event"] == "SECOND_BEAT"
    assert c5_hold["events"][2]["action_time_seconds"] == 0.9
    assert c5_hold["events"][2]["axis_state"]["expires_at_ms"] == 11_000


def test_local_world_roster_skips_protagonist_without_a_combat_profile(tmp_path):
    root = _world_root(tmp_path)
    protagonist_path = root / "characters" / "player_protagonist.yaml"
    protagonist = yaml.safe_load(protagonist_path.read_text(encoding="utf-8"))
    protagonist.pop("combat_profile")
    protagonist_path.write_text(
        yaml.safe_dump(protagonist, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    roster = LocalCombatWorldAdapter(root=root).list_characters()

    assert "player_defined_protagonist" not in {
        item["character_id"] for item in roster
    }
    assert {item["character_id"] for item in roster} == {
        "char_kinetic", "char_frost", "char_axis"
    }


def test_duplicate_source_action_does_not_repeat_hit_rewards_or_damage(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    protagonist = adapter.get_character("player_defined_protagonist").kit
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)
    result = service.simulate({
        "kits": [protagonist],
        "initial_active_actor_id": protagonist["character_id"],
        "events": [
            {"at_ms": 0, "kind": "use_skill", "actor_id": protagonist["character_id"], "skill_id": "e", "source_action_id": "duplicate_e", "target_id": "enemy"},
            {"at_ms": 350, "kind": "direct_hit", "source_action_id": "duplicate_e", "target_id": "enemy", "legal": True, "cause_damage_id": "duplicate_e_damage"},
            {"at_ms": 351, "kind": "direct_hit", "source_action_id": "duplicate_e", "target_id": "enemy", "legal": True, "cause_damage_id": "duplicate_e_damage"},
        ],
    })
    assert result["events"][1]["resource_gain"]["support_meter"] == 30
    assert result["events"][2]["outcome"] == "REJECTED"
    assert result["events"][2].get("damage", []) == []
    assert result["support_meter"]["value"] == 30


def test_q_mode_and_constellation_modifier_contract_reject_invalid_values(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    kit = adapter.get_character("char_axis").kit
    kit["skills"]["q"]["modes"]["tap"]["source_details"]["axis_duration_seconds"] = -1
    with pytest.raises(ValueError, match="axis_duration_seconds"):
        CombatSkillKitV2.model_validate(kit)

    kit = adapter.get_character("char_axis").kit
    kit["constellations"][4]["combat_modifiers"] = {
        "q": {"modes": {"tap": {"first_beat_window_seconds": -2}}}
    }
    with pytest.raises(ValueError, match="first_beat_window_seconds"):
        CombatSkillKitV2.model_validate(kit)


def test_new_web_api_replaces_old_skill_routes_and_uses_v2_drafts(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)
    client = TestClient(create_app(database_path=tmp_path / "studio.db", combat_designer_service=service))
    roster = client.get("/api/combat-designer/characters")
    assert roster.status_code == 200
    assert len(roster.json()["characters"]) == 4
    assert client.get("/api/skills/playground/meta").status_code == 404
    assert client.post("/api/characters/skill-design", json={}).status_code == 404
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/combat-designer/simulate" in paths
    assert "/api/combat-designer/drafts" in paths
    assert not any(path.startswith("/api/skills/") for path in paths)


def test_ai_scope_edit_uses_fake_model_and_preserves_all_out_of_scope_fields(tmp_path):
    root = _world_root(tmp_path)
    adapter = LocalCombatWorldAdapter(root=root)
    registry_path = root / "characters" / "characters.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    record = next(item for item in registry["characters"] if item["id"] == "char_kinetic")
    weapon = {
        "name": "合成异象媒介",
        "form": "可折叠的短柄工具。",
        "category": "角色绑定媒介",
        "operation": "角色主动展开。",
        "combat_expression": "配合短距离连续动作。",
        "special_properties": "只使用本条目中的确认性质。",
        "character_connection": "体现角色先观察再行动的习惯。",
        "limitations": "不增加未确认的技能规则。",
        "design_status": "CONFIRMED",
    }
    record["weapon_design"] = weapon
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")
    current = adapter.get_character("char_kinetic")
    original_bytes = (root / "characters" / "characters.yaml").read_bytes()
    calls: list[object] = []

    class FakeModel:
        def generate(self, prompt):
            calls.append(prompt)
            candidate = copy.deepcopy(current.kit)
            candidate["skills"]["q"]["description"] = "只变更 Q 的合成提案"
            return ModelTurn(structured_output=candidate)

    provider = SimpleNamespace(
        route=SimpleNamespace(provider_id="fake", model_id="offline-fake"),
        api_key="test-only-secret",
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: provider,
        model_factory=lambda _configuration: FakeModel(),
    )
    result = service.generate_with_ai(
        {
            "character_id": "char_kinetic",
            "brief": "保留其余技能，只调整 Q 的描述。",
            "scope": ["skills.q"],
        }
    )
    prompt = calls[0]
    assert prompt.response_format == "combat_skillkit_v2"
    assert prompt.authoring_payload["character_context"]["ability"] == {"description": "非战斗字段不能被改写"}
    assert prompt.authoring_payload["character_context"]["weapon_design"] == weapon
    assert "必须将其作为普通攻击和技能动作表达的具体依据" in prompt.system_contract
    assert result["review_state"] == "REVIEW_REQUIRED"
    assert result["kit"]["skills"]["q"]["description"] == "只变更 Q 的合成提案"
    assert result["kit"]["skills"]["e"] == current.kit["skills"]["e"]
    assert (root / "characters" / "characters.yaml").read_bytes() == original_bytes


def test_full_ai_generation_rejects_an_empty_unresolved_skillkit(tmp_path):
    root = _world_root(tmp_path)
    adapter = LocalCombatWorldAdapter(root=root)
    current = adapter.get_character("char_kinetic")
    original_bytes = (root / "characters" / "characters.yaml").read_bytes()
    class EmptyModel:
        def generate(self, _prompt):
            return ModelTurn(structured_output={})

    provider = SimpleNamespace(
        route=SimpleNamespace(provider_id="fake", model_id="deterministic-incomplete"),
        api_key=None,
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: provider,
        model_factory=lambda _configuration: EmptyModel(),
    )
    client = TestClient(create_app(database_path=tmp_path / "studio.db", combat_designer_service=service))

    response = client.post(
        "/api/combat-designer/ai/generate",
        json={
            "character_id": current.character_id,
            "brief": "设计完整的角色技能组。",
            "scope": ["all"],
        },
    )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "COMBAT_SKILLKIT_CONCEPT_IR_INVALID"
    details = response.json()["error"]["details"]
    assert details["response_contract"] == COMBAT_SKILLKIT_CONCEPT_IR_V2
    assert (root / "characters" / "characters.yaml").read_bytes() == original_bytes


@pytest.mark.parametrize(
    ("finish_reason", "expected_code", "expected_reason", "expected_category"),
    [
        ("stop", "COMBAT_SKILLKIT_AI_RESPONSE_INVALID", "INVALID_JSON", "response_contract"),
        (
            "length",
            "COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED",
            "OUTPUT_TRUNCATED",
            "response_truncated",
        ),
    ],
)
def test_live_ai_malformed_response_exposes_safe_provider_diagnostics(
    tmp_path, finish_reason, expected_code, expected_reason, expected_category
):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    current = adapter.get_character("char_kinetic")
    usage = (
        ModelUsage(input_tokens=4461, output_tokens=8192, total_tokens=12653)
        if finish_reason == "length"
        else ModelUsage(input_tokens=17111, output_tokens=222, total_tokens=17333)
    )
    provider_requests: list[dict[str, object]] = []

    class FakeProvider:
        def complete(self, **request):
            provider_requests.append(request)
            return ProviderCompletion(
                text="{live-response-secret-marker",
                finish_reason=finish_reason,
                usage=usage,
                request_id=(None if finish_reason == "length" else "ds-req-live-failure-safe"),
                http_status=200,
            )

    live_model = LiveLLMAdapter(
        FakeProvider(), provider="deepseek", model="deepseek-flash", max_retries=0
    )
    provider = SimpleNamespace(
        route=SimpleNamespace(provider_id="deepseek", model_id="deepseek-flash"),
        api_key="test-only-secret",
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: provider,
        model_factory=lambda _configuration: live_model,
    )
    client = TestClient(
        create_app(database_path=tmp_path / "studio.db", combat_designer_service=service)
    )

    response = client.post(
        "/api/combat-designer/ai/generate",
        json={
            "character_id": current.character_id,
            "brief": "SAFE_BRIEF_MARKER 设计完整技能组。",
            "scope": ["all"],
        },
    )

    assert response.status_code == 502
    body = response.json()["error"]
    assert body["code"] == expected_code
    assert body["stage"] == "core_concept"
    details = body["details"]
    assert details["failure_category"] == expected_category
    assert details["reason_code"] == expected_reason
    assert details["response_contract"] == COMBAT_SKILLKIT_CONCEPT_IR_V2
    assert details["provider"] == "deepseek"
    assert details["model"] == "deepseek-flash"
    assert details["provider_http_status"] == 200
    assert details["finish_reason"] == finish_reason
    assert details["attempt_count"] == 1
    assert details["retry_count"] == 0
    assert details["usage"] == {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "total_tokens": usage.total_tokens,
    }
    assert len(provider_requests) == 1
    serialized = response.text
    assert "SAFE_BRIEF_MARKER" not in serialized
    assert "live-response-secret-marker" not in serialized
    assert "test-only-secret" not in serialized


def test_live_ai_schema_failure_reports_field_path_without_echoing_invalid_value(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    current = adapter.get_character("char_kinetic")
    candidate = _creative_concept_v2().model_dump(mode="python")
    candidate["combat_identity"]["element"] = {"secret": "invalid-model-value"}
    invocation = ModelInvocationAudit(
        session_id="combat-designer-test",
        turn_number=1,
        provider="deepseek",
        model="deepseek-flash",
        outcome="success",
        latency_ms=1500.0,
        retry_count=0,
        response_contract="json_object",
        attempts=(
            ModelAttemptAudit(
                attempt_number=1,
                outcome="success",
                latency_ms=1500.0,
                http_status=200,
            ),
        ),
    )

    class InvalidSchemaModel:
        def generate(self, _prompt):
            return ModelTurn(structured_output=candidate, invocation=invocation)

    provider = SimpleNamespace(
        route=SimpleNamespace(provider_id="deepseek", model_id="deepseek-flash"),
        api_key=None,
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: provider,
        model_factory=lambda _configuration: InvalidSchemaModel(),
    )
    client = TestClient(
        create_app(database_path=tmp_path / "studio.db", combat_designer_service=service)
    )

    response = client.post(
        "/api/combat-designer/ai/generate",
        json={
            "character_id": current.character_id,
            "brief": "只返回字段级错误，不回显模型输入。",
            "scope": ["all"],
        },
    )

    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "COMBAT_SKILLKIT_CONCEPT_IR_INVALID"
    assert error["details"]["failure_category"] == "schema_validation"
    assert error["details"]["response_contract"] == COMBAT_SKILLKIT_CONCEPT_IR_V2
    assert {item["field_path"] for item in error["details"]["field_errors"]} >= {
        "combat_identity.element"
    }
    assert "invalid-model-value" not in response.text


def test_live_ai_provider_authentication_failure_is_distinct_from_response_failure(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    current = adapter.get_character("char_kinetic")

    class FakeProvider:
        def complete(self, **_request):
            raise ProviderClientError(
                "authentication", retryable=False, status_code=401
            )

    live_model = LiveLLMAdapter(
        FakeProvider(), provider="deepseek", model="deepseek-flash", max_retries=0
    )
    provider = SimpleNamespace(
        route=SimpleNamespace(provider_id="deepseek", model_id="deepseek-flash"),
        api_key="test-only-secret",
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: provider,
        model_factory=lambda _configuration: live_model,
    )
    client = TestClient(
        create_app(database_path=tmp_path / "studio.db", combat_designer_service=service)
    )

    response = client.post(
        "/api/combat-designer/ai/generate",
        json={
            "character_id": current.character_id,
            "brief": "测试认证错误分类。",
            "scope": ["all"],
        },
    )

    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "COMBAT_SKILLKIT_AI_FAILED"
    assert error["stage"] == "core_concept"
    assert "认证失败" in error["message"]
    assert error["details"]["reason_code"] == "PROVIDER_AUTHENTICATION_FAILED"
    assert error["details"]["provider_http_status"] == 401
    assert error["details"]["provider_call_status"] == "RESPONSE_RECEIVED"
    assert error["details"]["attempt_count"] == 1
    assert error["details"]["response_contract"] == COMBAT_SKILLKIT_CONCEPT_IR_V2
    assert "test-only-secret" not in response.text


def test_full_ai_generation_applies_requested_identity_and_complete_skills(tmp_path):
    from test_combat_designer_staged_generation import (
        _fake_integrated_numeric_proposal,
        _legacy_mechanics_as_intent,
    )
    root = _world_root(tmp_path)
    registry_path = root / "characters" / "characters.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    record = next(item for item in registry["characters"] if item["id"] == "char_kinetic")
    record["combat"] = {
        "element": "unresolved",
        "profession_mechanic": "unresolved",
        "combat_role": "unresolved",
        "skills": {},
        "progression": {},
        "constellations": [],
    }
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")
    original_bytes = registry_path.read_bytes()
    adapter = LocalCombatWorldAdapter(root=root)
    adapter.standard_skill_growth_curve = lambda _character_id=None: {
        "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
        "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
    }
    current = adapter.get_character("char_kinetic")
    assert current.kit["combat_identity"]["element"] == "unresolved"
    assert all(current.kit["skills"][slot]["status"] == "UNRESOLVED" for slot in (
        "basic_attack", "passive", "e", "q", "support"
    ))

    concept_payload = _creative_concept_v2().model_dump(mode="python")
    concept_payload["combat_identity"] = {
        "element": "frost",
        "combat_profession": "assault",
        "team_role": "main_dps",
    }
    concept = CombatSkillKitConceptIRV2.model_validate(concept_payload)
    mechanics = _creative_mechanics_v2()
    numeric = _creative_numeric(concept, mechanics)

    class CompleteModel:
        calls = 0

        def generate(self, prompt):
            self.calls += 1
            if self.calls == 1:
                assert prompt.response_format == COMBAT_SKILLKIT_CONCEPT_IR_V2
                assert prompt.authoring_payload["brief"] == "合成突击手：凝霜强袭开服主 C，围绕晶裂设计完整技能组。"
                return ModelTurn(structured_output=concept.model_dump(mode="python"))
            if self.calls == 2:
                assert prompt.response_format == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
                assert "brief" not in prompt.authoring_payload
                return ModelTurn(structured_output=_legacy_mechanics_as_intent(mechanics.model_dump(mode="python")))
            # V5 designs the initial numbers and then calibrates the same targets.
            assert prompt.response_format == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
            assert prompt.authoring_payload["design_phase"] == {
                3: "stage_b_initial_numeric_design",
                4: "stage_c_numeric_calibration",
            }[self.calls]
            assert prompt.authoring_payload["brief"] == "合成突击手：凝霜强袭开服主 C，围绕晶裂设计完整技能组。"
            return ModelTurn(
                structured_output=_fake_integrated_numeric_proposal(
                    prompt.authoring_payload, numeric.model_dump(mode="json")
                )
            )

    model = CompleteModel()

    provider = SimpleNamespace(
        route=SimpleNamespace(provider_id="fake", model_id="deterministic-complete"),
        api_key=None,
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: provider,
        model_factory=lambda _configuration: model,
    )
    client = TestClient(create_app(database_path=tmp_path / "studio.db", combat_designer_service=service))

    response = client.post(
        "/api/combat-designer/ai/generate",
        json={
            "character_id": current.character_id,
            "brief": "合成突击手：凝霜强袭开服主 C，围绕晶裂设计完整技能组。",
            "scope": ["all"],
        },
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["review_state"] == "REVIEW_REQUIRED"
    assert model.calls == 4
    assert result["kit"]["combat_identity"] == {
        "element": "frost",
        "combat_profession": "assault",
        "team_role": "main_dps",
    }
    assert all(result["kit"]["skills"][slot]["status"] == "DEFINED" for slot in (
        "basic_attack", "passive", "e", "q", "support"
    ))
    assert result["kit"]["skills"]["r"]["status"] == "NO_SKILL"
    assert len(result["kit"]["constellations"]) == 6
    assert all(len(curve) == 15 for skill in result["kit"]["skills"].values() for curve in skill["level_scaling"].values())
    assert registry_path.read_bytes() == original_bytes


def test_full_ai_generation_rejects_a_defined_skill_with_no_executable_mechanics(tmp_path):
    from test_combat_designer_staged_generation import _legacy_mechanics_as_intent
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    current = adapter.get_character("char_kinetic")
    concept_payload = _creative_concept_v2().model_dump(mode="python")
    concept_payload["combat_identity"] = current.kit["combat_identity"]
    concept = CombatSkillKitConceptIRV2.model_validate(concept_payload)
    mechanics = _creative_mechanics_v2().model_dump(mode="python")
    mechanics["skills"]["passive"]["actions"] = []

    class EmptyMechanicsModel:
        calls = 0

        def generate(self, prompt):
            self.calls += 1
            if self.calls == 1:
                assert prompt.response_format == COMBAT_SKILLKIT_CONCEPT_IR_V2
                return ModelTurn(structured_output=concept.model_dump(mode="python"))
            assert prompt.response_format == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
            return ModelTurn(structured_output=_legacy_mechanics_as_intent(mechanics))

    provider = SimpleNamespace(
        route=SimpleNamespace(provider_id="fake", model_id="empty-mechanics"),
        api_key=None,
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.db",
        world_adapter=adapter,
        live_provider_resolver=lambda: provider,
        model_factory=lambda _configuration: EmptyMechanicsModel(),
    )
    client = TestClient(create_app(database_path=tmp_path / "studio.db", combat_designer_service=service))

    response = client.post(
        "/api/combat-designer/ai/generate",
        json={
            "character_id": current.character_id,
            "brief": "完成所有技能的可执行机制。",
            "scope": ["all"],
        },
    )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "COMBAT_SKILLKIT_SKILL_IR_INVALID"
    assert response.json()["error"]["stage"] == "skill_mechanics"


def test_evaluation_warns_when_canon_identity_is_unresolved_but_keeps_known_identity_hard(tmp_path):
    root = _world_root(tmp_path)
    registry_path = root / "characters" / "characters.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    record = next(item for item in registry["characters"] if item["id"] == "char_kinetic")
    record["combat"]["element"] = "unresolved"
    record["combat"]["profession_mechanic"] = "unresolved"
    record["combat"]["combat_role"] = "unresolved"
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")
    adapter = LocalCombatWorldAdapter(root=root)
    current = adapter.get_character("char_kinetic")
    candidate = copy.deepcopy(current.kit)
    candidate["combat_identity"] = {
        "element": "frost",
        "combat_profession": "assault",
        "team_role": "main_dps",
    }
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)

    unresolved_source = service.evaluate(candidate)
    assert unresolved_source["canon"]["status"] == "WARNING"
    assert any(item["code"] == "CANON_IDENTITY_UNRESOLVED" and not item["blocking"] for item in unresolved_source["canon"]["findings"])
    assert not any(item["code"] == "CANON_IDENTITY_MISMATCH" for item in unresolved_source["findings"])

    known_source = _world_root(tmp_path / "known")
    known_adapter = LocalCombatWorldAdapter(root=known_source)
    known_kit = copy.deepcopy(known_adapter.get_character("char_kinetic").kit)
    known_kit["combat_identity"]["element"] = "frost"
    known_result = CombatSkillKitDesignerApplication(
        tmp_path / "known-studio.db", world_adapter=known_adapter
    ).evaluate(known_kit)
    assert known_result["canon"]["status"] == "FAILED"
    assert any(item["code"] == "CANON_IDENTITY_MISMATCH" and item["blocking"] for item in known_result["canon"]["findings"])


def test_combat_ai_fails_closed_when_no_live_provider_is_configured(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)
    client = TestClient(create_app(database_path=tmp_path / "studio.db", combat_designer_service=service))
    current = adapter.get_character("char_kinetic")

    response = client.post(
        "/api/combat-designer/ai/generate",
        json={
            "character_id": current.character_id,
            "brief": "只改 Q。",
            "scope": ["skills.q"],
        },
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "LLM_PROVIDER_UNCONFIGURED"
    assert "配置" in response.json()["error"]["message"]


def test_simulator_requires_explicit_legal_hits_and_does_not_fake_reactions(tmp_path):
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    protagonist = adapter.get_character("player_defined_protagonist").kit
    service = CombatSkillKitDesignerApplication(tmp_path / "studio.db", world_adapter=adapter)
    result = service.simulate(
        {
            "kits": [protagonist],
            "initial_active_actor_id": protagonist["character_id"],
            "events": [
                {"at_ms": 0, "kind": "use_skill", "actor_id": protagonist["character_id"], "skill_id": "e", "source_action_id": "e_1", "target_id": "target"},
                {"at_ms": 350, "kind": "direct_hit", "source_action_id": "e_1", "target_id": "target", "cause_damage_id": "damage_1"},
                {"at_ms": 400, "kind": "reaction", "reaction_id": "made_up_crystal", "rule_source_id": "missing"},
            ],
        }
    )
    assert result["events"][1]["outcome"] == "REJECTED"
    assert result["events"][2]["outcome"] == "NOT_EVALUATED"
    assert result["support_meter"]["value"] == 0

