"""Authoring Draft names persist as presentation metadata, not design content."""

from __future__ import annotations

from fastapi.testclient import TestClient

from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    CombatAuthoringFinalizationV1,
)
from persistence import PersistenceUnitOfWork
from test_combat_designer_v2 import _world_root
from web.app import create_app
from web.services.combat_designer import (
    CombatSkillKitDesignerApplication,
    _authoring_canon_snapshot,
    _authoring_runtime_gap_digest,
    _authoring_runtime_gaps,
    _content_sha256,
)
from web.services.combat_world import LocalCombatWorldAdapter


def test_authoring_draft_names_persist_and_rename_preserves_finalized_design(tmp_path):
    database_path = tmp_path / "studio.sqlite3"
    world = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    character = world.get_character("char_kinetic")
    service = CombatSkillKitDesignerApplication(database_path, world_adapter=world)

    draft = CombatAuthoringDraftV1(
        run_id="name-metadata-run",
        character_name=character.display_name,
        display_name="真昼 · 初版",
        creative_brief="保留原有设计内容。",
        combat_identity=character.kit["combat_identity"],
    )
    snapshot_before_name = _authoring_canon_snapshot(draft)
    runtime_gap_digest = _authoring_runtime_gap_digest(_authoring_runtime_gaps(draft))
    draft.finalization = CombatAuthoringFinalizationV1(
        status="FINALIZED",
        finalized_at="2026-11-24T12:00:00+00:00",
        finalized_revision=1,
        source_revision=1,
        design_id="design-name-metadata",
        content_version=1,
        content_digest=_content_sha256(snapshot_before_name),
        runtime_gap_acknowledgement_digest=runtime_gap_digest,
    )
    with PersistenceUnitOfWork(database_path) as unit:
        record = unit.combat_skillkit_drafts.create(
            character.character_id,
            draft.schema_version,
            character.source_fingerprint,
            draft.model_dump(mode="json"),
        )

    app = create_app(database_path=database_path, combat_designer_service=service)
    with TestClient(app) as client:
        listed = client.get("/api/combat-designer/drafts")
        assert listed.status_code == 200, listed.text
        summary = next(item for item in listed.json()["authoring_drafts"] if item["draft_id"] == record.draft_id)
        assert summary["display_name"] == "真昼 · 初版"

        renamed = client.patch(
            f"/api/combat-designer/authoring-drafts/{record.draft_id}/name",
            json={"expected_revision": 1, "display_name": "真昼 · 空间弹道方案"},
        )
        assert renamed.status_code == 200, renamed.text
        renamed_body = renamed.json()
        assert renamed_body["revision"] == 2
        assert renamed_body["draft"]["display_name"] == "真昼 · 空间弹道方案"
        assert renamed_body["creative_status"] == "FINALIZED"
        assert renamed_body["draft"]["finalization"]["finalized_revision"] == 2
        assert _authoring_canon_snapshot(CombatAuthoringDraftV1.model_validate(renamed_body["draft"])) == snapshot_before_name

        stale = client.patch(
            f"/api/combat-designer/authoring-drafts/{record.draft_id}/name",
            json={"expected_revision": 1, "display_name": "覆盖旧版本"},
        )
        assert stale.status_code == 409

        copied = client.post(
            f"/api/combat-designer/authoring-drafts/{record.draft_id}/copy",
            json={"expected_revision": 2, "display_name": "真昼 · 备选方案"},
        )
        assert copied.status_code == 201, copied.text
        copied_id = copied.json()["draft_id"]

    # A second client proves the custom title comes from persistent Draft data.
    with TestClient(app) as new_client:
        reopened = new_client.get(f"/api/combat-designer/authoring-drafts/{record.draft_id}")
        copied = new_client.get(f"/api/combat-designer/authoring-drafts/{copied_id}")
    assert reopened.json()["draft"]["display_name"] == "真昼 · 空间弹道方案"
    assert copied.json()["draft"]["display_name"] == "真昼 · 备选方案"
