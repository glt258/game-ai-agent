"""AI mechanism revisions stay in existing audits until an explicit source-aware review."""

import copy
import json

from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _start_authoring, _url
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2

from web.app import create_app


def _numeric(effect: str, *, group: bool = False) -> dict:
    return {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [], "rotations": [],
        "constellations": [
            {"id": f"C{index}", "name": f"候选名称{index}", "effect": effect if index == 2 else f"机制{index}"}
            for index in (range(1, 7) if group else [2])
        ],
    }


def test_child_mechanism_requires_review_and_preserves_parent_on_reject_or_conflict(tmp_path):
    provider = FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode="json")), "stop"),
        (json.dumps(_authoring_response()), "stop"),
        (json.dumps(_numeric("原待审机制", group=True)), "stop"),
        (json.dumps(_numeric("第一次机制修改")), "stop"),
        (json.dumps(_numeric("第二次机制修改")), "stop"),
        (json.dumps(_numeric("第三次机制修改")), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        # Constellation proposals require a reviewed Typed source.
        run_id = _start_authoring(client, typed=True)
        url = _url(run_id)
        before = client.get(url).json()
        parent = client.post(f"{url}/propose-numeric", json={
            "expected_revision": before["revision"], "proposal_scope": "constellations",
        }).json()
        parent_id = parent["attempt_id"]
        original = copy.deepcopy(parent["numeric"])

        def generate():
            response = client.post(f"{url}/propose-numeric", json={
                "expected_revision": before["revision"], "target_constellation_id": "C2",
                "candidate_parent_attempt_id": parent_id, "allow_unapplied_retry": True,
            })
            assert response.status_code == 200, response.text
            return response.json()

        def current_run():
            return client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()

        first = generate()
        assert first["before"]["effect"] == "原待审机制"
        assert first["after"]["effect"] == "第一次机制修改"
        assert current_run()["authoring_numeric_proposal"]["numeric"] == original
        assert client.get(url).json()["draft"] == before["draft"]
        assert client.post(f"{url}/proposals/{first['attempt_id']}/constellations/resolve", json={
            "expected_revision": before["revision"], "resolutions": {"C2": "apply_ai"},
        }).status_code == 409
        rejected = client.post(f"{url}/proposals/{first['attempt_id']}/constellations/review", json={
            "expected_revision": before["revision"], "decision": "REJECT",
        })
        assert rejected.status_code == 200, rejected.text
        assert current_run()["authoring_constellation_modifications"] == []
        assert current_run()["authoring_numeric_proposal"]["numeric"] == original

        second = generate()
        accepted = client.post(f"{url}/proposals/{second['attempt_id']}/constellations/review", json={
            "expected_revision": before["revision"], "decision": "APPLY",
        })
        assert accepted.status_code == 200, accepted.text
        updated = accepted.json()["generation_run"]["authoring_numeric_proposal"]["numeric"]
        expected = copy.deepcopy(original)
        expected["constellations"][1]["effect"] = "第二次机制修改"
        assert updated == expected
        assert accepted.json()["draft"]["revision"] == before["revision"]
        assert accepted.json()["draft"]["draft"] == before["draft"]

        third = generate()
        edited = copy.deepcopy(before["draft"])
        edited["character_name"] = "用户较新的编辑"
        saved = client.put(url, json={"expected_revision": before["revision"], "base_draft": before["draft"], "draft": edited})
        assert saved.status_code == 200, saved.text
        conflict = client.post(f"{url}/proposals/{third['attempt_id']}/constellations/review", json={
            "expected_revision": before["revision"], "decision": "APPLY",
        })
        assert conflict.status_code == 409
        recovered = current_run()
        assert recovered["authoring_constellation_modifications"][0]["compatibility_status"] == "STALE"
        assert recovered["authoring_numeric_proposal"]["numeric"] == expected
        assert client.get(url).json()["draft"]["character_name"] == "用户较新的编辑"
        # A current revision alone cannot authorize applying an old mechanism intent.
        assert client.post(f"{url}/proposals/{third['attempt_id']}/constellations/review", json={
            "expected_revision": saved.json()["revision"], "decision": "APPLY",
        }).status_code == 409


def test_completed_saved_constellation_edit_restores_the_remaining_group(tmp_path):
    provider = FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode="json")), "stop"),
        (json.dumps(_authoring_response()), "stop"),
        (json.dumps(_numeric("原待审机制", group=True)), "stop"),
        (json.dumps(_numeric("已保存命座的新机制")), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        # Constellation proposals require a reviewed Typed source.
        run_id = _start_authoring(client, typed=True)
        url = _url(run_id)
        draft = client.get(url).json()
        group = client.post(f"{url}/propose-numeric", json={
            "expected_revision": draft["revision"], "proposal_scope": "constellations",
        }).json()
        applied = client.post(f"{url}/proposals/{group['attempt_id']}/constellations/resolve", json={
            "expected_revision": draft["revision"], "resolutions": {"C2": "apply_ai"},
        }).json()
        scoped = client.post(f"{url}/propose-numeric", json={
            "expected_revision": applied["revision"], "target_constellation_id": "C2", "allow_unapplied_retry": True,
        })
        assert scoped.status_code == 200, scoped.text
        resolved = client.post(f"{url}/proposals/{scoped.json()['attempt_id']}/constellations/resolve", json={
            "expected_revision": applied["revision"], "resolutions": {"C2": "apply_ai"},
        })
        assert resolved.status_code == 200, resolved.text
        run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert run["authoring_numeric_proposal"]["attempt_id"] == group["attempt_id"]
        remaining = {item["id"]: item["status"] for item in run["authoring_numeric_proposal"]["constellation_items"]}
        assert all(remaining[f"C{index}"] == "AVAILABLE" for index in (1, 3, 4, 5, 6))
        assert next(item for item in client.get(url).json()["draft"]["numeric"]["constellations"] if item["id"] == "C2")["effect"] == "已保存命座的新机制"
