"""Offline tests for bounded, role-scoped private guide extraction."""

from __future__ import annotations

from pathlib import Path

from web.services.character_profile_documents import LocalCharacterProfileGuide


def test_guide_returns_only_the_unique_character_section_and_safe_metadata(tmp_path: Path):
    guide_path = tmp_path / "private-guide.md"
    guide_path.write_text(
        "# Private guide\n\n"
        "## Character A\n\nPERSONAL_PROFILE_A_ONLY\n\n"
        "## Character B\n\nPERSONAL_PROFILE_B_ONLY\n",
        encoding="utf-8",
    )
    guide = LocalCharacterProfileGuide(guide_path)

    result = guide.read_for_character("char_a", ["Character A"])
    persisted_metadata = guide.metadata_only(result)

    assert result["status"] == "MATCHED"
    assert result["character_id"] == "char_a"
    assert result["match_method"] == "UNIQUE_EXACT_DISPLAY_NAME_OR_ALIAS_HEADING"
    assert "PERSONAL_PROFILE_A_ONLY" in result["excerpt"]
    assert "PERSONAL_PROFILE_B_ONLY" not in result["excerpt"]
    assert persisted_metadata["section_fingerprint"] == result["section_fingerprint"]
    assert "excerpt" not in persisted_metadata
    assert "PERSONAL_PROFILE_A_ONLY" not in str(persisted_metadata)


def test_guide_rejects_ambiguous_and_unmatched_headings_without_returning_text(tmp_path: Path):
    guide_path = tmp_path / "ambiguous-guide.md"
    guide_path.write_text(
        "## Character A\n\nFIRST_PRIVATE_SECTION\n\n"
        "## Character A\n\nSECOND_PRIVATE_SECTION\n",
        encoding="utf-8",
    )
    guide = LocalCharacterProfileGuide(guide_path)

    ambiguous = guide.read_for_character("char_a", ["Character A"])
    unmatched = guide.read_for_character("char_b", ["Character B"])

    assert ambiguous["status"] == "AMBIGUOUS_MATCH"
    assert ambiguous["excerpt"] is None
    assert unmatched["status"] == "NO_MATCH"
    assert unmatched["excerpt"] is None


def test_long_guide_section_selects_midsection_personality_before_generic_text(tmp_path: Path):
    guide_path = tmp_path / "long-guide.md"
    guide_path.write_text(
        "## Character A\n\n"
        + ("背景记录与地点描述。" * 800)
        + "\n\n性格与行为：MIDDLE_PERSONALITY_ANCHOR。"
        + ("角色关系补充说明。" * 800)
        + "\n\n"
        + ("版本与场景补充。" * 800)
        + "\n",
        encoding="utf-8",
    )
    guide = LocalCharacterProfileGuide(guide_path)

    result = guide.read_for_character("char_a", ["Character A"])

    assert result["status"] == "MATCHED"
    assert result["truncated"] is True
    assert result["omitted_unit_count"] > 0
    assert result["excerpt_bytes"] <= 6_000
    assert "MIDDLE_PERSONALITY_ANCHOR" in result["excerpt"]
    assert "部分角色资料因上下文预算省略" in result["excerpt"]
