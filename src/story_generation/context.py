"""Read-only Canon context assembler for Story Generation V1.

Projects authoritative data from ``world_bible.md``, ``characters.yaml``,
``player_protagonist.yaml``, ``factions.yaml``, ``cities.yaml``, and
``story_canon.yaml`` without duplicating canonical rules in prompt prose.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from character_intelligence.world_ability_canon import project_world_ability_canon
from knowledge.loader import (
    Resource,
    default_data_dir,
    index_by_id,
    join_resource,
    load_canon,
    load_yaml,
    normalize_resource,
)
from story.loader import load_story_repository

from .contracts import StoryBriefContract, StoryGenerationError

_RULE_PATTERN = re.compile(r"- \*\*(RULE-\d+)：\*\*\s*(.+)")
_DISTRICT_LINE_PATTERN = re.compile(r"- \*\*(.+?)\*\*：\s*(.+)")

# Core anomaly ecology rules needed to make an anomaly load-bearing without
# turning prompts into an encyclopedia.
_ANOMALY_RULE_IDS: tuple[str, ...] = (
    "RULE-025",
    "RULE-026",
    "RULE-027",
    "RULE-031",
    "RULE-032",
    "RULE-036",
    "RULE-038",
    "RULE-039",
    "RULE-040",
    "RULE-041",
    "RULE-045",
)
_ABILITY_RULE_IDS: tuple[str, ...] = (
    "RULE-003",
    "RULE-004",
    "RULE-005",
    "RULE-036",
)


def _extract_section(text: str, heading: str) -> str:
    start = text.find(heading)
    if start < 0:
        return ""
    body_start = text.find("\n", start)
    if body_start < 0:
        return ""
    prefix = "## " if heading.startswith("## ") else "### "
    next_heading = text.find(f"\n{prefix}", body_start)
    if prefix == "### ":
        next_h2 = text.find("\n## ", body_start)
        if next_h2 >= 0 and (next_heading < 0 or next_h2 < next_heading):
            next_heading = next_h2
    return text[body_start : next_heading if next_heading >= 0 else len(text)].strip()


def _extract_rules(text: str) -> dict[str, str]:
    return {
        match.group(1): match.group(2).strip()
        for match in _RULE_PATTERN.finditer(text)
    }


def _extract_districts(text: str) -> dict[str, str]:
    section = _extract_section(text, "## 3. 故事发生城市")
    return {
        match.group(1).strip(): match.group(2).strip()
        for match in _DISTRICT_LINE_PATTERN.finditer(section)
    }


def _compact_paragraphs(text: str, *, max_paragraphs: int = 2) -> str:
    paragraphs = [
        " ".join(line.strip() for line in chunk.splitlines() if line.strip())
        for chunk in re.split(r"\n\s*\n", text.strip())
        if chunk.strip()
    ]
    return "\n".join(paragraphs[:max_paragraphs])


def _project_ability_rules(world_bible_text: str, *, use_default_projection: bool) -> list[str]:
    if use_default_projection:
        return list(project_world_ability_canon())
    rules = _extract_rules(world_bible_text)
    section = _extract_section(world_bible_text, "## 4. 异能力到底是什么")
    definition, _, _ = section.partition("例如：")
    compact = " ".join(line.strip() for line in definition.splitlines() if line.strip())
    result: list[str] = []
    if compact:
        result.append(f"[HARD_CANON world_bible.md#4] {compact}")
    for rule_id in _ABILITY_RULE_IDS:
        if rule_id in rules:
            result.append(f"[HARD_CANON {rule_id}] {rules[rule_id]}")
    return result


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _project_character(record: Mapping[str, Any], *, role_in_brief: str) -> dict[str, Any]:
    name_block = _as_mapping(record.get("name"))
    basic = _as_mapping(record.get("basic_profile"))
    identity = _as_mapping(record.get("identity"))
    phenotype = _as_mapping(record.get("phenotype"))
    hook = _as_mapping(record.get("character_hook"))
    personality = _as_mapping(record.get("personality"))
    ability = _as_mapping(record.get("ability"))
    raw_weapon = record.get("weapon_design")
    weapon: Mapping[str, Any] | None = raw_weapon if isinstance(raw_weapon, Mapping) else None
    address = _as_mapping(record.get("address_rules"))
    life = _as_mapping(record.get("life"))

    visible_traits = phenotype.get("visible_traits")
    phenotype_summary = str(phenotype.get("category") or "baseline_humanoid")
    if isinstance(visible_traits, Sequence) and not isinstance(visible_traits, str) and visible_traits:
        phenotype_summary += f" ({'、'.join(str(item) for item in visible_traits[:4])})"

    social_notes: list[str] = []
    raw_connections = life.get("social_connections")
    if isinstance(raw_connections, Sequence) and not isinstance(raw_connections, str):
        for conn in raw_connections[:5]:
            if isinstance(conn, Mapping):
                desc = str(conn.get("description") or "").strip()
                target_id = conn.get("target_character_id")
                if desc:
                    social_notes.append(f"{target_id}: {desc}" if target_id else desc)

    projected: dict[str, Any] = {
        "id": record["id"],
        "display_name": str(name_block.get("display_name") or record["id"]),
        "role_in_brief": role_in_brief,
        "address_rules": {
            key: str(val)
            for key, val in address.items()
            if isinstance(val, str) and val.strip()
        },
        "legal_age_status": str(basic.get("legal_age_status") or "unknown"),
        "gender": basic.get("gender"),
        "occupation": str(basic.get("occupation") or ""),
        "workplace": str(basic.get("workplace_or_school") or ""),
        "faction_id": identity.get("faction_id"),
        "phenotype": phenotype_summary,
        "hook": {
            "first_impression": str(hook.get("first_impression") or ""),
            "motif": str(hook.get("visual_or_behavioral_motif") or ""),
            "contrast": str(hook.get("memorable_contrast") or ""),
        },
        "personality": {
            "surface_traits": list(personality.get("surface_traits") or [])[:5],
            "contradictions": list(personality.get("contradictions") or [])[:3],
            "dislikes": list(personality.get("dislikes") or [])[:4],
            "habits": list(personality.get("habits") or [])[:4],
        },
        "ability": {
            "status": str(ability.get("status") or ""),
            "rule": str(ability.get("rule") or ""),
            "trigger": str(ability.get("trigger") or ""),
            "limitation": str(ability.get("limitation") or ""),
            "risks": list(ability.get("risks") or [])[:3],
        },
    }
    if weapon:
        projected["weapon_design"] = {
            "name": str(weapon.get("name") or ""),
            "form": str(weapon.get("form") or ""),
            "operation": str(weapon.get("operation") or ""),
            "limitations": str(weapon.get("limitations") or ""),
        }
    if social_notes:
        projected["social_connections"] = social_notes
    return projected


def _project_protagonist(record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(record, Mapping):
        return None
    status = _as_mapping(record.get("current_status"))
    weapon = _as_mapping(record.get("weapon_design"))
    ability = _as_mapping(record.get("ability"))
    official = _as_mapping(record.get("official_contact"))
    return {
        "id": str(record.get("id") or "player_defined_protagonist"),
        "title": str(status.get("title") or "新任正式协理人"),
        "faction_id": status.get("faction_id"),
        "gender_rule": "玩家可选性别；台词与描写不写死性别或固定姓名。",
        "ability_rule": (
            f"{ability.get('canonical_name', '定式')}：主角没有可直接释放的具名超自然招式，"
            "不能复制他人偏置；在现场靠观察、判断、截击、协作与「无名之鞘」快刀切入破局。"
        ),
        "weapon": {
            "name": str(weapon.get("name") or "无名之鞘"),
            "form": str(weapon.get("form") or ""),
            "operation": str(weapon.get("operation") or ""),
        },
        "authority_boundaries": list(official.get("access_not_granted") or [])[:6],
    }


def _project_faction(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "name": str(record.get("name") or record["id"]),
        "public_identity": str(record.get("public_identity") or ""),
        "core_function": str(record.get("core_function") or ""),
        "stance_on_main_conflict": str(record.get("stance_on_main_conflict") or ""),
        "canon_constraints": list(record.get("canon_constraints") or [])[:4],
    }


def _project_prior_stories(
    story_canon: Mapping[str, Mapping[str, Any]],
    active_character_ids: set[str],
) -> list[dict[str, Any]]:
    anchors: list[dict[str, Any]] = []
    for story_id, story in sorted(story_canon.items()):
        featured = set(story.get("featured_character_ids") or ())
        if not (featured & active_character_ids):
            continue
        facts = list(story.get("objective_facts") or [])
        anchors.append(
            {
                "story_id": story_id,
                "title": str(story.get("title") or story_id),
                "premise": str(story.get("premise") or ""),
                "featured_character_ids": list(story.get("featured_character_ids") or []),
                "relationship_or_outcome_anchor": facts[-1] if facts else "",
            }
        )
    return anchors


@dataclass(frozen=True)
class StoryPlanningContext:
    """Immutable, read-only Canon context passed into all 3 Story Generation stages."""

    city_and_district: Mapping[str, Any]
    ability_rules: tuple[str, ...]
    anomaly_rules: tuple[str, ...]
    authoring_freedom: tuple[str, ...]
    player_protagonist: Mapping[str, Any] | None
    cast_profiles: tuple[Mapping[str, Any], ...]
    forbidden_characters: tuple[Mapping[str, str], ...]
    factions: tuple[Mapping[str, Any], ...]
    prior_story_anchors: tuple[Mapping[str, Any], ...]
    reference_ids: tuple[str, ...]
    context_fingerprint: str

    def to_prompt_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "city_and_district": dict(self.city_and_district),
            "hard_canon_ability_rules": list(self.ability_rules),
            "hard_canon_anomaly_rules": list(self.anomaly_rules),
            "authoring_freedom_guideline": list(self.authoring_freedom),
            "cast_profiles": [dict(item) for item in self.cast_profiles],
            "factions": [dict(item) for item in self.factions],
        }
        if self.player_protagonist is not None:
            payload["player_protagonist"] = dict(self.player_protagonist)
        if self.forbidden_characters:
            payload["forbidden_characters"] = [dict(item) for item in self.forbidden_characters]
        if self.prior_story_anchors:
            payload["prior_story_anchors"] = [dict(item) for item in self.prior_story_anchors]
        return payload


class StoryPlanningContextAssembler:
    """Assemble compact, validated Canon context for one ``StoryBriefContract``."""

    def __init__(self, data_dir: Resource | str | None = None) -> None:
        self._data_dir = None if data_dir is None else normalize_resource(data_dir)

    def assemble(self, brief: StoryBriefContract) -> StoryPlanningContext:
        root = default_data_dir() if self._data_dir is None else self._data_dir
        raw = load_canon(root)
        story_repo = load_story_repository(root)

        characters_by_id = index_by_id(raw["characters"], "character")
        factions_by_id = index_by_id(raw["factions"], "faction")

        missing_characters = [
            char_id
            for char_id in (
                *brief.featured_character_ids,
                *brief.support_character_ids,
                *brief.forbidden_character_ids,
            )
            if char_id not in characters_by_id
        ]
        if missing_characters:
            raise StoryGenerationError(
                "UNKNOWN_CANON_CHARACTER",
                f"Brief references unknown Canon character ID(s): {sorted(set(missing_characters))}",
                details={"missing_character_ids": sorted(set(missing_characters))},
            )

        missing_factions = [
            faction_id
            for faction_id in brief.faction_ids
            if faction_id not in factions_by_id
        ]
        if missing_factions:
            raise StoryGenerationError(
                "UNKNOWN_CANON_FACTION",
                f"Brief references unknown Canon faction ID(s): {sorted(set(missing_factions))}",
                details={"missing_faction_ids": sorted(set(missing_factions))},
            )

        world_bible_path = join_resource(root, "canon", "world_bible.md")
        world_bible_text = world_bible_path.read_text(encoding="utf-8")

        cities_doc = load_yaml(join_resource(root, "locations", "cities.yaml"))
        cities = cities_doc.get("cities", []) if isinstance(cities_doc, Mapping) else []
        primary_city = cities[0] if cities else {"id": "city_linzhou", "name": "临洲市"}

        districts = _extract_districts(world_bible_text)
        matched_district_note = ""
        for district_name, desc in districts.items():
            if district_name in brief.district_or_setting or brief.district_or_setting in district_name:
                matched_district_note = f"{district_name}：{desc}"
                break

        ability_rules = _project_ability_rules(
            world_bible_text,
            use_default_projection=self._data_dir is None,
        )
        rules_map = _extract_rules(world_bible_text)
        anomaly_rules = (
            [
                f"[HARD_CANON {rule_id}] {rules_map[rule_id]}"
                for rule_id in _ANOMALY_RULE_IDS
                if rule_id in rules_map
            ]
            if brief.require_anomaly
            else []
        )

        freedom_clauses: list[str] = []
        s15_1 = _compact_paragraphs(_extract_section(world_bible_text, "### 15.1 核心原则"))
        s15_6 = _compact_paragraphs(_extract_section(world_bible_text, "### 15.6 独特性、玩法与主题"))
        if s15_1:
            freedom_clauses.append(f"[AUTHORING-GUIDELINE-001 §15.1] {s15_1}")
        if s15_6:
            freedom_clauses.append(f"[AUTHORING-GUIDELINE-001 §15.6] {s15_6}")

        cast_profiles: list[dict[str, Any]] = []
        involved_faction_ids: list[str] = list(brief.faction_ids)
        for char_id in brief.featured_character_ids:
            record = characters_by_id[char_id]
            cast_profiles.append(_project_character(record, role_in_brief="featured"))
            fac = record.get("identity", {}).get("faction_id")
            if isinstance(fac, str) and fac in factions_by_id and fac not in involved_faction_ids:
                involved_faction_ids.append(fac)
        for char_id in brief.support_character_ids:
            record = characters_by_id[char_id]
            cast_profiles.append(_project_character(record, role_in_brief="support"))
            fac = record.get("identity", {}).get("faction_id")
            if isinstance(fac, str) and fac in factions_by_id and fac not in involved_faction_ids:
                involved_faction_ids.append(fac)

        protagonist = (
            _project_protagonist(raw.get("player_protagonist"))
            if brief.include_player_protagonist
            else None
        )
        if protagonist and isinstance(protagonist.get("faction_id"), str):
            protag_fac = protagonist["faction_id"]
            if protag_fac in factions_by_id and protag_fac not in involved_faction_ids:
                involved_faction_ids.append(protag_fac)

        forbidden_characters = [
            {
                "id": char_id,
                "display_name": str(
                    characters_by_id[char_id].get("name", {}).get("display_name") or char_id
                ),
            }
            for char_id in brief.forbidden_character_ids
        ]
        factions = [_project_faction(factions_by_id[fac_id]) for fac_id in involved_faction_ids]
        active_char_ids = set(brief.featured_character_ids) | set(brief.support_character_ids)
        prior_stories = _project_prior_stories(story_repo.canon, active_char_ids)

        reference_ids: list[str] = []
        for item_id in (
            *brief.featured_character_ids,
            *brief.support_character_ids,
            *involved_faction_ids,
            *(anchor["story_id"] for anchor in prior_stories),
        ):
            if item_id not in reference_ids:
                reference_ids.append(item_id)

        city_and_district = {
            "city_id": str(primary_city.get("id") or "city_linzhou"),
            "city_name": str(primary_city.get("name") or "临洲市"),
            "requested_setting": brief.district_or_setting,
            "district_canon": matched_district_note or "临洲市内现代都市生活空间。",
            "available_districts": list(districts.keys()),
        }

        fingerprint_source = {
            "brief": brief.model_dump(mode="json"),
            "city_and_district": city_and_district,
            "ability_rules": ability_rules,
            "anomaly_rules": anomaly_rules,
            "cast_profiles": cast_profiles,
            "factions": factions,
            "prior_stories": prior_stories,
        }
        digest = hashlib.sha256(
            json.dumps(fingerprint_source, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]

        return StoryPlanningContext(
            city_and_district=city_and_district,
            ability_rules=tuple(ability_rules),
            anomaly_rules=tuple(anomaly_rules),
            authoring_freedom=tuple(freedom_clauses),
            player_protagonist=protagonist,
            cast_profiles=tuple(cast_profiles),
            forbidden_characters=tuple(forbidden_characters),
            factions=tuple(factions),
            prior_story_anchors=tuple(prior_stories),
            reference_ids=tuple(reference_ids),
            context_fingerprint=digest,
        )
