"""Scope and structural review for Design-first Markdown proposals."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from character_intelligence.combat_skillkit_v2 import (
    ALL_SKILL_SLOTS,
    CONSTELLATION_3_FIXED_EFFECT_WITH_R,
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    REQUIRED_SKILL_SLOTS,
)
from combat_semantics.design_catalog import CombatDesignCatalogError, load_combat_design_catalog


class DeliverableScope(str, Enum):
    SKILLS_ONLY = "SKILLS_ONLY"
    SKILLS_AND_CONSTELLATIONS = "SKILLS_AND_CONSTELLATIONS"
    FULL_CHARACTER_DESIGN = "FULL_CHARACTER_DESIGN"


_SCOPE_PREFIX = "design_first_deliverable:"
_REQUIRED_SECTIONS = ("核心玩法", "被动", "普攻", "E", "Q", "Support", "联动与操作")
_GROWTH_SECTIONS = ("命座", "突破成长", "数值设计")
_CONSTELLATIONS = tuple(f"C{index}" for index in range(1, 7))
_SKILL_SECTION_BY_SLOT = {
    "passive": "被动", "basic_attack": "普攻", "e": "E", "q": "Q", "support": "Support", "r": "R",
}
SUPPORT_EXECUTION_RULE = (
    "Support 仅在支援条已就绪、且玩家显式请求并合法执行支援切换时触发。"
    "技能归属者和实际执行者均为被切入战场的目标角色（incoming actor）。"
    "当前前台角色切出、普通换人、队友后续命中或仅支援条就绪都不会触发 Support。"
)
_DIRECTION_COMPARISON = "方向比较"
_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$")
_HEADING_EMPHASIS = re.compile(r"^\*\*([^*]+)\*\*(?=$|[\s:|(])")
_MARKDOWN_DIVIDER = re.compile(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*")
_SECTION_NUMBER = re.compile(r"^(?:[一二三四五六七八九十]+[、.]|\d+[、.)])\s*")
_SECTION_ALIASES = {
    "普通攻击": "普攻", "普攻技能": "普攻", "被动技能": "被动",
    "e": "E", "e技能": "E", "q": "Q", "q技能": "Q", "r": "R", "r技能": "R",
    "support": "Support",
}
_CONSTELLATION_HEADING = re.compile(r"^(C[1-6])(?:$|[ \t：:｜|.、])", re.IGNORECASE)
_CONSTELLATION_LABEL = re.compile(
    r"(?<![a-z0-9])C[1-6](?![a-z0-9])|[一二三四五六1-6]命(?=\s|[:：、.｜|*]|$)",
    re.IGNORECASE,
)
_NUMERIC_GROWTH = re.compile(r"数值成长|成长表|等级.{0,4}(?:倍率|成长)|(?:Lv\.?|等级\s*)\d+\s*[|：:]", re.IGNORECASE)
_BREAKTHROUGH = re.compile(r"突破(?:成长|阶段|等级|属性|奖励|效果|后)|突破\s*[：:]")
_OTHER_GROWTH = re.compile(r"成长设计|升星|养成系统|角色培养|进阶成长|突破材料")
_GROWTH_EXCLUSION = re.compile(
    r"(?:"
    r"(?:不含|不包含|不包括|不交付|不生成|不设计|不依赖|不绑定|不靠|不涉及|不讨论|不展开|不混写|无需依赖|无需|无须|无)\s*"
    r"(?:(?:任何|额外|最终)\s*)?"
    r"(?:命座(?:效果|解锁|支撑|支持|机制|倍率)?|突破成长|数值成长表|数值成长|等级成长表)"
    r"(?:\s*[、和及与]\s*(?:命座(?:效果|解锁|支撑|支持|机制|倍率)?|突破成长|数值成长表|数值成长|等级成长表))*"
    r"(?=\s*(?:$|[，,。；;！!？?）)》」”]|即可|也能|便能|就能|仍可|独立|完成|运转|循环|触发|生效|作为|的))"
    r"|"
    r"(?:命座|突破成长|数值设计)(?:效果|内容)?(?:详见|见|移至|留在|位于|在)(?:下方|下文|后文|对应|独立)(?:章节|部分)?"
    r")"
)
_NEGATIVE = r"不(?:要|用|必|再|需要|要求|含|包含|包括|生成|设计|输出|交付|得)|(?:严)?禁(?:止)?|切勿|勿|无需"
_SCOPE_WORDS = r"命座|C[1-6]|突破|数值成长|成长表|数值设计|数值参考"
_NUMERIC_SCOPE_WORDS = {"数值成长", "成长表", "数值设计", "数值参考"}
# A new instruction after a comma ends the previous negation. A comma
# separating items in one excluded list must keep the same polarity.
_BRIEF_CLAUSES = re.compile(
    r"[。!?;\n]|,(?=\s*(?:请|同时|并|另外|完整|重新|全新)*(?:设计|生成|输出|交付|提供|包含|包括|加入|仅限))"
)
_GROWTH_SECTION_ALIASES = {
    "命座": "命座",
    "六命座": "命座",
    "命座设计": "命座",
    "突破成长": "突破成长",
    "数值设计": "数值设计",
    "数值参考": "数值设计",
}
_INLINE_CONSTELLATION_DEF = re.compile(
    r"(?:^\s*(?:[-*]\s*)?(?:C[1-6]|[一二三四五六1-6]命)\s*[:：]|(?<![a-z0-9])C[1-6]\s*[:：])",
    re.IGNORECASE,
)
_NUMERIC_LEVEL_CAP_ANNOTATION = re.compile(
    # Consume any other parenthesis as a whole and put it back unchanged.
    # This keeps the bare "+3" form from masking an unrelated inline effect.
    r"(?:\(\s*(?:含\s*)?(?:C3|三命)(?:\s*\+\s*3(?:\s*级)?|\s*有效上限|\s*等级上限)?\s*\)"
    r"|(?:Lv\.?\s*15|12\s*[→\-–—至到]\s*15)\s*\(\s*命座(?:等级)?上限\s*\)"
    r"|(?P<other_note>\([^()]*\))"
    r"|(?:C3|三命)\s*\+\s*3(?:\s*级)?(?=\s*(?:$|[，,。；;！!？?)])))",
    re.IGNORECASE,
)
_CONSTELLATION_NUMERIC_TABLE = re.compile(r"数值成长|成长表|(?:Lv\.?|等级\s*)\d+\s*[|：:]", re.IGNORECASE)
_EXTENSION_SECONDS = re.compile(r"延长\s*(\d+(?:\.\d+)?)\s*秒")
_FIXED_CONSTELLATION_REFERENCE = re.compile(
    r"(?<=[、,])\s*(C[12456])\s*延长\s*(\d+(?:\.\d+)?)\s*秒"
    r"(?=\s*(?:等)?(?:均)?为\s*(?:FIXED|固定)\s*参数)",
    re.IGNORECASE,
)


def resolve_deliverable_scope(brief: str, explicit: Any) -> DeliverableScope:
    """Default to skills; infer only directly requested deliverables from prose."""
    clauses = _BRIEF_CLAUSES.split(unicodedata.normalize("NFKC", brief))
    exclusions: set[str] = set()
    included: set[str] = set()
    skills_only = False
    for normalized in clauses:
        # A base rotation can be independent of upgrades at any delivery scope.
        normalized = re.sub(r"(?:不依赖|无需依赖|不绑定|不靠)\s*(?:任何)?命座", "", normalized)
        if re.search(
            r"(?:只|仅限?)(?:需|要)?(?:生成|输出|设计|交付|写)?(?:完整|整套)?(?:战斗)?技能(?:设计|组)?"
            r"\s*(?:$|[,、](?!\s*(?:六?命座|C[1-6]|突破|数值)))", normalized, re.IGNORECASE,
        ):
            skills_only = True
        excluded = re.search(rf"(?:{_NEGATIVE})\s*(?:(?:生成|设计|输出|交付|含|写)(?:任何)?\s*)?(.{{0,36}})", normalized)
        if excluded:
            exclusions.update(re.findall(_SCOPE_WORDS, excluded[1], re.IGNORECASE))
            normalized = normalized[:excluded.start()]
        if re.search(
            r"(?:生成|设计|输出|交付|提供|包含|包括|加上|加入|以及|仅限|完整交付范围|完整角色设计|[和及与+])",
            normalized,
            re.IGNORECASE,
        ):
            found = re.findall(_SCOPE_WORDS, normalized, re.IGNORECASE)
            if found:
                included.update(found)
    excludes_constellations = skills_only or any(word.upper().startswith("C") or word == "命座" for word in exclusions)
    excludes_growth = skills_only or "突破" in exclusions or bool(exclusions & _NUMERIC_SCOPE_WORDS)
    if explicit is not None:
        try:
            scope = DeliverableScope(explicit)
        except (TypeError, ValueError):
            raise ValueError("deliverable_scope 必须为 SKILLS_ONLY、SKILLS_AND_CONSTELLATIONS 或 FULL_CHARACTER_DESIGN。") from None
        if (excludes_constellations and scope is not DeliverableScope.SKILLS_ONLY) or (
            excludes_growth and scope is DeliverableScope.FULL_CHARACTER_DESIGN
        ):
            raise ValueError("交付范围与 Brief 明确排除的内容冲突，请调整后再提交。")
        return scope
    if excludes_constellations or not any(word.upper().startswith("C") or word == "命座" for word in included):
        return DeliverableScope.SKILLS_ONLY
    if not excludes_growth and "突破" in included and included & _NUMERIC_SCOPE_WORDS:
        return DeliverableScope.FULL_CHARACTER_DESIGN
    return DeliverableScope.SKILLS_AND_CONSTELLATIONS


def scope_marker(scope: DeliverableScope) -> str:
    return _SCOPE_PREFIX + scope.value


def saved_deliverable_scope(scope: Sequence[str]) -> DeliverableScope | None:
    return next(
        (value for value in DeliverableScope if scope_marker(value) in scope),
        None,
    )


def _growth_sections(scope: DeliverableScope) -> tuple[str, ...]:
    if scope is DeliverableScope.SKILLS_ONLY:
        return ()
    if scope is DeliverableScope.SKILLS_AND_CONSTELLATIONS:
        return _GROWTH_SECTIONS[:1]
    return _GROWTH_SECTIONS


def deliverable_contract(scope: DeliverableScope) -> dict[str, Any]:
    growth_sections = _growth_sections(scope)
    contract = {
        "scope": scope.value,
        "required_level_2_headings": [*_REQUIRED_SECTIONS, *growth_sections],
        "optional_level_2_headings": ["R"],
        "direction_comparison": {"parent_level_2_heading": "核心玩法", "level_3_heading": _DIRECTION_COMPARISON},
        "excluded_growth_sections": [section for section in _GROWTH_SECTIONS if section not in growth_sections],
        "required_constellation_headings": list(_CONSTELLATIONS) if growth_sections else [],
    }
    if growth_sections:
        contract["c3_fixed_effect"] = {
            "without_r": CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
            "with_r": CONSTELLATION_3_FIXED_EFFECT_WITH_R,
        }
    return contract


def _section_key(title: str) -> str:
    title = _HEADING_EMPHASIS.sub(r"\1", _SECTION_NUMBER.sub("", title))
    # Strip an annotation only after a recognized skill slot or single unmixed growth section.
    annotated = re.match(r"^([^()]+?)\s*\(([^()]*)\)(?=\s*(?:[:|]|$))", title)
    if annotated:
        slot = annotated[1].strip()
        note = annotated[2]
        compact = re.sub(r"\s+", "", slot).casefold()
        key = _SECTION_ALIASES.get(compact, slot)
        if key in _SKILL_SECTION_BY_SLOT.values():
            return key
        growth_key = _GROWTH_SECTION_ALIASES.get(compact)
        if growth_key is not None:
            other_forbidden = {
                "命座": ("突破", "数值"),
                "突破成长": ("命座", "数值"),
                "数值设计": ("命座", "突破"),
            }[growth_key]
            if not any(word in note for word in other_forbidden):
                return growth_key
    label, *suffix = re.split(r"[:|]", title, maxsplit=1)
    label = label.strip()
    compact_label = re.sub(r"\s+", "", label).casefold()
    growth_alias = _GROWTH_SECTION_ALIASES.get(compact_label)
    if suffix and (label in _GROWTH_SECTIONS or growth_alias is not None):
        return title
    if growth_alias is not None:
        return growth_alias
    return _SECTION_ALIASES.get(compact_label, label)


def design_first_skill_slots(markdown: str) -> tuple[str, ...]:
    """Return the source's declared skill slots, including R only if present."""
    sections = {
        _section_key(heading[2])
        for line in markdown.splitlines()
        if (heading := _HEADING.fullmatch(unicodedata.normalize("NFKC", line))) and heading[1] == "##"
    }
    return tuple(slot for slot, section in _SKILL_SECTION_BY_SLOT.items() if section in sections)


