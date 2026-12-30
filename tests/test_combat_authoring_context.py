"""Provider-boundary checks for role-scoped authoring context in the isolated test DB."""

from __future__ import annotations

import copy
import json
import shutil
from types import SimpleNamespace

import yaml
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _name_response
from test_combat_designer_staged_generation import FakeProvider, _poll, _service
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2, _numeric

from along_street_resources import data_root
from web.app import create_app
from web.services.combat_designer import CombatSkillKitDesignerApplication
from web.services.combat_generation_request import _MAX_COMPACT_CONTEXT_BYTES
from web.services.combat_world import LocalCombatWorldAdapter

_PERSONAS = (
    ("char_personality_a", "外向角色", "PERSONA_A_PLAYFUL", ["外向", "灵动", "爱开玩笑"]),
    ("char_personality_b", "严谨角色", "PERSONA_B_PRECISE", ["冷静", "严谨", "寡言"]),
    ("char_personality_c", "温和角色", "PERSONA_C_COMPETITIVE", ["温和", "好胜", "情感克制"]),
)


def _same_mechanic_persona_root(tmp_path):
    root = tmp_path / "synthetic-canon"
    characters_path = root / "characters"
    characters_path.mkdir(parents=True)
    packaged_root = data_root()
    registry = yaml.safe_load((packaged_root / "characters" / "characters.yaml").read_text(encoding="utf-8"))
    template = next(item for item in registry["characters"] if item.get("id") == "test_striker")
    fixed_teammate = next(item for item in registry["characters"] if item.get("id") == "test_support")
    characters = []
    for character_id, display_name, marker, traits in _PERSONAS:
        record = copy.deepcopy(template)
        record["id"] = character_id
        record["name"] = {"display_name": display_name}
        for section in (
            "identity", "basic_profile", "personality", "life", "agent_profile", "ability", "gameplay", "narrative",
            "canon_constraints", "character_hook", "motivation", "history", "official_contact",
            "office_entry", "social_identity", "interests", "relationships", "speech_style",
        ):
            record.pop(section, None)
        record.update({
            "basic_profile": {"occupation": "synthetic test character"},
            "personality": {
                "surface_traits": traits,
                "underlying_traits": [marker],
                "habits": [f"habit:{marker}"],
                "values": [f"value:{marker}"],
                "dislikes": [],
                "contradictions": [],
            },
            "life": {
                "current_concerns": [f"concern:{marker}"],
                "routine": [f"routine:{marker}"],
                "hobbies": [f"interest:{marker}"],
                "social_connections": [f"relationship:{marker}"],
            },
            "agent_profile": {
                "knowledge_style": f"knowledge:{marker}",
                "speech_style": f"speech:{marker}",
                "communication_habits": [f"communication:{marker}"],
                "default_information_behavior": f"behavior:{marker}",
                "sensitive_topics": [],
            },
        })
        # Keep only the same stored combat design to isolate personality as the
        # changing input. Rename its stable character binding for this fixture.
        profile = record.get("combat") or record.get("combat_profile")
        stored_kit = profile.get("skillkit_v2") if isinstance(profile, dict) else None
        if isinstance(stored_kit, dict):
            stored_kit["character_id"] = character_id
            stored_kit["display_name"] = display_name
        characters.append(record)
    registry["characters"] = [copy.deepcopy(fixed_teammate), *characters]
    (characters_path / "characters.yaml").write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")
    protagonist_path = packaged_root / "characters" / "player_protagonist.yaml"
    if protagonist_path.is_file():
        shutil.copyfile(protagonist_path, characters_path / protagonist_path.name)
    return root


def _product_workbench_responses():
    concept = _concept_v2()
    authoring = _authoring_response()
    pair = [
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
    ]
    return pair * len(_PERSONAS)


def _private_profile_guide(tmp_path, *, refreshed_character_id: str | None = None):
    guide_path = tmp_path / "private-character-guide.md"
    sections = ["# Local private character guide v2", ""]
    for character_id, display_name, _marker, _traits in _PERSONAS:
        guide_marker = f"PRIVATE_GUIDE_{character_id.upper()}"
        if character_id == refreshed_character_id:
            guide_marker += "_REFRESHED"
        sections.extend([
            f"## {display_name}",
            "",
            "### 人物行为、兴趣与表达",
            f"性格与日常选择：{guide_marker}。",
            f"关系中的表达习惯：{guide_marker}_RELATIONSHIP。",
            "",
        ])
    guide_path.write_text("\n".join(sections), encoding="utf-8")
    return guide_path


