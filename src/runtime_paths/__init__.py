"""Portable paths shared by the installed runtime and local Studio tools."""

from __future__ import annotations

import hashlib
import os
import stat
import sys
from collections.abc import Mapping
from pathlib import Path

APP_DATA_DIRECTORY_NAME = "game-ai-agent"
DEFAULT_DATABASE_FILENAME = "studio.db"


class RuntimePathError(RuntimeError):
    """Raised when a required user-facing runtime path cannot be resolved."""


def fingerprint_path(value: str | Path) -> str:
    """Return a stable, non-reversible identifier for a resolved local path."""

    normalized = os.path.normcase(str(Path(value).resolve(strict=False)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def physical_file_identity(value: str | Path) -> str:
    """Return a volume-and-file identity for an existing regular file.

    WHY: Windows MSIX virtualization can map one logical LocalAppData path to
    different physical files in packaged and unpackaged processes. On Windows,
    ``st_dev`` and ``st_ino`` expose the volume serial and file index, so this
    identity remains tied to the file SQLite actually opens rather than its
    configured path string.
    """

    path = Path(value)
    try:
        metadata = path.stat()
    except OSError as error:
        raise RuntimePathError(f"Unable to identify file: {path}") from error
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_ino == 0:
        raise RuntimePathError(f"Path does not identify a regular file: {path}")
    return f"{metadata.st_dev:x}:{metadata.st_ino:x}"


def _home_directory(home: Path | None) -> Path:
    if home is not None:
        return Path(home)
    try:
        return Path.home()
    except (OSError, RuntimeError) as error:
        raise RuntimePathError("Unable to resolve the current user's home directory") from error


def resolve_app_data_directory(
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the app-data directory without creating it.

    ``platform``, ``environ`` and ``home`` are injectable for portable tests;
    production callers use the current process values.
    """

    environment = os.environ if environ is None else environ
    platform_name = (platform or sys.platform).lower()
    if platform_name in {"win32", "windows"}:
        root = environment.get("LOCALAPPDATA")
        if root:
            return Path(root) / APP_DATA_DIRECTORY_NAME
        return _home_directory(home) / "AppData" / "Local" / APP_DATA_DIRECTORY_NAME
    if platform_name == "darwin":
        return _home_directory(home) / "Library" / "Application Support" / APP_DATA_DIRECTORY_NAME

    root = environment.get("XDG_DATA_HOME")
    if root:
        return Path(root) / APP_DATA_DIRECTORY_NAME
    return _home_directory(home) / ".local" / "share" / APP_DATA_DIRECTORY_NAME


_ALLOWED_DATABASE_SOURCE_MODES = frozenset(
    {"default", "environment", "explicit", "scheduled_snapshot"}
)


def resolve_database_source_mode(
    explicit_database_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Classify the Studio database source without touching the filesystem.

    Priority: a valid ``GAME_AI_AGENT_DB_SOURCE_MODE`` override, then an
    explicitly selected database path (``--db-path`` / the ``create_app``
    argument; an empty string still counts as explicit), then
    ``GAME_AI_AGENT_DB_PATH``, then the default AppData location. Pure lookup:
    resolves no path, reads no database and never mutates the environment.
    """

    environment = os.environ if environ is None else environ
    configured_mode = environment.get("GAME_AI_AGENT_DB_SOURCE_MODE")
    if configured_mode in _ALLOWED_DATABASE_SOURCE_MODES:
        return configured_mode
    if explicit_database_path is not None:
        return "explicit"
    if environment.get("GAME_AI_AGENT_DB_PATH"):
        return "environment"
    return "default"


def resolve_database_path(
    value: str | Path | None = None,
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the SQLite path using explicit override, env, then app data.

    Explicit paths retain native ``Path`` semantics: relative values are
    relative to the process CWD, ``~`` is not expanded, and shell-style
    environment expansion is not performed.
    """

    if value is not None:
        return Path(value)
    environment = os.environ if environ is None else environ
    configured = environment.get("GAME_AI_AGENT_DB_PATH")
    if configured:
        return Path(configured)
    return (
        resolve_app_data_directory(
            platform=platform,
            environ=environment,
            home=home,
        )
        / DEFAULT_DATABASE_FILENAME
    )


__all__ = [
    "APP_DATA_DIRECTORY_NAME",
    "DEFAULT_DATABASE_FILENAME",
    "RuntimePathError",
    "fingerprint_path",
    "physical_file_identity",
    "resolve_app_data_directory",
    "resolve_database_path",
    "resolve_database_source_mode",
]
