from __future__ import annotations

import json
from pathlib import Path

import pytest

from agents.character_generation import CharacterDraft
from persistence import PersistenceConfigurationError, PersistenceUnitOfWork
from runtime_paths import (
    RuntimePathError,
    physical_file_identity,
    resolve_app_data_directory,
    resolve_database_path,
    resolve_database_source_mode,
)


def test_explicit_database_override_wins_and_preserves_native_path_semantics(
    tmp_path: Path,
) -> None:
    relative = Path("relative") / "studio.db"
    assert (
        resolve_database_path(relative, environ={"GAME_AI_AGENT_DB_PATH": "ignored.db"}) == relative
    )
    assert resolve_database_path(
        "~/custom/studio.db", environ={"GAME_AI_AGENT_DB_PATH": "ignored.db"}
    ) == Path("~/custom/studio.db")


@pytest.mark.parametrize(
    ("environ", "explicit_path", "expected"),
    (
        (
            {"GAME_AI_AGENT_DB_SOURCE_MODE": "scheduled_snapshot", "GAME_AI_AGENT_DB_PATH": ""},
            None,
            "scheduled_snapshot",
        ),
        ({"GAME_AI_AGENT_DB_SOURCE_MODE": "not-a-mode"}, "C:/x/a.db", "explicit"),
        (
            {"GAME_AI_AGENT_DB_SOURCE_MODE": "scheduled_snapshot", "GAME_AI_AGENT_DB_PATH": "env.db"},
            "flag.db",
            "scheduled_snapshot",
        ),
        ({"GAME_AI_AGENT_DB_PATH": ""}, "C:/x/flag.db", "explicit"),
        ({"GAME_AI_AGENT_DB_PATH": ""}, "", "explicit"),
        ({"GAME_AI_AGENT_DB_PATH": ""}, Path("relative.db"), "explicit"),
        (
            {"GAME_AI_AGENT_DB_PATH": ""},
            "C:/Users/x/AppData/Local/Temp/game-ai-agent-studio-runtime/snapshot.sqlite3",
            "explicit",
        ),
        (
            {"GAME_AI_AGENT_DB_PATH": "C:/msix/LocalCache/Local/game-ai-agent/studio.db"},
            None,
            "environment",
        ),
        ({"GAME_AI_AGENT_DB_PATH": ""}, None, "default"),
        ({"GAME_AI_AGENT_DB_PATH": "env.db"}, "flag.db", "explicit"),
    ),
)
def test_resolve_database_source_mode_classifies_without_touching_paths(
    environ: dict[str, str],
    explicit_path: str | Path | None,
    expected: str,
) -> None:
    assert resolve_database_source_mode(explicit_path, environ=environ) == expected


def test_resolve_database_source_mode_reads_the_process_environment(monkeypatch) -> None:
    monkeypatch.delenv("GAME_AI_AGENT_DB_PATH", raising=False)
    monkeypatch.setenv("GAME_AI_AGENT_DB_SOURCE_MODE", "scheduled_snapshot")
    assert resolve_database_source_mode(None) == "scheduled_snapshot"


@pytest.mark.parametrize(
    ("platform", "environ", "home", "expected"),
    (
        (
            "win32",
            {"LOCALAPPDATA": r"C:\Users\测试\AppData\Local"},
            Path(r"C:\Users\Test"),
            Path(r"C:\Users\测试\AppData\Local") / "game-ai-agent",
        ),
        (
            "linux",
            {"XDG_DATA_HOME": "/home/test/项目/.data"},
            Path("/home/test/项目"),
            Path("/home/test/项目/.data/game-ai-agent"),
        ),
        (
            "linux",
            {},
            Path("/home/test/项目"),
            Path("/home/test/项目/.local/share/game-ai-agent"),
        ),
        (
            "darwin",
            {"XDG_DATA_HOME": "/ignored"},
            Path("/Users/test/项目"),
            Path("/Users/test/项目/Library/Application Support/game-ai-agent"),
        ),
    ),
)
def test_platform_app_data_contract(
    platform: str,
    environ: dict[str, str],
    home: Path,
    expected: Path,
) -> None:
    assert resolve_app_data_directory(platform=platform, environ=environ, home=home) == expected
    assert resolve_database_path(platform=platform, environ=environ, home=home) == (
        expected / "studio.db"
    )


def test_app_data_resolution_is_pure_and_cwd_independent(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    expected = tmp_path.parent / "用户数据" / "game-ai-agent"

    resolved = resolve_app_data_directory(
        platform="linux",
        environ={"XDG_DATA_HOME": str(tmp_path.parent / "用户数据")},
        home=tmp_path / "unused-home",
    )

    assert resolved == expected
    assert not resolved.exists()
    assert Path.cwd() not in resolved.parents


def test_missing_home_fails_without_none_path(monkeypatch) -> None:
    def fail_home() -> Path:
        raise RuntimeError("home unavailable")

    monkeypatch.setattr(Path, "home", fail_home)
    with pytest.raises(RuntimePathError, match="home directory"):
        resolve_app_data_directory(platform="linux", environ={})


def test_unwritable_database_parent_raises_typed_error_without_cwd_fallback(tmp_path: Path) -> None:
    blocked_parent = tmp_path / "not-a-directory"
    blocked_parent.write_text("file", encoding="utf-8")

    with pytest.raises(PersistenceConfigurationError):
        PersistenceUnitOfWork(blocked_parent / "studio.db")

    assert not (Path.cwd() / "studio.db").exists()


def test_physical_file_identity_distinguishes_two_database_files(tmp_path: Path) -> None:
    first = tmp_path / "first.sqlite3"
    second = tmp_path / "second.sqlite3"
    first.write_bytes(b"first")
    second.write_bytes(b"second")

    assert physical_file_identity(first) == physical_file_identity(first.resolve())
    assert physical_file_identity(first) != physical_file_identity(second)


def test_managed_unit_of_work_does_not_create_a_missing_database(
    tmp_path: Path, monkeypatch
) -> None:
    database_path = tmp_path / "studio.sqlite3"
    with PersistenceUnitOfWork(database_path):
        pass
    identity = physical_file_identity(database_path)
    database_path.unlink()
    monkeypatch.setenv("GAME_AI_AGENT_DB_FILE_IDENTITY", identity)

    with pytest.raises(PersistenceConfigurationError, match="database path"):
        PersistenceUnitOfWork(database_path)

    assert not database_path.exists()


def test_managed_unit_of_work_rejects_a_replaced_database_file(
    tmp_path: Path, monkeypatch
) -> None:
    from persistence.errors import PersistenceConfigurationError

    database_path = tmp_path / "studio.sqlite3"
    with PersistenceUnitOfWork(database_path):
        pass
    monkeypatch.setenv("GAME_AI_AGENT_DB_FILE_IDENTITY", "wrong-volume:wrong-file")

    with pytest.raises(PersistenceConfigurationError, match="different physical file"):
        PersistenceUnitOfWork(database_path)


def test_installed_runtime_path_and_character_round_trip_outside_repository(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    database_path = tmp_path / "中文" / "studio.db"
    draft = CharacterDraft(draft_id="draft_runtime", status="draft", name="测试角色")

    with PersistenceUnitOfWork(database_path) as unit:
        created = unit.characters.create(draft)
        assert unit.schema_version == 11

    with PersistenceUnitOfWork(database_path) as unit:
        restored = unit.characters.get_character(created.character_id)

    assert restored.current_revision.draft.name == "测试角色"
    assert (
        json.loads(json.dumps(restored.current_revision.draft.to_dict(), ensure_ascii=False))[
            "name"
        ]
        == "测试角色"
    )
