"""Project the World Bible ability definition into Character Generation V2 prompts.

WHY: V2 asks for a "conceptual weapon", but the World Bible says what a
character can actually do. An individual bias (个体偏置) is one describable
personal rule that shifts reality in a small, self-consistent way; it is not
element magic and it is not a job skill. Without that definition in the prompt,
the model reliably writes a job plus a fancy weapon and never uses the ability
system the setting already has.

INVARIANT: the rule text stays in the Canon resource. This module only selects
the paragraphs that define bias, so prompt guidance can never become a second
definition of the ability system.
"""

from __future__ import annotations

import re
from functools import lru_cache

from along_street_resources import data_resource

WORLD_ABILITY_CANON_SOURCE = "world_bible.md#4"

# The section that defines bias itself, plus the hard rules that bound it.
# RULE-003 states the mechanism, RULE-004 requires a describable personal rule,
# RULE-005 allows growth tied to experience, and RULE-036 fixes the boundary.
_ABILITY_SECTION_HEADING = "## 4. 异能力到底是什么"
_ABILITY_RULE_IDS = ("RULE-003", "RULE-004", "RULE-005", "RULE-036")

_RULE_PATTERN = re.compile(r"- \*\*(RULE-\d+)：\*\*\s*(.+)")


def _section_body(text: str, heading: str) -> str:
    """Return one Markdown section as compact prose, or "" when absent."""

    heading_start = text.find(heading)
    if heading_start < 0:
        return ""
    body_start = text.find("\n", heading_start)
    if body_start < 0:
        return ""
    next_heading = text.find("\n## ", body_start)
    body = text[body_start : next_heading if next_heading >= 0 else len(text)]
    # Only the definition is authoritative here. The following illustrative
    # examples and everyday applications should not set a playable design scale.
    definition, _, _ = body.partition("例如：")
    return " ".join(line.strip() for line in definition.splitlines() if line.strip())


def _rule_statements(text: str) -> dict[str, str]:
    return {
        match.group(1): match.group(2).strip()
        for match in _RULE_PATTERN.finditer(text)
    }


def project_world_ability_canon() -> tuple[str, ...]:
    """Return the Canon paragraphs that define individual bias.

    Raises OSError when the Canon resource is unreadable: a missing ability
    definition would silently recreate the job-plus-weapon failure this
    projection exists to prevent.
    """

    # Data roots can change within one process. A no-argument cache would
    # reuse the previous world's rules, even when the new resource is missing.
    text = data_resource("canon", "world_bible.md").read_text(encoding="utf-8")
    return _project_ability_rules(text)


@lru_cache(maxsize=1)
def _project_ability_rules(text: str) -> tuple[str, ...]:
    statements: list[str] = []
    section = _section_body(text, _ABILITY_SECTION_HEADING)
    if section:
        statements.append(f"[HARD_CANON {WORLD_ABILITY_CANON_SOURCE}] {section}")
    rules = _rule_statements(text)
    for rule_id in _ABILITY_RULE_IDS:
        statement = rules.get(rule_id)
        if statement:
            statements.append(f"[HARD_CANON {rule_id}] {statement}")
    return tuple(statements)


__all__ = [
    "WORLD_ABILITY_CANON_SOURCE",
    "project_world_ability_canon",
]
