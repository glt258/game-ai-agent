"""Shared bounded JSONL diagnostic writer under the user app-data directory."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path

from runtime_paths import resolve_app_data_directory

LOGGER = logging.getLogger(__name__)

DIAGNOSTIC_LOG_FILENAME = "web-errors.jsonl"
DIAGNOSTIC_LOG_MAX_BYTES = 1_048_576
DIAGNOSTIC_LOG_BACKUPS = 3


def diagnostic_log_path() -> Path:
    return resolve_app_data_directory() / "diagnostics" / DIAGNOSTIC_LOG_FILENAME


def rotate_diagnostic_log(
    path: Path,
    *,
    backups: int = DIAGNOSTIC_LOG_BACKUPS,
) -> None:
    for index in range(backups - 1, 0, -1):
        source = path.with_name(f"{path.name}.{index}")
        if source.exists():
            source.replace(path.with_name(f"{path.name}.{index + 1}"))
    path.replace(path.with_name(f"{path.name}.1"))


def persist_diagnostic_record(
    record: Mapping[str, object],
    *,
    path: Path | None = None,
    max_bytes: int = DIAGNOSTIC_LOG_MAX_BYTES,
    backups: int = DIAGNOSTIC_LOG_BACKUPS,
) -> None:
    """Append one safe diagnostic JSON line without raising to callers."""

    try:
        target = path if path is not None else diagnostic_log_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size >= max_bytes:
            rotate_diagnostic_log(target, backups=backups)
        with target.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(dict(record), ensure_ascii=True, separators=(",", ":")) + "\n")
    except OSError:
        LOGGER.warning("web_diagnostic_persist_failed")
