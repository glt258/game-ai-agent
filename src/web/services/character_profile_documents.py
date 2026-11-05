"""Read one role-specific section from the local private character guide.

The guide is a creative reference, not Canon. This reader only returns a
uniquely matched character section and keeps source text out of task audits.
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

_GUIDE_PATH_ENV = "GAME_AI_AGENT_CHARACTER_PROFILE_GUIDE_PATH"
_DEFAULT_GUIDE_RELATIVE_PATH = Path(
    "private/along-street-world/output/world_guide/along_street_world_guide_v2.md"
)
_MAX_GUIDE_BYTES = 2_000_000
_MAX_PROFILE_SECTION_BYTES = 6_000
_OMISSION_MARKER = "…[部分角色资料因上下文预算省略；来源仍保留为本机私有参考]…"

_PERSON_PROFILE_TERMS = (
    "性格", "个性", "性情", "行为", "习惯", "说话", "语言", "表达", "幽默",
    "情绪", "关系", "社交", "兴趣", "爱好", "动机", "价值观", "审美",
    "personality", "behavior", "habit", "speech", "voice", "relationship",
    "interest", "motivation", "value", "emotion",
)
_COMBAT_PROFILE_TERMS = ("战斗", "能力", "技能", "机制", "定位", "combat", "ability", "skill")


def default_character_profile_guide_path() -> Path:
    """Resolve the explicit local override or this workspace's private guide."""

    configured_path = os.environ.get(_GUIDE_PATH_ENV)
    if configured_path:
        configured = Path(configured_path).expanduser()
        if not configured.is_absolute():
            raise ValueError(f"{_GUIDE_PATH_ENV} must be an absolute path.")
        return configured.resolve()
    workspace_root = Path(__file__).resolve().parents[3]
    return (workspace_root / _DEFAULT_GUIDE_RELATIVE_PATH).resolve()