def test_long_role_text_is_bounded_and_traced_without_blocking_context():
    long_history = (
        "BEGIN_HISTORY_ANCHOR"
        + "前段人物经历。" * 5_000
        + "\n\n性格特征：MIDDLE_PERSONALITY_SENTINEL。行为习惯：遇到压力会先观察再行动。\n\n"
        + "后段人物经历。" * 5_000
        + "END_HISTORY_ANCHOR"
    )
    run = SimpleNamespace(
        character_id="char_long_profile",
        source_fingerprint="synthetic-profile-v1",
        character_context={
            "personality": {"surface_traits": ["PERSONALITY_ANCHOR", "善于观察"]},
            "history": long_history,
            "ability": {"confirmed_direction": "支援"},
        },
        base_kit={"source_world": "project_canon", "display_name": "长文测试角色"},
        brief="保留人物设定，不改稳定身份。",
    )

    service = object.__new__(CombatSkillKitDesignerApplication)
    creative_context = service._character_creative_context(
        run,
        task_goal="使用角色既有资料构思技能。",
    )
    profile = creative_context["sources"]["character_profile"]
    facts = profile["facts"]

    encoded_facts = json.dumps(facts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(encoded_facts) <= _MAX_COMPACT_CONTEXT_BYTES
    assert facts["personality"]["surface_traits"][0] == "PERSONALITY_ANCHOR"
    assert "history" in profile["truncated_sections"]
    assert "MIDDLE_PERSONALITY_SENTINEL" in facts["history"]
    assert "遇到压力会先观察再行动" in facts["history"]
    assert "按人物相关性选段" in facts["history"]


def test_skill_and_constellation_generation_receive_multifacet_naming_guidance():
    run = SimpleNamespace(
        run_id="synthetic-run",
        character_id="synthetic_multifacet_character",
        source_fingerprint="synthetic-profile-v1",
        character_context={
            "personality": {"surface_traits": ["外向", "谨慎"], "habits": ["习惯先观察"]},
            "life": {"routine": ["每天整理旅行手账"]},
            "relationships": {"close_friends": ["会主动照顾队友"]},
            "interests": {"hobbies": ["收集旧地图"]},
            "speech_style": {"description": "说话直接，偶尔带一点玩笑"},
            "ability": {"confirmed_direction": "为队伍创造安全的输出窗口"},
        },
        base_kit={"source_world": "new_character", "display_name": "多面角色"},
        brief="结合人设、已完成技能和战斗需求创作。",
    )
    service = object.__new__(CombatSkillKitDesignerApplication)
    concept = _concept_v2()
    mechanics = _mechanics_v2()

    skill_prompt = service._build_stage_b_prompt(run, concept)
    constellation_prompt = service._build_stage_c_prompt(run, concept, mechanics)
    expected_guidance = (
        "生成技能与命座整组名称前，先从可用的人物性格、行为习惯、关系、兴趣、经历、表达方式和战斗表现中辨认多个真实侧面；"
        "每个名字只选与当前技能功能或命座变化相关的侧面，不要求覆盖全部维度。",
        "同组名称要保留角色整体气质，同时让各技能与命座有不同的表达切口；不要让单一属性、单项兴趣、单个词根或固定句式支配整组。",
        "重复意象仅在它确实表达有意的系列关系时使用；名称质量通过创作关联说明改善，不设置硬性字词禁令或风格配额。",
    )
    for prompt in (skill_prompt, constellation_prompt):
        payload = json.dumps(prompt.authoring_payload, ensure_ascii=False)
        for guidance in expected_guidance:
            assert guidance in payload


def test_product_workbench_stage_requests_receive_only_their_own_role_context(tmp_path):
    guide_path = _private_profile_guide(tmp_path)
    adapter = LocalCombatWorldAdapter(
        root=_same_mechanic_persona_root(tmp_path),
        character_profile_guide_path=guide_path,
    )
    provider = FakeProvider(_product_workbench_responses())
    isolated_root = tmp_path / "isolated"
    isolated_root.mkdir()
    service, _ = _service(isolated_root, provider, adapter=adapter)
    run_calls: dict[str, list[dict]] = {}

    with TestClient(create_app(database_path=isolated_root / "studio.sqlite3", combat_designer_service=service)) as client:
        for character_id, _display_name, marker, _traits in _PERSONAS:
            started = client.post("/api/combat-designer/ai/generation-runs", json={
                "character_id": character_id,
                "brief": "隔离测试角色：为技能机制和命座独立命名。",
                "scope": ["all"],
                "workflow_mode": "product_workbench_vnext",
            })
            assert started.status_code == 202, started.text
            run_id = started.json()["run_id"]
            completed = _poll(client, run_id)
            assert completed["status"] == "SUCCEEDED", completed.get("error")
            run_calls[character_id] = provider.requests[-2:]
            character_metadata = client.get(
                f"/api/combat-designer/characters/{character_id}"
            ).json()
            context_status = character_metadata["creative_context_status"]
            assert context_status["private_profile_document"]["available"] is True
            assert context_status["private_profile_document"]["character_id"] == character_id
            assert "excerpt" not in context_status["private_profile_document"]
            persisted_run = service._load_generation_run(run_id)
            assert "PRIVATE_GUIDE_" not in json.dumps(persisted_run.character_context, ensure_ascii=False)

    all_markers = {marker for _id, _name, marker, _traits in _PERSONAS}
    for character_id, _display_name, marker, _traits in _PERSONAS:
        assert len(run_calls[character_id]) == 2
        for provider_request in run_calls[character_id]:
            serialized = json.dumps(provider_request, ensure_ascii=False)
            assert "character_creative_context" in serialized
            assert marker in serialized
            assert character_id in serialized
            assert f"PRIVATE_GUIDE_{character_id.upper()}" in serialized
            assert "REFERENCE_ONLY_NOT_CANON" in serialized
            assert "agent_profile 只用于语言表达与沟通方式" in serialized
            assert all(other_marker not in serialized for other_marker in all_markers - {marker})
    assert len(provider.requests) == len(_PERSONAS) * 2


def test_missing_personality_does_not_block_or_borrow_another_roles_guide(tmp_path):
    synthetic_root = _same_mechanic_persona_root(tmp_path)
    registry_path = synthetic_root / "characters" / "characters.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    target = next(item for item in registry["characters"] if item["id"] == "char_personality_a")
    target["personality"] = {}
    target["life"] = {}
    target["agent_profile"] = {}
    target["narrative"] = {}
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")
    guide_path = tmp_path / "other-role-only.md"
    guide_path.write_text(
        "## 严谨角色\n\nPRIVATE_ONLY_FOR_PERSONA_B\n",
        encoding="utf-8",
    )
    adapter = LocalCombatWorldAdapter(
        root=synthetic_root,
        character_profile_guide_path=guide_path,
    )
    provider = FakeProvider(_product_workbench_responses())
    isolated_root = tmp_path / "missing-profile"
    isolated_root.mkdir()
    service, _ = _service(isolated_root, provider, adapter=adapter)

    with TestClient(create_app(database_path=isolated_root / "studio.sqlite3", combat_designer_service=service)) as client:
        status = client.get("/api/combat-designer/characters/char_personality_a").json()["creative_context_status"]
        assert status["private_profile_document"]["status"] == "NO_MATCH"
        assert "性格与价值观" in status["missing_domains"]
        assert "语言与表达" in status["missing_domains"]

        started = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": "char_personality_a",
            "brief": "用户临时补充：本次更关注节奏感；不要写回正式人物设定。",
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
        })
        assert started.status_code == 202, started.text
        completed = _poll(client, started.json()["run_id"])
        assert completed["status"] == "SUCCEEDED", completed.get("error")

    serialized_request = json.dumps(provider.requests, ensure_ascii=False)
    assert "用户临时补充：本次更关注节奏感" in serialized_request
    assert "PRIVATE_ONLY_FOR_PERSONA_B" not in serialized_request
    assert "PERSONA_B_PRECISE" not in serialized_request


