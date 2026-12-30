from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agents.official_character_authoring import load_reference_grounding
from along_street_resources import data_resource, data_root
from character_intelligence.intent.parser import DeterministicCharacterDesignIntentParser
from knowledge.loader import load_canon
from reference_corpus.loader import load_corpus_manifest, load_game_catalog
from story import load_story_repository

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SOURCE_DATA_ROOT = REPOSITORY_ROOT / "src" / "along_street_resources" / "data"


@pytest.fixture(autouse=True)
def _use_packaged_data_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALONG_STREET_DATA_ROOT", raising=False)


def _source_resource_names() -> set[str]:
    return {
        path.relative_to(SOURCE_DATA_ROOT).as_posix()
        for path in SOURCE_DATA_ROOT.rglob("*")
        if path.is_file() and path.suffix in {".yaml", ".yml", ".md"}
    }


def _traversable_resource_names(root) -> set[str]:
    names: set[str] = set()

    def visit(current, prefix: str = "") -> None:
        for child in current.iterdir():
            child_name = f"{prefix}{child.name}"
            if child.is_dir():
                visit(child, f"{child_name}/")
            elif child.is_file() and Path(child.name).suffix in {".yaml", ".yml", ".md"}:
                names.add(child_name)

    visit(root)
    return names


def test_packaged_resources_match_the_source_checkout() -> None:
    expected = _source_resource_names()
    actual = _traversable_resource_names(data_root())

    assert len(expected) == 71
    assert actual == expected
    assert data_resource("characters", "characters.yaml").is_file()
    manifest = load_corpus_manifest(
        data_resource(
            "reference_corpus", "characters", "_catalog", "corpus_manifest.yaml"
        )
    )
    assert manifest.baseline_id == "reference-corpus-v0.5"
    assert manifest.record_count == len(manifest.records) == 16
    assert "fixture_plan.yaml" not in "\n".join(sorted(expected))
    catalog = load_game_catalog(
        data_resource("reference_corpus", "characters", "_catalog", "games.yaml")
    )
    assert not {"test-game-alpha", "test-game-beta"} & set(catalog.games)


def test_default_runtime_entries_work_without_repository_cwd() -> None:
    source_path = repr(str(REPOSITORY_ROOT / "src"))
    script = f"""
import sys
sys.path.insert(0, {source_path})

from agents.official_character_authoring import load_reference_grounding
from character_intelligence.intent.parser import DeterministicCharacterDesignIntentParser
from knowledge.loader import load_canon
from story import load_story_repository

canon = load_canon()
story = load_story_repository()
grounding = load_reference_grounding("ordinary urban support character")
parser = DeterministicCharacterDesignIntentParser()
parsed = parser.parse("a support character")
assert canon["characters"]
assert story.definitions
assert grounding.total_records > 0
assert grounding.corpus_baseline_id == "reference-corpus-v0.5"
assert grounding.manifest_schema_version == "character-reference-corpus-manifest/0.2"
assert parsed.combat_role_profile is not None
print("runtime defaults ok")
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=REPOSITORY_ROOT.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        check=False,
    )

    if result.returncode:
        pytest.fail(
            "default runtime entry points failed outside the repository CWD:\n"
            f"stdout={result.stdout}\nstderr={result.stderr}"
        )


def test_explicit_filesystem_overrides_remain_supported(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    for relative in (
        "characters/characters.yaml",
        "characters/player_protagonist.yaml",
        "lore/lore.yaml",
        "knowledge/knowledge_rules.yaml",
        "knowledge/condition_scopes.yaml",
        "projects/projects.yaml",
        "cases/cases.yaml",
        "incidents/incidents.yaml",
        "knowledge/authorizations.yaml",
        "stories/story_canon.yaml",
        "stories/story_definitions.yaml",
        "factions/factions.yaml",
        "locations/cities.yaml",
    ):
        target = data_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data_resource(*relative.split("/")).read_text(encoding="utf-8"), encoding="utf-8")

    shutil.copytree(SOURCE_DATA_ROOT / "reference_corpus", data_dir / "reference_corpus")

    assert load_canon(data_dir)["characters"]
    assert load_story_repository(data_dir).definitions
    override_grounding = load_reference_grounding(
        "ordinary urban support character",
        corpus_root=data_dir / "reference_corpus" / "characters",
    )
    assert override_grounding.total_records == 16
    assert override_grounding.corpus_baseline_id == "reference-corpus-v0.5"


def test_configured_data_root_loads_the_complete_external_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_root = tmp_path / "external-data"
    shutil.copytree(SOURCE_DATA_ROOT, external_root)
    monkeypatch.setenv("ALONG_STREET_DATA_ROOT", str(external_root))

    assert data_root() == external_root
    assert _traversable_resource_names(data_root()) == _source_resource_names()
    assert load_canon()["characters"]
    assert load_story_repository().definitions


def test_incomplete_configured_data_root_fails_without_packaged_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_root = tmp_path / "external-data"
    shutil.copytree(SOURCE_DATA_ROOT, external_root)
    (external_root / "stories" / "story_canon.yaml").unlink()
    monkeypatch.setenv("ALONG_STREET_DATA_ROOT", str(external_root))

    with pytest.raises(FileNotFoundError, match="ALONG_STREET_DATA_ROOT is incomplete"):
        data_root()


@pytest.mark.parametrize(
    ("configured_root", "expected_error", "message"),
    [
        ("relative/data", ValueError, "absolute directory"),
        ("", ValueError, "non-empty absolute directory"),
    ],
)
def test_invalid_configured_data_root_fails_explicitly(
    configured_root: str,
    expected_error: type[Exception],
    message: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ALONG_STREET_DATA_ROOT", configured_root)

    with pytest.raises(expected_error, match=message):
        data_root()


def test_runtime_resource_smoke_output_is_json_serializable() -> None:
    result = {
        "resource_count": len(_traversable_resource_names(data_root())),
        "canon_characters": len(load_canon()["characters"]),
        "story_definitions": len(load_story_repository().definitions),
        "reference_records": load_reference_grounding("ordinary urban support character").total_records,
        "parser_type": type(DeterministicCharacterDesignIntentParser()).__name__,
    }
    assert json.loads(json.dumps(result)) == result
