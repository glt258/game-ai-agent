"""Verify the offline boundary itself, rather than trusting an empty API key."""

import os
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from along_street_resources import data_root
from runtime_paths import resolve_database_path
from web.services.canon import CanonReadApplication
from web.services.llm_provider_settings import LocalLLMProviderSettingsStore


def test_synthetic_world_has_independent_characters_organization_and_lore(tmp_path):
    root = data_root()
    assert root.is_relative_to(tmp_path)
    canon = CanonReadApplication()
    assert canon.get("test_striker").entity_id == "test_striker"
    assert canon.get("test_guild").entity_id == "test_guild"
    assert canon.get("test_lore").entity_id == "test_lore"
    assert resolve_database_path().is_relative_to(tmp_path)
    assert LocalLLMProviderSettingsStore().path.is_relative_to(tmp_path)


def test_private_data_database_and_paid_network_are_fail_closed(tmp_path):
    repository = Path(__file__).resolve().parents[1]
    with pytest.raises(AssertionError, match="private Canon access"):
        (repository / "src/along_street_resources/data/characters/characters.yaml").read_text()
    with pytest.raises(AssertionError, match="under tmp_path"):
        sqlite3.connect(str(repository / "not-a-test-database.sqlite3"))
    with socket.socket() as client:
        with pytest.raises(AssertionError, match="external Provider"):
            client.connect(("203.0.113.1", 443))
    missing = tmp_path / "missing-world/characters/characters.yaml"
    with pytest.raises(FileNotFoundError):
        missing.read_text()


def test_combat_imports_do_not_open_packaged_or_private_canon(tmp_path):
    """Audit collection-time imports before pytest's per-test injection runs."""
    repository = Path(__file__).resolve().parents[1]
    script = """
import sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root / 'src'))
def deny_private_open(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)):
        path = Path(args[0]).resolve()
        for private in (root / 'src/along_street_resources/data', root / 'private'):
            if path.is_relative_to(private):
                raise RuntimeError('Import tried to open private Canon')
sys.addaudithook(deny_private_open)
import web.app
from character_intelligence.combat_skillkit_creative_ir import CombatSkillKitMechanicIntentIRV1
from combat_semantics.mechanic_ir import MechanicProgramV1
"""
    environment = os.environ.copy()
    environment.pop("ALONG_STREET_DATA_ROOT", None)
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(repository)],
        cwd=tmp_path, env=environment, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