def test_stage_c_provider_requests_keep_role_context_and_numeric_boundaries(tmp_path):
    guide_path = _private_profile_guide(tmp_path)
    adapter = LocalCombatWorldAdapter(
        root=_same_mechanic_persona_root(tmp_path),
        character_profile_guide_path=guide_path,
    )
    responses = _product_workbench_responses()
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _numeric(concept, mechanics).model_dump(mode="python")
    responses.extend(
        (json.dumps(numeric, ensure_ascii=False, default=float), "stop")
        for _ in _PERSONAS
    )
    provider = FakeProvider(responses)
    isolated_root = tmp_path / "stage-c-isolation"
    isolated_root.mkdir()
    service, _ = _service(isolated_root, provider, adapter=adapter)

    run_ids: dict[str, str] = {}
    with TestClient(create_app(database_path=isolated_root / "studio.sqlite3", combat_designer_service=service)) as client:
        for character_id, _display_name, marker, _traits in _PERSONAS:
            started = client.post("/api/combat-designer/ai/generation-runs", json={
                "character_id": character_id,
                "brief": "人物设定用于战斗主题，不得改变数值公式。",
                "scope": ["all"],
                "workflow_mode": "product_workbench_vnext",
            })
            assert started.status_code == 202, started.text
            run_id = started.json()["run_id"]
            completed = _poll(client, run_id)
            assert completed["status"] == "SUCCEEDED", completed.get("error")
            run_ids[character_id] = run_id

        for character_id, _display_name, marker, _traits in _PERSONAS:
            run = service._load_generation_run(run_ids[character_id])
            prompt = service._build_stage_c_prompt(run, concept, mechanics)
            result = service._build_model(service._provider_configuration()).generate(prompt)
            assert result.structured_output["schema_version"] == "combat_skillkit_numeric_ir_v2"
            numeric_request = json.dumps(provider.requests[-1], ensure_ascii=False)
            assert "character_creative_context" in numeric_request
            assert character_id in numeric_request
            assert marker in numeric_request
            assert f"PRIVATE_GUIDE_{character_id.upper()}" in numeric_request
            assert "数值只能由机制和数值目标决定" in numeric_request
            assert "人物设定不得改变倍率、成长公式或参数 ID" in numeric_request
            assert all(
                other_marker not in numeric_request
                for other_id, _name, other_marker, _traits in _PERSONAS
                if other_id != character_id
            )
    assert len(provider.requests) == len(_PERSONAS) * 3