def _contains_growth_design(line: str) -> bool:
    # Remove only the explicit exclusion phrase and examine the rest of the line.
    # A disclaimer cannot hide a C1 entry or a growth table on the same line.
    body = _GROWTH_EXCLUSION.sub("", line.replace("**", "").replace("`", ""))
    return bool(
        "命座" in body or _CONSTELLATION_LABEL.search(body) or _BREAKTHROUGH.search(body)
        or _NUMERIC_GROWTH.search(body) or _OTHER_GROWTH.search(body)
    )


def _normalize_c3_effect(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).strip()
    text = re.sub(r"^[-*]\s+", "", text)
    text = re.sub(r"^(?:\*\*效果\*\*\s*:|\*\*效果:\*\*|效果:)\s*", "", text)
    if text.startswith("**") and text.endswith("**"):
        text = text[2:-2]
    return re.sub(r"\s+", "", text)


def validate_deliverable(
    markdown: str, scope: DeliverableScope, *, diagnostics: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Check scope and optionally collect bounded, content-safe locations."""
    issue_messages = {
        "unexpected_section": "章节不在本次交付范围内，请移动或删除额外章节。",
        "growth_outside_scope": "此处出现交付范围外的成长内容，请删除或移入允许的成长章节。",
        "unscoped_content": "内容没有归入合法章节，请移入对应二级标题。",
        "mixed_constellation_growth": "命座、突破成长和数值设计混写，请分到对应章节。",
        "mixed_breakthrough_and_numeric": "数值设计中出现突破内容，请移入突破成长。",
        "unexpected_heading": "命座子标题须使用 C1 至 C6。",
        "fixed_effect": "C3 必须使用当前 R 槽状态对应的固定等级提升效果。",
    }
    sections: Counter[str] = Counter()
    constellation_ids: Counter[str] = Counter()
    growth_sections = _growth_sections(scope)
    allowed = {*_REQUIRED_SECTIONS, "R", *growth_sections}
    section = ""
    current_constellation = ""
    has_content: set[str] = set()
    issues: set[str] = set()
    c3_body: list[str] = []
    constellation_extensions: dict[str, list[Decimal]] = {}
    fixed_references: list[tuple[int, str, str, Decimal]] = []
    seen_title = False
    preamble_lines = 0
    preamble_chars = 0
    line_number: int | None = None
    line = ""
    def report(path: str, *, location: int | None = None, heading_key: str = "") -> None:
        issues.add(path)
        if diagnostics is None or len(diagnostics) >= 24:
            return
        key = path.rsplit(".", 1)[-1]
        safe_section = heading_key or (section if section in allowed else "未识别章节")
        if safe_section not in {*allowed, *_GROWTH_SECTIONS, *_CONSTELLATIONS, "标题", "未识别章节"}:
            safe_section = "未识别章节"
        # Only controlled labels are returned, never provider-authored text.
        labels = [label for label in ("命座", "突破", "成长表", "数值成长", *_CONSTELLATIONS) if label in line]
        diagnostics.append({
            "field_path": path,
            "message": issue_messages.get(key, "必要章节或命座缺失、重复或没有正文，请补齐。"),
            "line_number": location,
            "section": safe_section,
            "preview": " / ".join(labels) if location is not None else "",
        })

    for line_number, raw_line in enumerate(markdown.splitlines(), 1):
        line = unicodedata.normalize("NFKC", raw_line).rstrip()
        heading = _HEADING.fullmatch(line)
        if heading:
            level, title = heading.groups()
            if len(level) == 1:
                if section or seen_title:
                    report("response.markdown.unexpected_section", location=line_number)
                seen_title = True
                title_outside_scope = title
                for authorized_section in growth_sections:
                    title_outside_scope = title_outside_scope.replace(authorized_section, "")
                if _contains_growth_design(title_outside_scope):
                    report("response.markdown.growth_outside_scope", location=line_number)
                continue
            if len(level) == 2:
                section = _section_key(title)
                current_constellation = ""
                sections[section] += 1
                if section not in allowed:
                    report("response.markdown.unexpected_section", location=line_number)
                if section not in _GROWTH_SECTIONS and _contains_growth_design(title):
                    report("response.markdown.growth_outside_scope", location=line_number)
                continue
            if _section_key(title) == _DIRECTION_COMPARISON and (len(level) != 3 or section != "核心玩法"):
                report("response.markdown.unexpected_section", location=line_number)
            if len(level) == 3 and section == "命座":
                match = _CONSTELLATION_HEADING.match(_HEADING_EMPHASIS.sub(r"\1", title))
                if match is None:
                    report("response.markdown.constellations.unexpected_heading", location=line_number)
                    current_constellation = ""
                else:
                    current_constellation = match[1].upper()
                    constellation_ids[current_constellation] += 1
                continue
        if not line.strip() or _MARKDOWN_DIVIDER.fullmatch(line):
            continue
        if not section:
            preamble_lines += 1
            preamble_chars += len(line.strip())
            if not seen_title or heading or preamble_lines > 8 or preamble_chars > 600:
                report("response.markdown.unscoped_content", location=line_number)
            if _contains_growth_design(line):
                report("response.markdown.growth_outside_scope", location=line_number)
            continue
        if not heading:
            has_content.add(section)
            if current_constellation:
                has_content.add(current_constellation)
        if current_constellation == "C3":
            c3_body.append(line.strip())
        elif current_constellation:
            constellation_extensions.setdefault(current_constellation, []).extend(
                Decimal(value) for value in _EXTENSION_SECONDS.findall(line)
            )
        if section not in _GROWTH_SECTIONS:
            plain_line = line.replace("**", "").replace("`", "")
            if scope is DeliverableScope.SKILLS_ONLY:
                if _contains_growth_design(line):
                    report("response.markdown.growth_outside_scope", location=line_number)
            elif scope is DeliverableScope.SKILLS_AND_CONSTELLATIONS:
                body = _GROWTH_EXCLUSION.sub("", plain_line)
                if (
                    _INLINE_CONSTELLATION_DEF.search(body)
                    or _BREAKTHROUGH.search(body)
                    or _NUMERIC_GROWTH.search(body)
                    or _OTHER_GROWTH.search(body)
                ):
                    report("response.markdown.growth_outside_scope", location=line_number)
            else:
                # FULL_CHARACTER_DESIGN authorizes all growth sections; only block
                # misplaced inline constellation definitions or growth tables outside their sections.
                body = _GROWTH_EXCLUSION.sub("", plain_line)
                if _INLINE_CONSTELLATION_DEF.search(body) or _CONSTELLATION_NUMERIC_TABLE.search(body):
                    report("response.markdown.growth_outside_scope", location=line_number)
        if section == "命座" and (_BREAKTHROUGH.search(line) or _CONSTELLATION_NUMERIC_TABLE.search(line)):
            report("response.markdown.mixed_constellation_growth", location=line_number)
        if section in {"突破成长", "数值设计"}:
            clean_growth_line = _GROWTH_EXCLUSION.sub("", line.replace("**", "").replace("`", ""))
            if section == "数值设计":
                clean_growth_line = _NUMERIC_LEVEL_CAP_ANNOTATION.sub(r"\g<other_note>", clean_growth_line)
                reference = _FIXED_CONSTELLATION_REFERENCE.search(clean_growth_line)
                if reference is not None and scope is DeliverableScope.FULL_CHARACTER_DESIGN:
                    fixed_references.append((line_number, line, reference[1].upper(), Decimal(reference[2])))
                    clean_growth_line = clean_growth_line[:reference.start()] + clean_growth_line[reference.end():]
            if _CONSTELLATION_LABEL.search(clean_growth_line) or "命座" in clean_growth_line:
                report("response.markdown.mixed_constellation_growth", location=line_number)
        if section == "数值设计" and _BREAKTHROUGH.search(line):
            report("response.markdown.mixed_breakthrough_and_numeric", location=line_number)
    # An inline FIXED annotation may echo one unambiguous duration already
    # defined in its own constellation. The annotation cannot define that value.
    for location, line, constellation_id, seconds in fixed_references:
        if constellation_ids[constellation_id] != 1 or constellation_extensions.get(constellation_id) != [seconds]:
            report("response.markdown.mixed_constellation_growth", location=location, heading_key="数值设计")
    for required in (*_REQUIRED_SECTIONS, *growth_sections):
        if sections[required] != 1 or required not in has_content:
            report(f"response.markdown.sections.{required}", heading_key=required)
    if sections["R"] > 1 or (sections["R"] and "R" not in has_content):
        report("response.markdown.sections.R", heading_key="R")
    if "命座" in allowed:
        for constellation_id in _CONSTELLATIONS:
            if constellation_ids[constellation_id] != 1 or constellation_id not in has_content:
                report(f"response.markdown.constellations.{constellation_id}", heading_key=constellation_id)
        fixed_c3 = (
            CONSTELLATION_3_FIXED_EFFECT_WITH_R if sections["R"]
            else CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
        )
        if _normalize_c3_effect("\n".join(c3_body)) != _normalize_c3_effect(fixed_c3):
            report("response.markdown.constellations.C3.fixed_effect", heading_key="C3")
    return sorted(issues)


def combat_rule_context(data_dir: Path | None = None) -> dict[str, Any]:
    """Project catalog authority without sharing experimental rules as requirements."""
    context: dict[str, Any] = {
        "skill_slots": {
            "status": "CONFIRMED_DESIGN",
            "required": list(REQUIRED_SKILL_SLOTS),
            "optional": [slot for slot in ALL_SKILL_SLOTS if slot not in REQUIRED_SKILL_SLOTS],
            "support": SUPPORT_EXECUTION_RULE,
            "r": "R 为可选槽；未设计时可省略，不能以闪避、反击或支援触发冒充 R。",
        },
    }
    try:
        catalog = load_combat_design_catalog(data_dir) if data_dir is not None else load_combat_design_catalog()
    except CombatDesignCatalogError:
        return {**context, "catalog_status": "UNAVAILABLE", "reactions": {"status": "UNAVAILABLE", "confirmed_rules": []}}

    def taxonomy(category: str) -> list[dict[str, Any]]:
        return [
            {
                "id": record["id"],
                "name": record["name"],
                "status": record.get("design_status", "UNKNOWN"),
                "confirmed_scope": record.get("confirmed_scope"),
                "mechanic_status": record.get("mechanic_status", "UNKNOWN"),
            }
            for record in catalog.all_records(category=category)
        ]

    confirmed_reactions = [
        {key: value for key, value in record.items() if key != "source_refs"}
        for record in catalog.all_records(category="reaction")
        if record.get("design_status") == "CONFIRMED_DESIGN"
        and catalog.source_kind != "SYNTHETIC_PUBLIC"
    ]
    return {
        **context,
        "catalog_status": catalog.source_kind,
        "attributes": taxonomy("attribute"),
        "professions": taxonomy("archetype"),
        "reactions": {
            "status": "CONFIRMED_DESIGN" if confirmed_reactions else "UNKNOWN",
            "confirmed_rules": confirmed_reactions,
            "experimental_fixture_count": len(catalog.all_records(category="reaction_experiment")),
        },
        "nonbinding_statuses": ["PROPOSED_DESIGN", "EXPERIMENTAL_FIXTURE", "UNKNOWN", "UNAVAILABLE"],
    }
