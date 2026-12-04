from __future__ import annotations

from importlib.resources import files

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

import combat_semantics.design_catalog as design_catalog
import web.services.combat_design_guide as combat_design_guide
from combat_semantics.design_catalog import (
    CombatDesignCatalogError,
    load_combat_design_catalog,
)
from web.routes.combat_designer import router as combat_designer_router


def _empty_data_root(tmp_path):
    root = tmp_path / "empty-data-root"
    root.mkdir()
    return root


def _write_private_test_registry(root, *, content: str | None = None):
    registry_path = root / "combat_design" / "combat_design_v1.yaml"
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    if content is not None:
        registry_path.write_text(content, encoding="utf-8")
        return registry_path

    public_registry = (
        files("along_street_resources")
        .joinpath("public", "combat_design", "combat_design_public_v1.yaml")
    )
    document = yaml.safe_load(public_registry.read_text(encoding="utf-8"))
    document["attribute_registry"][0]["name"] = "Private override test marker"
    registry_path.write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return registry_path


def test_clean_default_loads_only_the_synthetic_public_registry(tmp_path, monkeypatch):
    empty_root = _empty_data_root(tmp_path)
    monkeypatch.delenv("ALONG_STREET_DATA_ROOT", raising=False)
    monkeypatch.setattr(design_catalog, "data_root", lambda: empty_root)

    catalog = load_combat_design_catalog()

    assert catalog.source_kind == "SYNTHETIC_PUBLIC"
    assert len(catalog.list_records(category="attribute")) == 6
    assert len(catalog.list_records(category="archetype")) == 6
    assert catalog.list_records(category="character_combat_reference") == ()
    assert [slot["id"] for slot in catalog.get("skill-slot-contract-v1")["slots"]] == [
        "passive",
        "E",
        "Q",
        "support",
        "R",
    ]
    for record in catalog.all_records():
        if record["record_type"] == "skill_slot_contract":
            source_refs = record["source_semantics"]["source_refs"]
        else:
            source_refs = record["source_refs"]
        assert source_refs
        assert all(source.startswith("synthetic:") for source in source_refs)


def test_explicit_private_root_wins_and_keeps_its_data(tmp_path, monkeypatch):
    private_root = tmp_path / "private-data"
    _write_private_test_registry(private_root)
    monkeypatch.setenv("ALONG_STREET_DATA_ROOT", str(private_root))
    monkeypatch.setattr(design_catalog, "data_root", lambda: private_root)

    catalog = load_combat_design_catalog()

    assert catalog.source_kind == "PRIVATE"
    assert catalog.get("kinetic")["name"] == "Private override test marker"


def test_explicit_private_root_never_falls_back_to_public(tmp_path, monkeypatch):
    private_root = _empty_data_root(tmp_path)
    monkeypatch.setenv("ALONG_STREET_DATA_ROOT", str(private_root))
    monkeypatch.setattr(design_catalog, "data_root", lambda: private_root)

    with pytest.raises(CombatDesignCatalogError, match="ALONG_STREET_DATA_ROOT is configured"):
        load_combat_design_catalog()


def test_explicit_data_dir_without_private_registry_does_not_fall_back(tmp_path):
    with pytest.raises(CombatDesignCatalogError, match="explicitly selected private"):
        load_combat_design_catalog(tmp_path)


def test_explicit_private_registry_yaml_error_has_location_without_source_excerpt(
    tmp_path,
    monkeypatch,
):
    private_root = tmp_path / "private-data"
    _write_private_test_registry(private_root, content="schema_version: [broken\n")
    monkeypatch.setenv("ALONG_STREET_DATA_ROOT", str(private_root))
    monkeypatch.setattr(design_catalog, "data_root", lambda: private_root)

    with pytest.raises(CombatDesignCatalogError, match=r"invalid YAML at line \d+, column") as error:
        load_combat_design_catalog()
    assert "broken" not in str(error.value)


def test_design_guide_route_uses_public_payload_without_repository_docs(
    tmp_path,
    monkeypatch,
):
    empty_root = _empty_data_root(tmp_path)
    monkeypatch.delenv("ALONG_STREET_DATA_ROOT", raising=False)
    monkeypatch.setattr(design_catalog, "data_root", lambda: empty_root)
    monkeypatch.setattr(
        combat_design_guide,
        "_read_reaction_proposal_document",
        lambda: pytest.fail("public Guide must not read the project-specific proposal document"),
    )

    app = FastAPI()
    app.include_router(combat_designer_router, prefix="/api")
    with TestClient(
        app,
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 50_000),
    ) as client:
        response = client.get("/api/combat-designer/design-guide")

    assert response.status_code == 200, response.text
    guide = response.json()
    assert guide["schema_version"] == "web-combat-design-guide/0.1"
    assert len(guide["attributes"]) == 6
    assert len(guide["professions"]) == 6
    summary = guide["reaction_summary"]
    assert summary["approval_status"] == "NOT_APPLICABLE_SYNTHETIC_DEMO"
    assert isinstance(summary["confirmed_rule_count"], int)
    assert isinstance(summary["experiment_record_count"], int)
    for field in (
        "proposal_status",
        "experiment_status",
        "common_trigger_condition",
        "formal_numeric_status",
    ):
        assert isinstance(summary[field], str)
    assert all(
        isinstance(record["id"], str)
        and isinstance(record["name"], str)
        and isinstance(record["design_status"], str)
        for record in guide["attributes"]
    )
    assert all(
        isinstance(record["id"], str)
        and isinstance(record["name"], str)
        and isinstance(record["core_action_verbs"], list)
        and isinstance(record["design_limits"], list)
        for record in guide["professions"]
    )
    assert guide["reactions"][0]["concept_status"] == "SYNTHETIC_PUBLIC_DEMO"
    assert "合成公共 Registry 示例" in guide["reactions"][0]["experiment_summary"]
    assert guide["reactions"][0]["proposal"] is None