def test_local_skill_constellation_and_name_requests_use_the_selected_role_context(tmp_path):
    from test_combat_numeric_generation_browser import _numeric_proposal_with_basis

    synthetic_root = _same_mechanic_persona_root(tmp_path)
    guide_path = _private_profile_guide(tmp_path)
    adapter = LocalCombatWorldAdapter(
        root=synthetic_root,
        character_profile_guide_path=guide_path,
    )
    responses = _product_workbench_responses()
    skill_response = {
        "schema_version": "combat_authoring_skill_ir_v1",
        "slot": "e",
        "skill": _authoring_response()["skills"]["e"],
    }
    numeric_response = _numeric_proposal_with_basis({
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [{"authoring_id": "e_damage", "label": "E伤害倍率", "value": "120", "unit": "%", "level_12": "200", "level_15": "225"}],
        "constellations": [],
        "rotations": [],
    })
    for character_id, _display_name, _marker, _traits in _PERSONAS:
        responses.extend([
            (json.dumps(skill_response, ensure_ascii=False), "stop"),
            (json.dumps(numeric_response, ensure_ascii=False), "stop"),
            (json.dumps(_name_response("skill", "e", ["e"], f"{character_id}·技能·"), ensure_ascii=False), "stop"),
            (json.dumps(_name_response("constellation", "C4", ["C4"], f"{character_id}·命座·"), ensure_ascii=False), "stop"),
        ])
    provider = FakeProvider(responses)
    isolated_root = tmp_path / "local-proposal-isolation"
    isolated_root.mkdir()
    service, _ = _service(isolated_root, provider, adapter=adapter)
    request_ranges: dict[str, tuple[int, int]] = {}

    with TestClient(create_app(database_path=isolated_root / "studio.sqlite3", combat_designer_service=service)) as client:
        prepared_runs: list[tuple[str, str, str, dict, str, str]] = []
        for character_id, _display_name, marker, _traits in _PERSONAS:
            started = client.post("/api/combat-designer/ai/generation-runs", json={
                "character_id": character_id,
                "brief": "只按当前角色设定设计和命名。",
                "scope": ["all"],
                "workflow_mode": "product_workbench_vnext",
            })
            assert started.status_code == 202, started.text
            run_id = started.json()["run_id"]
            completed = _poll(client, run_id)
            assert completed["status"] == "SUCCEEDED", completed.get("error")
            draft_url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
            initial = client.get(draft_url).json()
            seeded_draft = copy.deepcopy(initial["draft"])
            seeded_draft["numeric"] = {
                "schema_version": "combat_authoring_numeric_ir_v1",
                "values": [{"authoring_id": "e_damage", "label": "E伤害倍率", "value": "120", "unit": "%", "level_12": "200", "level_15": "225", "level_values": []}],
                "constellations": [
                    {"id": f"C{index}", "name": f"{character_id}命座{index}", "effect": f"{character_id}效果{index}"}
                    for index in range(1, 7)
                ],
                "rotations": [],
            }
            seeded = client.put(draft_url, json={
                "expected_revision": initial["revision"],
                "base_draft": initial["draft"],
                "draft": seeded_draft,
            })
            assert seeded.status_code == 200, seeded.text
            initial_trace = completed["audits"][-1]["creative_context_trace"]
            prepared_runs.append((
                character_id,
                marker,
                run_id,
                seeded.json(),
                initial_trace["source_version"],
                initial_trace["private_profile_document_section_fingerprint"],
            ))

        registry_path = synthetic_root / "characters" / "characters.yaml"
        registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
        refreshed_record = next(item for item in registry["characters"] if item["id"] == "char_personality_a")
        refreshed_record["personality"]["underlying_traits"] = ["PERSONA_A_REFRESHED_AFTER_RUN"]
        registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _private_profile_guide(
            tmp_path,
            refreshed_character_id="char_personality_a",
        )
        operation_markers = {character_id: marker for character_id, _name, marker, _traits in _PERSONAS}
        operation_markers["char_personality_a"] = "PERSONA_A_REFRESHED_AFTER_RUN"

        for character_id, _run_marker, run_id, current, initial_profile_version, initial_guide_section_fingerprint in prepared_runs:
            marker = operation_markers[character_id]
            draft_url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
            start_index = len(provider.requests)

            skill = client.post(f"{draft_url}/propose-skill", json={
                "slot": "e",
                "instruction": "保留当前机制，只改善表达。",
                "expected_revision": current["revision"],
            })
            assert skill.status_code == 200, skill.text
            number = client.post(f"{draft_url}/propose-numeric", json={
                "target_authoring_id": "e_damage",
                "instruction": "只修改这个倍率。",
                "expected_revision": current["revision"],
                "allow_unapplied_retry": True,
            })
            assert number.status_code == 422, number.text
            numeric_error = number.json()["error"]
            assert numeric_error["code"] == "COMBAT_AUTHORING_NUMERIC_PROPOSAL_FAILED"
            assert numeric_error["details"]["provider_call_count"] == 1
            assert any(
                item["rule_code"] == "NUMERIC_TARGET_REFERENCE_REQUIRED"
                for item in numeric_error["details"]["field_errors"]
            )
            constellation = client.post(f"{draft_url}/propose-numeric", json={
                "target_constellation_id": "C4",
                "instruction": "只修改 C4 效果。",
                "expected_revision": current["revision"],
                "allow_unapplied_retry": True,
            })
            assert constellation.status_code == 409, constellation.text
            assert constellation.json()["error"]["code"] == "COMBAT_AUTHORING_MECHANICS_REQUIRED"
            assert constellation.json()["error"]["details"]["provider_call_count"] == 0
            assert len(provider.requests) == start_index + 2
            skill_name = client.post(f"{draft_url}/propose-name", json={
                "target_type": "skill",
                "target_id": "e",
                "expected_revision": current["revision"],
                "style_theme": "自由发挥",
                "preference": "不要太长",
            })
            assert skill_name.status_code == 200, skill_name.text
            assert skill_name.json()["character_context_used"] is True
            rejected = client.post(
                f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft/proposals/{skill_name.json()['attempt_id']}/reject"
            )
            assert rejected.status_code == 200, rejected.text
            constellation_name = client.post(f"{draft_url}/propose-name", json={
                "target_type": "constellation",
                "target_id": "C4",
                "expected_revision": current["revision"],
                "style_theme": "神话与典故",
                "preference": "围绕人物关系展开",
            })
            assert constellation_name.status_code == 200, constellation_name.text
            assert constellation_name.json()["character_context_used"] is True
            request_ranges[character_id] = (start_index, len(provider.requests))
            if character_id == "char_personality_a":
                latest_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
                current_profile_version = latest_run["audits"][-1]["creative_context_trace"]["source_version"]
                latest_context_trace = latest_run["audits"][-1]["creative_context_trace"]
                assert current_profile_version != initial_profile_version
                assert latest_context_trace["private_profile_document_section_fingerprint"] != initial_guide_section_fingerprint

            numeric_request = json.dumps(provider.requests[start_index + 1], ensure_ascii=False)
            assert marker not in numeric_request

    all_markers = set(operation_markers.values())
    for character_id, display_name, _original_marker, _traits in _PERSONAS:
        marker = operation_markers[character_id]
        start_index, end_index = request_ranges[character_id]
        assert end_index - start_index == 4
        local_requests = provider.requests[start_index:end_index]
        for index in (0, 2, 3):
            provider_request = local_requests[index]
            serialized = json.dumps(provider_request, ensure_ascii=False)
            assert "character_creative_context" in serialized
            payload = json.loads(provider_request["messages"][-1]["content"])
            context = payload["character_creative_context"]
            if index == 2:
                # The name-only projection carries current creative facts and the
                # display name, without copying internal registry identifiers.
                assert payload["character_name"] == display_name
                assert payload["target_type"] == "skill" and payload["target_id"] == "e"
                assert marker in json.dumps(context["character_profile"]["facts"], ensure_ascii=False)
                assert "source_fingerprint" not in serialized
            else:
                assert context["character"]["character_id"] == character_id
            assert marker in serialized
            guide_marker = f"PRIVATE_GUIDE_{character_id.upper()}"
            if character_id == "char_personality_a":
                guide_marker += "_REFRESHED"
            assert guide_marker in serialized
            assert all(other_marker not in serialized for other_marker in all_markers - {marker})
            assert all(
                f"PRIVATE_GUIDE_{other_id.upper()}" not in serialized
                for other_id, *_ in _PERSONAS if other_id != character_id
            )
        skill_naming_request = json.dumps(local_requests[2], ensure_ascii=False)
        constellation_naming_request = json.dumps(local_requests[3], ensure_ascii=False)
        for naming_request in (skill_naming_request, constellation_naming_request):
            assert "世界内物件与职业或生活语境" in naming_request
            assert "光影、声响、节奏、器物和戏剧张力" in naming_request
            assert "禁止提出任何设计字段变更" in naming_request
        # Skill naming now uses the creative-only prompt. The more prescriptive
        # theme and rationale instructions apply to constellation naming only.
        assert "把人物特点转成命名语气、语言节奏、意象" in constellation_naming_request
        assert "换成性格明显不同的角色依然毫无违和" in constellation_naming_request
        assert "name 只放可直接展示的候选名" in constellation_naming_request
        assert "候选之间应在意象、措辞或气质上有真实差异" in constellation_naming_request
        assert "把触发与效果留给技能说明" in skill_naming_request
        assert "完全重复名称无效" in skill_naming_request
        assert "naming_quality" not in skill_naming_request
        assert "技能效果是含义边界" not in skill_naming_request
        assert "不要太长" in skill_naming_request
        assert "命座命名应对应该项实际强化效果或战术变化" in constellation_naming_request
        numeric_only_context = json.loads(local_requests[1]["messages"][-1]["content"])["character_creative_context"]
        assert numeric_only_context["sources"]["character_profile"]["omitted_sections"]
        assert "personality" in numeric_only_context["sources"]["character_profile"]["omitted_sections"]
        assert numeric_only_context["sources"]["private_profile_document"]["included_for_operation"] is False
        assert "PRIVATE_GUIDE_" not in json.dumps(local_requests[1], ensure_ascii=False)