class LocalCharacterProfileGuide:
    """Extract one bounded Markdown section using unique exact role headings."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path).resolve()

    def read_for_character(
        self,
        character_id: str,
        candidate_titles: Sequence[str],
        *,
        expected_source_version: str | None = None,
    ) -> dict[str, Any]:
        """Return role-specific source metadata and excerpt, never a whole guide."""

        if not self._path.is_file():
            return self.unavailable_result("UNAVAILABLE", character_id)

        try:
            stat = self._path.stat()
            if stat.st_size > _MAX_GUIDE_BYTES:
                return self.unavailable_result("SOURCE_TOO_LARGE", character_id)
            raw = self._path.read_bytes()
        except PermissionError:
            return self.unavailable_result("ACCESS_DENIED", character_id)
        except OSError:
            return self.unavailable_result("READ_FAILED", character_id)

        source_version = hashlib.sha256(raw).hexdigest()
        if expected_source_version and source_version != expected_source_version:
            result = self.unavailable_result("SOURCE_CHANGED", character_id)
            result["source_version"] = source_version
            return result

        try:
            document = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            result = self.unavailable_result("READ_FAILED", character_id)
            result["source_version"] = source_version
            return result

        target_titles = {_normalize_heading(title) for title in candidate_titles if title.strip()}
        target_titles.discard("")
        headings = _markdown_headings(document)
        matches = [item for item in headings if _normalize_heading(item[2]) in target_titles]
        if not matches:
            result = self.unavailable_result("NO_MATCH", character_id)
            result["source_version"] = source_version
            return result
        if len(matches) != 1:
            result = self.unavailable_result("AMBIGUOUS_MATCH", character_id)
            result["source_version"] = source_version
            return result

        heading_line, heading_level, _heading = matches[0]
        lines = document.splitlines()
        section_end = len(lines)
        for line_index, level, _title in headings:
            if line_index > heading_line and level <= heading_level:
                section_end = line_index
                break
        section = "\n".join(lines[heading_line:section_end]).strip()
        excerpt, truncated, omitted_unit_count = _select_profile_section(section)
        section_digest = hashlib.sha256(section.encode("utf-8")).hexdigest()
        return {
            **self.unavailable_result("MATCHED", character_id),
            "available": True,
            "source_version": source_version,
            "section_fingerprint": section_digest,
            "match_method": "UNIQUE_EXACT_DISPLAY_NAME_OR_ALIAS_HEADING",
            "source_modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            "excerpt": excerpt,
            "excerpt_bytes": len(excerpt.encode("utf-8")),
            "truncated": truncated,
            "omitted_unit_count": omitted_unit_count,
        }

    @staticmethod
    def metadata_only(source: dict[str, Any]) -> dict[str, Any]:
        """Keep only safe source metadata for run persistence and diagnostics."""

        return {
            key: value
            for key, value in source.items()
            if key != "excerpt"
        }

    @staticmethod
    def unavailable_result(status: str, character_id: str | None = None) -> dict[str, Any]:
        return {
            "status": status,
            "character_id": character_id,
            "available": False,
            "source_kind": "LOCAL_PRIVATE_PROFILE_REFERENCE",
            "source_label": "本机角色设定指南 v2",
            "authority": "REFERENCE_ONLY_NOT_CANON",
            "source_version": None,
            "section_fingerprint": None,
            "match_method": None,
            "source_modified_at": None,
            "excerpt": None,
            "excerpt_bytes": 0,
            "truncated": False,
            "omitted_unit_count": 0,
        }


def _markdown_headings(document: str) -> list[tuple[int, int, str]]:
    headings: list[tuple[int, int, str]] = []
    for line_index, line in enumerate(document.splitlines()):
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if match:
            headings.append((line_index, len(match.group(1)), match.group(2).strip()))
    return headings


def _normalize_heading(value: str) -> str:
    normalized = re.sub(r"[`*_~]", "", value)
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip().casefold()


def _select_profile_section(section: str) -> tuple[str, bool, int]:
    encoded_size = len(section.encode("utf-8"))
    if encoded_size <= _MAX_PROFILE_SECTION_BYTES:
        return section, False, 0

    lines = section.splitlines()
    if not lines:
        return "", True, 0
    heading = lines[0].strip()
    paragraphs = [
        block.strip()
        for block in re.split(r"\n\s*\n", "\n".join(lines[1:]))
        if block.strip()
    ]
    units: list[tuple[int, str]] = []
    for paragraph_index, paragraph in enumerate(paragraphs):
        if len(paragraph.encode("utf-8")) <= _MAX_PROFILE_SECTION_BYTES:
            units.append((paragraph_index, paragraph))
            continue
        sentences = [
            sentence.strip()
            for sentence in re.split(r"(?<=[。！？!?；;])\s*", paragraph)
            if sentence.strip()
        ]
        units.extend((paragraph_index, sentence) for sentence in sentences)

    fixed_bytes = len((heading + "\n\n" + _OMISSION_MARKER).encode("utf-8"))
    remaining_bytes = max(0, _MAX_PROFILE_SECTION_BYTES - fixed_bytes)
    ranked_units = sorted(
        enumerate(units),
        key=lambda item: (-profile_text_relevance(item[1][1]), item[0]),
    )
    selected_indexes: set[int] = set()
    used_bytes = 0
    for unit_index, (_paragraph_index, unit) in ranked_units:
        unit_bytes = len(unit.encode("utf-8"))
        separator_bytes = 2
        if unit_bytes + separator_bytes > remaining_bytes - used_bytes:
            continue
        selected_indexes.add(unit_index)
        used_bytes += unit_bytes + separator_bytes

    selected = [units[index][1] for index in sorted(selected_indexes)]
    omitted_unit_count = len(units) - len(selected)
    excerpt_parts = [heading, _OMISSION_MARKER, *selected]
    return "\n\n".join(part for part in excerpt_parts if part), True, omitted_unit_count


def profile_text_relevance(text: str) -> int:
    """Rank profile paragraphs above generic background during bounded selection."""

    normalized = text.casefold()
    if any(term.casefold() in normalized for term in _PERSON_PROFILE_TERMS):
        return 3
    if any(term.casefold() in normalized for term in _COMBAT_PROFILE_TERMS):
        return 2
    return 1
