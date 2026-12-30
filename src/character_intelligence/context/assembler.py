"""Deterministic, read-only assembly for the Character Planning Context v2."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from combat_semantics import CANONICAL_COMBAT_ROLES, CombatRoleProfile

from ..planner.character_plan import CharacterDesignPlan
from ..planner.character_plan_v2 import CharacterDesignPlanV2, project_character_plan_v2
from .schema import (
    CHARACTER_PLANNING_CONTEXT_V2_SCHEMA,
    AcceptanceState,
    CanonContextItem,
    CharacterPlanningContextV2,
    CombatPlanningContext,
    ContextAssemblyLimits,
    ContextAuthority,
    ContextGap,
    ContextGapCode,
    ContextSource,
    CoverageLevel,
    DraftContextItem,
    ReferencePrecedentContext,
    RelationshipContextItem,
    RelationshipVocabularyEntry,
    RosterCharacterContext,
    RosterDesignSignatureV2,
    RosterMembershipStatus,
    RosterMetadataCoverage,
    RosterOverlapEvidence,
    RosterSourceClass,
    StoryContextItem,
    WorldCharacterStatus,
)

_PRODUCTION_RELATIONSHIP_VOCABULARY = (
    ("relationship", (("faction", "faction"),)),
    ("related_to", (("lore", "*"), ("case", "incident"), ("case", "project"), ("incident", "case"))),
    ("member_of", (("character", "faction"),)),
    ("owned_by", (("project", "faction"), ("case", "faction"))),
    ("references", (("project", "lore"), ("case", "lore"), ("incident", "lore"))),
    ("featured_in", (("case", "story"), ("incident", "story"))),
    ("involves", (("incident", "faction"), ("story", "faction"))),
    ("features", (("story", "character"),)),
)


def _value(record: object, key: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(key, default)
    return getattr(record, key, default)


def _nested(record: object, *keys: str) -> Any:
    current = record
    for key in keys:
        current = _value(current, key)
        if current is None:
            return None
    return current


def _first_text(*values: object) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _text_list(*values: object) -> tuple[str, ...]:
    result: list[str] = []
    for value in values:
        if isinstance(value, str):
            values_iter = (value,)
        elif isinstance(value, Sequence) and not isinstance(value, (bytes, str)):
            values_iter = value
        else:
            continue
        for item in values_iter:
            if isinstance(item, str) and item.strip() and item.strip() not in result:
                result.append(item.strip())
    return tuple(result)


def _sorted_records(records: Mapping[str, Any] | Sequence[Any]) -> list[tuple[str, Any]]:
    if isinstance(records, Mapping):
        return sorted(((str(key), value) for key, value in records.items()), key=lambda item: item[0])
    result: list[tuple[str, Any]] = []
    for record in records:
        identifier = _first_text(
            _value(record, "id"),
            _value(record, "reference_id"),
            _value(record, "draft_id"),
            _value(record, "source_id"),
            _value(record, "relation_id"),
        )
        if identifier is not None:
            result.append((identifier, record))
    return sorted(result, key=lambda item: item[0])


def _source(source_id: str, source_type: str, authority: ContextAuthority, reason: str) -> ContextSource:
    return ContextSource(source_id, source_type, authority, reason)


def _faction_importance_key(record: Any) -> tuple[int, int]:
    importance = _value(record, "importance")
    tier_map = {"high": 0, "medium": 1, "low": 2}
    tier = (_first_text(_value(importance, "tier")) or "").lower()
    tier_rank = tier_map.get(tier, 3)
    raw_rank = _value(importance, "priority_rank")
    if isinstance(raw_rank, (int, float)) and not isinstance(raw_rank, bool):
        priority_rank = int(raw_rank)
    else:
        priority_rank = 999
    return tier_rank, priority_rank


def _named_unit_labels(items: Any, *, include_teams: bool = False) -> list[str]:
    if isinstance(items, (str, bytes)) or not isinstance(items, Sequence):
        return []
    labels: list[str] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        name = _first_text(_value(item, "name"), _value(item, "organization_id"), _value(item, "id"))
        if name is None:
            continue
        short_name = _first_text(_value(item, "short_name"))
        if short_name and short_name != name:
            name = f"{name}/{short_name}"
        if include_teams:
            team_names: list[str] = []
            for key in ("teams", "mobile_teams", "departments", "support_departments"):
                teams = _value(item, key)
                if isinstance(teams, Sequence) and not isinstance(teams, (str, bytes)):
                    for team in teams:
                        if isinstance(team, Mapping):
                            tname = _first_text(_value(team, "name"))
                            if tname is not None and tname not in team_names:
                                team_names.append(tname)
            if team_names:
                name = f"{name}({'/'.join(team_names[:12])})"
        lore_refs = _text_list(_value(item, "lore_refs"))
        if lore_refs:
            name = f"{name}[lore:{','.join(lore_refs)}]"
        labels.append(name)
    return labels


def _faction_summary(record: Any) -> str | None:
    parts: list[str] = []
    importance = _value(record, "importance")
    if isinstance(importance, Mapping):
        tier = (_first_text(_value(importance, "tier")) or "unset").upper()
        rank = _value(importance, "priority_rank")
        role = _first_text(_value(importance, "roster_role"))
        header = f"重要级:{tier}"
        if isinstance(rank, (int, float)) and not isinstance(rank, bool):
            header = f"{header}(rank={int(rank)})"
        if role:
            header = f"{header}/{role}"
        parts.append(header)
        recommended = _text_list(_value(importance, "recommended_units"))
        if recommended:
            parts.append(f"推荐卖点:{'; '.join(recommended[:4])}")
        note = _first_text(_value(importance, "generation_note"))
        if note:
            parts.append(f"生成原则:{note}")
        avoid = _text_list(_value(importance, "avoid_default_roles"))
        if avoid:
            parts.append(f"避坑:{'; '.join(avoid[:2])}")

    internal = _value(record, "internal_structure")
    unit_parts: list[str] = []
    for label, seq, teams in (
        ("隐蔽体系", _value(internal, "internal_systems") or _value(record, "internal_systems"), False),
        ("直属单位", _value(internal, "direct_units") or _value(record, "direct_units"), True),
        ("业务板块", _value(internal, "business_units") or _value(record, "business_units"), False),
        ("部门", _value(internal, "divisions"), False),
    ):
        names = _named_unit_labels(seq, include_teams=teams)
        if names:
            unit_parts.append(f"{label}:{'、'.join(names[:9])}")
    if unit_parts:
        parts.append(" | ".join(unit_parts))

    core = _first_text(
        _nested(record, "core_function", "description"),
        _nested(record, "public_identity", "description"),
        _value(record, "narrative_positioning"),
        _nested(record, "actual_goal", "description"),
    )
    if core:
        parts.append(core)
    return " | ".join(parts) if parts else None


def _canon_summary(record: Any) -> str | None:
    if _canon_entity_type(record, "record") == "faction":
        faction_text = _faction_summary(record)
        if faction_text is not None:
            return faction_text
    direct = _first_text(
        _value(record, "summary"),
        _value(record, "premise"),
        _value(record, "description"),
        _value(record, "statement"),
    )
    if direct is not None:
        return direct
    parts = _text_list(
        _nested(record, "headquarters", "description"),
        _nested(record, "public_identity", "description"),
        _nested(record, "public_reputation", "description"),
        _nested(record, "stance_on_main_conflict", "summary"),
        _nested(record, "character_hook", "first_impression"),
        _nested(record, "ability", "rule"),
        _value(record, "content"),
        _value(record, "rule"),
        _value(record, "principle"),
    )
    return " | ".join(parts[:3]) if parts else None


def _canon_entity_type(record: Any, fallback: str) -> str:
    if (
        _value(record, "public_identity") is not None
        or _value(record, "core_function") is not None
        or _value(record, "importance") is not None
    ):
        return "faction"
    if _value(record, "basic_profile") is not None or _value(record, "personality") is not None:
        return "character"
    if _value(record, "statement") is not None and _value(record, "sensitivity") is not None:
        return "lore"
    return fallback


def _nested_text(value: Any) -> tuple[str, ...]:
    """Collect textual identifiers from nested, provider-independent references."""
    if isinstance(value, Mapping):
        return tuple(text for item in value.values() for text in _nested_text(item))
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return tuple(text for item in value for text in _nested_text(item))
    return _text_list(value)


def _ordered_canon_records(
    canon_records: Mapping[str, Any],
    *,
    requested_affiliation_id: str | None = None,
) -> list[tuple[str, Any]]:
    records = _sorted_records(canon_records)
    high_faction_ids: set[str] = set()
    referenced_lore_ids: set[str] = set()
    internal_system_identifiers: set[str] = set()
    for key, record in records:
        if _canon_entity_type(record, "record") != "faction":
            continue
        if _faction_importance_key(record)[0] == 0:
            high_faction_ids.add(key)
        internal_systems = (
            _nested(record, "internal_structure", "internal_systems")
            or _value(record, "internal_systems")
        )
        if isinstance(internal_systems, Sequence) and not isinstance(internal_systems, (str, bytes)):
            for system in internal_systems:
                if isinstance(system, Mapping):
                    referenced_lore_ids.update(_text_list(_value(system, "lore_refs")))
                    internal_system_identifiers.update(
                        text.casefold() for text in _text_list(
                            _value(system, "id"), _value(system, "name"), _value(system, "aliases")
                        ) if len(text.strip()) >= 2
                    )

    def sort_key(item: tuple[str, Any]) -> tuple[int, int, int, str]:
        key, record = item
        etype = _canon_entity_type(record, "record")
        if requested_affiliation_id and key == requested_affiliation_id:
            return (0, 0, 0, key)
        if etype == "faction":
            tier_rank, priority_rank = _faction_importance_key(record)
            return (1, tier_rank, priority_rank, key)
        if etype == "lore":
            tags = set(_text_list(_value(record, "tags")))
            rel_factions = set(_text_list(_nested(record, "related_entities", "factions")))
            sensitivity = (_first_text(_value(record, "sensitivity")) or "").lower()
            lore_text = " ".join(_nested_text((
                _value(record, "tags"), _value(record, "entity_refs"),
                _value(record, "title"), _value(record, "statement"),
            ))).casefold()
            category = (_first_text(_value(record, "category")) or "").casefold()
            internal_category = category in {
                "internal_system", "organizational_mechanism", "internal systems",
                "内部体系", "组织机制", "内部系统",
            }
            is_priority_lore = (
                key in referenced_lore_ids
                or internal_category
                or "internal_system" in {tag.casefold() for tag in tags}
                or any(identifier in lore_text for identifier in internal_system_identifiers)
                or (bool(rel_factions & high_faction_ids) and sensitivity == "secret")
            )
            if is_priority_lore:
                return (2, 0, 0, key)
        return (3, 0, 0, key)

    return sorted(records, key=sort_key)


def _canon_item(entity_id: str, record: Any, entity_type: str, reason: str) -> CanonContextItem:
    resolved_type = _canon_entity_type(record, entity_type) if entity_type == "record" else entity_type
    return CanonContextItem(
        entity_id=entity_id,
        entity_type=resolved_type,
        display_name=_first_text(
            _nested(record, "name", "display_name"),
            _value(record, "name"),
            _value(record, "title"),
        ),
        summary=_canon_summary(record),
        source=_source(entity_id, f"canon_{resolved_type}", ContextAuthority.PROJECT_CANON, reason),
    )


def _role_profile(record: Any) -> CombatRoleProfile | None:
    profile = _value(record, "combat_role_profile") or _nested(record, "combat", "combat_role_profile")
    if isinstance(profile, CombatRoleProfile):
        return profile
    if isinstance(profile, Mapping):
        return CombatRoleProfile.from_mapping(profile)
    tentative = _first_text(_nested(record, "combat", "tentative_role"), _value(record, "tentative_role"))
    if tentative is not None:
        normalized = tentative.strip().casefold()
        if normalized in CANONICAL_COMBAT_ROLES:
            return CombatRoleProfile(primary_role=normalized)  # type: ignore[arg-type]
    return None


def _relationship_items(
    records: Sequence[Mapping[str, Any]], authority: ContextAuthority
) -> tuple[RelationshipContextItem, ...]:
    result: list[RelationshipContextItem] = []
    for record in records:
        source_id = _first_text(_value(record, "source_entity_id"), _value(record, "source_id"), _value(record, "source"))
        target_id = _first_text(_value(record, "target_entity_id"), _value(record, "target_id"), _value(record, "target"))
        relation_type = _first_text(_value(record, "relation_type"), _value(record, "type"))
        relation_id = _first_text(_value(record, "relation_id"), _value(record, "id"))
        if source_id and target_id and relation_type and relation_id:
            result.append(
                RelationshipContextItem(
                    relation_id,
                    source_id,
                    target_id,
                    relation_type,
                    authority,
                    _first_text(_value(record, "description"), _value(record, "description_summary")),
                )
            )
    return tuple(result)


def _resolver_relationships(resolver: Any, story_repository: Any | None) -> tuple[RelationshipContextItem, ...]:
    """Reuse the production Canon read projection without changing its Web seam."""

    try:
        from web.services.canon import CanonEntityNotFoundError, CanonReadApplication

        application = CanonReadApplication(resolver=resolver, story_repository=story_repository)
        ids = set()
        for registry_name in ("factions", "lore", "characters", "projects", "cases", "incidents"):
            registry = getattr(resolver, registry_name, {})
            if isinstance(registry, Mapping):
                ids.update(str(item) for item in registry)
        if story_repository is not None and isinstance(getattr(story_repository, "canon", None), Mapping):
            ids.update(str(item) for item in story_repository.canon)
        records: list[Mapping[str, Any]] = []
        for entity_id in sorted(ids):
            try:
                detail = application.get(entity_id)
            except CanonEntityNotFoundError:
                continue
            records.extend(
                {
                    "relation_id": f"{detail.entity_id}:{index}:{relation.relation_type}",
                    "source_entity_id": relation.source_entity_id,
                    "target_entity_id": relation.target_entity_id,
                    "relation_type": relation.relation_type,
                    "description": relation.description,
                }
                for index, relation in enumerate(detail.relationships)
            )
        return _relationship_items(records, ContextAuthority.PROJECT_CANON)
    except (ImportError, AttributeError, KeyError, TypeError, ValueError):
        return ()


def _relationship_vocabulary() -> tuple[RelationshipVocabularyEntry, ...]:
    source = _source(
        "canon-read-relationship-projection",
        "production_canon_relationship_projection",
        ContextAuthority.PROJECT_CANON,
        "existing CanonReadApplication relationship projection",
    )
    return tuple(
        RelationshipVocabularyEntry(
            relation_id=relation_id,
            directionality="DIRECTED",
            inverse_relation_id=None,
            symmetric=None,
            applicable_entity_types=entity_types,
            production_status="PRODUCTION",
            source=source,
        )
        for relation_id, entity_types in _PRODUCTION_RELATIONSHIP_VOCABULARY
    )


def _overlap(signatures: Sequence[RosterDesignSignatureV2]) -> tuple[RosterOverlapEvidence, ...]:
    result: list[RosterOverlapEvidence] = []
    eligible = [item for item in signatures if item.membership_status.value == "IN_PROJECT_ROSTER"]
    for index, left in enumerate(eligible):
        for right in eligible[index + 1 :]:
            dimensions: list[str] = []
            if left.faction_id and left.faction_id == right.faction_id:
                dimensions.append("FACTION_OVERLAP")
            if set(left.combat_roles) & set(right.combat_roles):
                dimensions.append("COMBAT_ROLE_OVERLAP")
            if set(left.personality) & set(right.personality):
                dimensions.append("EXPLICIT_PERSONALITY_OVERLAP")
            if set(left.narrative) & set(right.narrative):
                dimensions.append("EXPLICIT_NARRATIVE_OVERLAP")
            if set(left.visual) & set(right.visual):
                dimensions.append("EXPLICIT_VISUAL_OVERLAP")
            if dimensions:
                result.append(RosterOverlapEvidence(left.character_id, right.character_id, tuple(dimensions)))
    return tuple(result)


def _allowed_project_roster_record(record: Any) -> bool:
    source_class = _value(record, "source_class")
    return source_class not in {
        RosterSourceClass.GENERATED_DRAFT.value,
        RosterSourceClass.REFERENCE_CHARACTER.value,
        RosterSourceClass.TEST_FIXTURE.value,
        RosterSourceClass.BENCHMARK_ONLY.value,
    }


_ORIGIN_CATEGORIES = {
    "体系培养": r"体系内?培养|组织培养|内部培养|定向培养|系统培养",
    "院校专业": r"院校|科班|大学毕业|学院毕业|职校|研究生|专业教育",
    "军旅特勤": r"军旅|退役|转业|特勤出身",
    "行业世家": r"行业世家|世代从事|世家出身",
    "家族传承": r"家族传承|家学|祖传|家传|承袭家业",
    "企业背景": r"(?:企业|财团)(?:出身|背景|培养|家庭)",
    "外派调任": r"外派|跨区调任|跨区调动|派驻",
    "宗教或技艺传承": r"师承|师门|学徒|技艺传承|宗教传承",
    "街区草根": r"(?:草根|草莽|街区|街头|零工)出身|(?:街头|街区)长大|街区草根",
}


def _roster_origin_labels(record: Any) -> tuple[str, ...]:
    """Project only explicit formative evidence, never current jobs or daily scenes."""
    evidence = _text_list(
        _nested(record, "geography", "origin_context"),
        _nested(record, "social_identity", "family_context"),
        _value(record, "origin_context"),
        _value(record, "background"),
        _nested(record, "narrative", "background"),
        _value(record, "summary"),
    )
    education = _text_list(_nested(record, "social_identity", "education_background"))
    labels: set[str] = set()
    for text in (*evidence, *education):
        for clause in re.split(r"[，。；,;！？\n]", text):
            if re.search(r"并非|不是|未曾|未受|没有|不曾|而非|从未", clause):
                continue
            labels.update(name for name, pattern in _ORIGIN_CATEGORIES.items() if re.search(pattern, clause))
            if text in education:
                if re.search(r"大学|学院|高校", clause):
                    labels.add("院校专业")
                if "训练" in clause:
                    labels.add("专业训练")
    return tuple(sorted(labels))


def summarize_roster_origins(roster: Sequence[RosterCharacterContext]) -> dict[str, int]:
    """Count each character once per supported category within the bounded roster."""
    by_id: dict[str, set[str]] = {}
    for item in roster:
        labels = by_id.setdefault(item.character_id, set())
        labels.update(label for label in item.narrative if label in _ORIGIN_CATEGORIES or label == "专业训练")
    counts = Counter(label for labels in by_id.values() for label in labels or {"未明确"})
    return dict(sorted(counts.items()))


def _roster_item(
    character_id: str,
    record: Any,
    origin: str,
    authority: ContextAuthority,
    *,
    combat_profile: CombatRoleProfile | None = None,
    combat_source: ContextSource | None = None,
) -> RosterCharacterContext:
    profile = _role_profile(record) or combat_profile
    personality = _nested(record, "personality")
    narrative = _nested(record, "basic_profile")
    narrative_section = _nested(record, "narrative")
    visual = _nested(record, "phenotype")
    product = _nested(record, "product")
    release = _nested(record, "release")
    story = _nested(record, "story")
    weapon = _nested(record, "weapon_design")
    ability = _nested(record, "ability")
    hook = _nested(record, "character_hook")
    life = _nested(record, "life")
    agent_profile = _nested(record, "agent_profile")
    connections = _nested(life, "social_connections")
    if not isinstance(connections, (list, tuple)):
        connections = ()
    relationship = next((
        description for link in connections if isinstance(link, Mapping)
        if (description := _first_text(link.get("description")))
    ), None)
    name_methods = _text_list(_nested(record, "name_design", "strategy"))
    source_class = _value(record, "source_class")
    try:
        source_class = RosterSourceClass(source_class) if source_class is not None else RosterSourceClass.CANON_PROJECT_CHARACTER
    except ValueError:
        source_class = RosterSourceClass.UNKNOWN
    membership = _value(record, "membership_status") or _value(record, "roster_membership_status")
    try:
        membership = RosterMembershipStatus(membership) if membership is not None else (
            RosterMembershipStatus.IN_PROJECT_ROSTER if authority == ContextAuthority.PROJECT_ROSTER else RosterMembershipStatus.UNKNOWN
        )
    except ValueError:
        membership = RosterMembershipStatus.UNKNOWN
    acceptance = _value(record, "acceptance_state")
    try:
        acceptance = AcceptanceState(acceptance) if acceptance is not None else AcceptanceState.ACCEPTANCE_STATE_UNKNOWN
    except ValueError:
        acceptance = AcceptanceState.ACCEPTANCE_STATE_UNKNOWN
    if acceptance is AcceptanceState.ACCEPTED:
        source_class = RosterSourceClass.ACCEPTED_PROJECT_CHARACTER
        membership = RosterMembershipStatus.IN_PROJECT_ROSTER
    world_status = _value(record, "world_status")
    try:
        world_status = WorldCharacterStatus(world_status) if world_status is not None else (
            WorldCharacterStatus.PROJECT_ROSTER_CHARACTER if membership is RosterMembershipStatus.IN_PROJECT_ROSTER else WorldCharacterStatus.PROJECT_WORLD_CHARACTER
        )
    except ValueError:
        world_status = WorldCharacterStatus.UNKNOWN
    item = RosterCharacterContext(
        character_id=character_id,
        display_name=_first_text(_nested(record, "name", "display_name"), _value(record, "name"), _value(record, "display_name")),
        origin=origin,
        source=_source(character_id, "canon_character" if authority == ContextAuthority.PROJECT_CANON else "project_roster", authority, "bounded project roster inventory"),
        source_class=source_class,
        membership_status=membership,
        world_status=world_status,
        acceptance_state=acceptance,
        faction_id=_first_text(_nested(record, "identity", "faction_id"), _value(record, "faction_id")),
        combat_role_profile=profile,
        combat_source=combat_source or (_source(character_id, "explicit_combat_evidence", ContextAuthority.DETERMINISTIC_SEMANTICS, "explicit combat profile evidence") if profile is not None else None),
        personality=_text_list(_nested(personality, "surface_traits"), _nested(personality, "underlying_traits"), _nested(personality, "values")),
        narrative=_text_list(
            _value(narrative, "occupation"),
            _value(record, "summary"),
            _value(record, "narrative") if isinstance(_value(record, "narrative"), (str, Sequence)) else None,
            _nested(narrative_section, "core_theme"),
        ),
        visual=_text_list(_nested(visual, "visible_traits"), _value(record, "visual_tags")),
        product=_text_list(
            _value(product, "roster_role"),
            _value(product, "availability"),
            _nested(record, "gameplay", "rarity"),
            _nested(record, "combat", "tentative_role"),
        ),
        release=_text_list(
            _value(release, "version"),
            _value(release, "date"),
            _nested(record, "gameplay", "release_status"),
        ),
        story_status=_text_list(_value(story, "status"), _value(record, "story_status")),
        # WHY: first_impression carries the character's presence and silhouette.
        # memorable_contrast is an "A, yet B" formula; leading with it taught the
        # model to imitate the formula instead of the roster's design language.
        lived_scenes=_text_list(
            _nested(hook, "first_impression"),
            _nested(hook, "memorable_contrast"),
            _nested(hook, "visual_or_behavioral_motif"),
            (_nested(personality, "habits") or ())[:3],
            _nested(agent_profile, "speech_style"),
            (_nested(life, "current_concerns") or ())[:2],
        ),
        personal_conflict=_first_text(
            _nested(narrative_section, "personal_conflict"), *_text_list(_nested(personality, "contradictions")),
        ),
        private_interest=_first_text(*_text_list(_nested(life, "hobbies"))),
        relationship_moment=relationship,
        name_methods=name_methods,
        # A display-only record can have migration notes in the review.
        # These are not evidence of a creative naming decision.
        name_transformation=_first_text(
            _nested(record, "naming_review", "transformation"),
            _nested(record, "name_design", "thematic_connection"),
        ) if name_methods else None,
        name_usage=_first_text(_nested(record, "name_design", "public_identity_connection")),
        common_address=_first_text(_nested(record, "name", "common_address")),
        signature_medium=_text_list(
            (
                f"武器《{_first_text(_nested(weapon, 'name'))}》（{_first_text(_nested(weapon, 'category')) or '媒介'}）："
                f"{_first_text(_nested(weapon, 'form'), _nested(weapon, 'character_connection')) or ''}"
            )
            if isinstance(weapon, Mapping) and _first_text(_nested(weapon, "name"))
            else None,
            _nested(ability, "rule") if isinstance(ability, Mapping) and _value(ability, "status") != "none" else None,
        ),
    )
    return replace(
        item,
        # Keep inferred categories out of explicit signature overlap comparisons.
        narrative=(*item.narrative, *_roster_origin_labels(record)),
        signature=RosterDesignSignatureV2(
            character_id=character_id,
            source_class=item.source_class,
            membership_status=item.membership_status,
            faction_id=item.faction_id,
            combat_roles=(
                tuple(
                    role
                    for role in (
                        item.combat_role_profile.primary_role if item.combat_role_profile else None,
                        *(item.combat_role_profile.secondary_roles if item.combat_role_profile else ()),
                    )
                    if role is not None
                )
            ),
            personality=item.personality,
            narrative=item.narrative,
            visual=item.visual,
        ),
    )


def _coverage(items: Sequence[RosterCharacterContext]) -> RosterMetadataCoverage:
    if not items:
        return RosterMetadataCoverage()

    def level(values: Sequence[object], *, identity: bool = False) -> CoverageLevel:
        count = sum(bool(value) for value in values)
        if count == len(values):
            return CoverageLevel.GOOD
        if count >= max(1, len(values) // 2):
            return CoverageLevel.PARTIAL
        if count:
            return CoverageLevel.SPARSE
        return CoverageLevel.ABSENT

    return RosterMetadataCoverage(
        identity=level([item.display_name for item in items]),
        membership=level([item.membership_status is not RosterMembershipStatus.UNKNOWN for item in items]),
        faction=level([item.faction_id for item in items]),
        combat=level([item.combat_role_profile for item in items]),
        relationships=CoverageLevel.ABSENT,
        personality=level([item.personality for item in items]),
        # Derived origin categories do not fill gaps in source narrative coverage.
        narrative=level([(item.signature or item).narrative for item in items]),
        visual=level([item.visual for item in items]),
        product=level([item.product for item in items]),
        release=level([item.release for item in items]),
        story_status=level([item.story_status for item in items]),
    )


def _references(
    records: Sequence[Any], limit: int, selector_metadata: Sequence[str]
) -> tuple[ReferencePrecedentContext, ...]:
    result: list[ReferencePrecedentContext] = []
    for reference_id, record in _sorted_records(records)[:limit]:
        facts = _value(record, "facts", record)
        identity = _value(facts, "identity", facts)
        names = _value(identity, "names", identity)
        narrative = _value(facts, "narrative", facts)
        presentation = _value(facts, "presentation", facts)
        analysis = _value(record, "analysis")
        combat_design = _value(analysis, "combat_design")
        product_design = _value(analysis, "product_design")
        differentiation = _value(analysis, "differentiation")
        provenance = _value(record, "provenance")
        source_ids = tuple(
            source_id
            for source_id, _ in _sorted_records(_value(provenance, "sources", ()))
        )
        raw_roles = (
            _value(analysis, "combat_roles"),
            _value(analysis, "normalized_roles"),
            _value(combat_design, "combat_roles"),
            [getattr(item, "value", item) for item in (_value(combat_design, "normalized_roles") or ())],
        )
        result.append(
            ReferencePrecedentContext(
                reference_id=reference_id,
                display_name=_first_text(_value(names, "canonical"), _value(identity, "name")),
                game_id=_first_text(_value(identity, "game_id")),
                roles=_text_list(*raw_roles),
                narrative=_text_list(
                    _value(narrative, "faction"),
                    _value(narrative, "occupation"),
                    _value(narrative, "affiliations"),
                    _value(product_design, "narrative_hooks"),
                ),
                visual=_text_list(
                    _value(presentation, "official_visual_tags"),
                    _value(presentation, "official_character_keywords"),
                    _value(product_design, "visual_hooks"),
                    _value(product_design, "primary_selling_points"),
                    (_value(differentiation, "strongest_differentiators") or ())[:2],
                ),
                source=_source(reference_id, "reference_corpus_character", ContextAuthority.REFERENCE_PRECEDENT, "precedent-only selector output"),
                source_ids=source_ids,
                selector_metadata=tuple(selector_metadata),
            )
        )
    return tuple(result)


def _story_items(records: Mapping[str, Any] | Sequence[Any], limit: int) -> tuple[StoryContextItem, ...]:
    result: list[StoryContextItem] = []
    for story_id, record in _sorted_records(records)[:limit]:
        result.append(
            StoryContextItem(
                story_id=story_id,
                title=_first_text(_value(record, "title")),
                facts=_text_list(_value(record, "premise"), _value(record, "objective_facts"), _value(record, "exclusions")),
                source=_source(story_id, "story_canon", ContextAuthority.PROJECT_CANON, "current story Canon record"),
            )
        )
    return tuple(result)


def summarize_naming_rules(rules: Mapping[str, Any] | None) -> tuple[str, ...]:
    """Project known methodology fields to public, fixed text; never copy examples."""
    standalone_name = (
        "A stylized personal name, transliteration, mononym, or chosen social name can stand alone. "
        "Leave legal names and surnames unspecified unless the character's established identity needs them."
    )
    fallback = (
        standalone_name,
        "Use sound, social context and visual identity to compare display names across forms.",
        "Optional cultural, literary, scientific, foreign-language, phonetic, and sound-design approaches may be used when they fit the character.",
        "Do not invent etymology, copy roster/reference identities, or infer nationality from a name's language.",
    )
    if not isinstance(rules, Mapping):
        return fallback
    guidance: list[str] = []
    strategy = rules.get("naming_strategy")
    allowed = strategy.get("allowed", ()) if isinstance(strategy, Mapping) else ()
    strategy_labels = {
        "natural_naming": "日常姓名",
        "family_background": "家庭与成长背景",
        "classical_reference": "古典文化",
        "literary_reference": "文学",
        "mythological_reference": "神话",
        "film_reference": "影视",
        "theater_reference": "戏剧",
        "music_reference": "音乐",
        "visual_art_reference": "视觉艺术",
        "historical_reference": "历史",
        "religious_or_folklore_reference": "宗教与民俗",
        "professional_metaphor": "职业隐喻",
        "scientific_term": "科学术语",
        "foreign_language_wordplay": "外语词源与双关",
        "phonetic_reference": "音韵参照",
        "transliteration": "音译",
        "translation": "意译",
        "sound_design": "纯音韵创作",
        "stage_identity": "艺名",
        "online_identity": "网络身份名",
        "nickname_evolution": "口语昵称演化",
    }
    if isinstance(strategy, Mapping) and isinstance(allowed, Sequence) and not isinstance(allowed, (str, bytes)):
        allowed_values = {item for item in allowed if isinstance(item, str)}
        enabled_methods = [label for method, label in strategy_labels.items() if method in allowed_values]
        if enabled_methods:
            guidance.append(
                "可用命名方法族：" + "、".join(enabled_methods) + "；按人物概念和语境选择，不设语言或文化来源配额。"
            )
        if strategy.get("references_optional") is True or strategy.get("no_forced_allusion") is True:
            guidance.append("典故与文化引用是可选项；不为显得特别而强加来源。")

    if isinstance(rules.get("principle"), str) and rules["principle"].strip():
        guidance.append("姓名应服务于人物身份与生活语境；典故可选，音韵和日常来历同样成立。")

    forbidden_defaults = rules.get("forbidden_defaults")
    if isinstance(forbidden_defaults, Mapping) and (
        (isinstance(forbidden_defaults.get("rule"), str) and forbidden_defaults["rule"].strip())
        or forbidden_defaults.get("values")
    ):
        guidance.append("不要套用固定默认名或样板名；依据人物身份与语境提出姓名。")

    identity = rules.get("identity_rules")
    if isinstance(identity, Mapping):
        alias_requires_origin = any(
            isinstance(identity.get(key), Mapping)
            and identity[key].get("must_have_social_origin") is True
            for key in ("aliases", "codename")
        )
        if alias_requires_origin:
            guidance.append("选择昵称或代号时，给出可信的社交来历；这些身份形式不是必选项。")
        use_requires_origin = any(
            isinstance(identity.get(key), Mapping)
            and identity[key].get("must_have_origin_and_current_use") is True
            for key in ("stage_name", "online_handle")
        )
        if use_requires_origin:
            guidance.append("艺名或网络称呼应有当前使用场景与来历，但不要求每个角色使用这类身份。")

        optional_identity_forms = [
            label
            for key, label in (
                ("legal_name", "法定姓名"),
                ("native_name", "原生姓名"),
                ("localized_name", "本地化姓名"),
                ("aliases", "别名"),
                ("codename", "代号"),
                ("stage_name", "艺名"),
                ("online_handle", "网络称呼"),
            )
            if isinstance(identity.get(key), Mapping)
            and identity[key].get("required") is False
        ]
        if optional_identity_forms:
            guidance.append("姓名形态按人物需要选择；以下形式均非必填：" + "、".join(optional_identity_forms) + "。")

    origins = rules.get("allowed_codename_origins")
    if isinstance(origins, Sequence) and not isinstance(origins, (str, bytes)):
        origin_labels = {
            "professional_alias": "职业圈",
            "stage_identity": "演出",
            "online_identity": "网络社群",
            "team_or_band_name": "团队",
            "creator_signature": "创作署名",
            "competition_nickname": "竞赛",
            "project_call_sign": "项目呼号",
            "industry_name": "行业圈层",
            "work_alias": "工作关系",
        }
        enabled_origins = [
            label for origin, label in origin_labels.items() if origin in origins
        ]
        if enabled_origins:
            guidance.append("可选代号来历包括：" + "、".join(enabled_origins) + "。")

    reference_rules = rules.get("reference_rules")
    if isinstance(reference_rules, Mapping):
        if reference_rules.get("direct_famous_myth_name_as_ordinary_surname"):
            guidance.append("不要把知名神话人物名直接套作普通姓氏。")
        if reference_rules.get("direct_song_title_as_name"):
            guidance.append("不要直接搬用歌曲标题作为人物姓名。")
        if reference_rules.get("must_not_copy"):
            guidance.append("参考材料仅用于比较，不照搬其姓名或标志性身份。")

    background = rules.get("background_rules")
    if isinstance(background, Mapping):
        if background.get("name_language_does_not_determine_nationality") is True:
            guidance.append("Do not infer nationality from the language of a name.")
        if background.get("international_background_allowed") is True:
            guidance.append("International or localized name backgrounds are allowed when supported by character context.")
        if background.get("non_chinese_name_does_not_require_foreigner_exposition") is True:
            guidance.append("A non-Chinese name does not require foreign nationality or explanatory exposition.")
        if background.get("local_born_non_chinese_name_allowed") is True:
            guidance.append("A locally born person may use a non-Chinese name.")
        if background.get("localized_identity_may_be_primary_display_name") is True:
            guidance.append("A localized identity may be the primary display name when it fits the person.")

    review = rules.get("review")
    if isinstance(review, Mapping):
        checks = review.get("required_checks")
        review_labels = {
            "searchability": "检索辨识度",
            "pronounceability": "口语易读",
            "distinctiveness": "差异度",
            "ui_length": "界面显示长度",
            "nickname_potential": "昵称延展性",
            "character_fit": "人物适配度",
            "social_origin": "社会来历",
            "spoiler_safety": "剧透安全",
        }
        if isinstance(checks, Sequence) and not isinstance(checks, (str, bytes)):
            enabled_checks = [
                label for check, label in review_labels.items() if check in checks
            ]
            if enabled_checks:
                guidance.append("人工审阅：" + "、".join(enabled_checks) + "；这些是检查维度，不是命名配额。")

    first_roster = rules.get("first_seven_roster")
    if isinstance(first_roster, Mapping):
        if first_roster.get("enforce_nationality_quota") is False:
            guidance.append("不设置国籍或姓名语言配额。")
        if first_roster.get("public_alias_identity_recommended") is True:
            guidance.append("可按社交语境考虑公开别名，但不要求每个角色都有别名。")
    return (standalone_name, *dict.fromkeys(guidance)) if guidance else fallback


def assemble_character_planning_context_v2(
    plan: CharacterDesignPlan,
    *,
    request: Mapping[str, Any] | None = None,
    plan_v2: CharacterDesignPlanV2 | None = None,
    resolver: Any | None = None,
    canon_records: Mapping[str, Any] | None = None,
    project_roster_records: Sequence[Mapping[str, Any]] = (),
    combat_role_profiles: Mapping[str, CombatRoleProfile | Mapping[str, Any]] | None = None,
    relationships: Sequence[Mapping[str, Any]] = (),
    reference_relationships: Sequence[Mapping[str, Any]] = (),
    draft_relationships: Sequence[Mapping[str, Any]] = (),
    evaluation_relationships: Sequence[Mapping[str, Any]] = (),
    relationship_vocabulary: Sequence[str] = (),
    reference_records: Sequence[Any] = (),
    reference_repository: Any | None = None,
    reference_selector_metadata: Sequence[str] = (),
    story_records: Mapping[str, Any] | Sequence[Any] = (),
    story_repository: Any | None = None,
    drafts: Sequence[Mapping[str, Any]] = (),
    naming_rules: Mapping[str, Any] | None = None,
    world_ability_canon: Sequence[str] = (),
    limits: ContextAssemblyLimits | None = None,
    snapshot_id: str | None = None,
) -> CharacterPlanningContextV2:
    """Assemble existing evidence only; this function performs no retrieval or writes."""

    if not isinstance(plan, CharacterDesignPlan):
        raise TypeError("plan must be a CharacterDesignPlan")
    limits = limits or ContextAssemblyLimits()
    projected = plan_v2 or project_character_plan_v2(plan, request=request)

    if canon_records is None and resolver is not None:
        canon_records = {}
        for registry_name in ("characters", "factions", "lore", "projects", "cases", "incidents"):
            registry = getattr(resolver, registry_name, {})
            if isinstance(registry, Mapping):
                canon_records.update({str(key): value for key, value in registry.items()})
    canon_records = canon_records or {}
    ordered_canon = _ordered_canon_records(
        canon_records,
        requested_affiliation_id=plan.parsed_intent.requested_affiliation_id,
    )
    canon = tuple(
        _canon_item(key, record, "record", "existing resolver/adapter evidence")
        for key, record in ordered_canon[: limits.max_canon_items]
    )

    roster_records: list[tuple[str, Any]] = []
    if resolver is not None and isinstance(getattr(resolver, "characters", None), Mapping):
        roster_records.extend(_sorted_records(resolver.characters))
    roster_records.extend(
        item for item in _sorted_records(project_roster_records) if _allowed_project_roster_record(item[1])
    )
    combat_role_profiles = combat_role_profiles or {}

    def combat_for(character_id: str) -> tuple[CombatRoleProfile | None, ContextSource | None]:
        value = combat_role_profiles.get(character_id)
        if isinstance(value, CombatRoleProfile):
            profile = value
        elif isinstance(value, Mapping):
            profile = CombatRoleProfile.from_mapping(value)
        else:
            return None, None
        return profile, _source(
            character_id,
            "explicit_project_combat_profile",
            ContextAuthority.DETERMINISTIC_SEMANTICS,
            "explicit combat-role evidence supplied to the planning bridge",
        )

    roster = tuple(
        _roster_item(
            key,
            record,
            "PROJECT_CANON" if resolver is not None else "PROJECT_ROSTER",
            ContextAuthority.PROJECT_CANON if resolver is not None else ContextAuthority.PROJECT_ROSTER,
            combat_profile=combat_for(key)[0],
            combat_source=combat_for(key)[1],
        )
        for key, record in roster_records[: limits.max_roster_items]
    )

    canon_relationships = _relationship_items(
        relationships[: limits.max_relationships], ContextAuthority.PROJECT_CANON
    ) if relationships else _resolver_relationships(resolver, story_repository)[: limits.max_relationships]
    reference_relationship_items = _relationship_items(
        reference_relationships[: limits.max_relationships], ContextAuthority.REFERENCE_PRECEDENT
    )
    draft_relationship_items = _relationship_items(
        draft_relationships[: limits.max_relationships], ContextAuthority.GENERATED_DRAFT
    )
    evaluation_relationship_items = _relationship_items(
        evaluation_relationships[: limits.max_relationships], ContextAuthority.EXPERIMENTAL
    )

    requested = tuple(item.target for item in projected.relationship_strategy.requested_relationships)
    known_ids = {item.entity_id for item in canon} | {item.character_id for item in roster}
    unresolved = tuple(target for target in requested if target not in known_ids)

    if not reference_records and reference_repository is not None:
        reference_records = tuple(reference_repository.list_all())
    references = _references(reference_records, limits.max_references, reference_selector_metadata)

    if not story_records and story_repository is not None:
        story_records = getattr(story_repository, "canon", {})
    story = _story_items(story_records, limits.max_story_items)

    draft_items = tuple(
        DraftContextItem(
            draft_id=key,
            display_name=_first_text(_value(record, "display_name"), _nested(record, "name", "display_name"), _value(record, "name")),
            source=_source(key, "generated_draft", ContextAuthority.GENERATED_DRAFT, "explicit draft evidence; excluded from roster"),
        )
        for key, record in _sorted_records(drafts)[: limits.max_drafts]
    )

    gaps: list[ContextGap] = []
    if not canon:
        gaps.append(ContextGap(ContextGapCode.CANON_CONTEXT_UNAVAILABLE, "canon", "No bounded authoritative Canon records were supplied."))
    if not roster:
        gaps.append(ContextGap(ContextGapCode.ROSTER_CONTEXT_UNAVAILABLE, "roster", "No project Canon/roster records were supplied."))
    if not canon_relationships:
        gaps.append(ContextGap(ContextGapCode.RELATIONSHIP_CONTEXT_UNAVAILABLE, "relationships", "No authoritative relationship facts were supplied."))
    if unresolved:
        gaps.append(ContextGap(ContextGapCode.RELATIONSHIP_COVERAGE_INCOMPLETE, "relationships", f"Requested targets remain ungrounded: {', '.join(unresolved)}."))
    vocabulary = _relationship_vocabulary()
    if not story:
        gaps.append(ContextGap(ContextGapCode.STORY_CONTEXT_UNAVAILABLE, "story", "No current story Canon records were supplied."))
    if not references:
        gaps.append(ContextGap(ContextGapCode.REFERENCE_CONTEXT_UNAVAILABLE, "references", "No precedent-only Reference Corpus records were supplied."))
    coverage = _coverage(roster)
    if canon_relationships and roster:
        related_roster_ids = {
            item.character_id
            for item in roster
            if any(
                relation.source_id == item.character_id or relation.target_id == item.character_id
                for relation in canon_relationships
            )
        }
        relationship_level = (
            CoverageLevel.GOOD
            if len(related_roster_ids) == len(roster)
            else CoverageLevel.PARTIAL
            if related_roster_ids
            else CoverageLevel.SPARSE
        )
        coverage = replace(coverage, relationships=relationship_level)
    if coverage.product in {CoverageLevel.ABSENT, CoverageLevel.SPARSE}:
        gaps.append(ContextGap(ContextGapCode.PRODUCT_POSITIONING_UNAVAILABLE, "roster", "Product/release positioning is not authoritative in the current roster records."))
    if coverage.combat in {CoverageLevel.ABSENT, CoverageLevel.SPARSE}:
        gaps.append(ContextGap(ContextGapCode.ROSTER_COMBAT_COVERAGE_INCOMPLETE, "roster", "No explicit combat-role evidence covers the current roster entries."))
    if coverage.story_status in {CoverageLevel.ABSENT, CoverageLevel.SPARSE}:
        gaps.append(ContextGap(ContextGapCode.ROSTER_STORY_STATUS_UNAVAILABLE, "roster", "No structured current-story status covers the current roster entries."))
    if coverage.visual in {CoverageLevel.ABSENT, CoverageLevel.SPARSE}:
        gaps.append(ContextGap(ContextGapCode.ROSTER_METADATA_SPARSE, "roster", "Visual roster metadata is sparse or absent."))
    if roster and coverage.membership is not CoverageLevel.GOOD:
        gaps.append(ContextGap(ContextGapCode.ROSTER_MEMBERSHIP_PARTIALLY_KNOWN, "roster", "World-character records do not establish playable or accepted roster membership."))
    if not any(item.acceptance_state is AcceptanceState.ACCEPTED for item in roster):
        gaps.append(ContextGap(ContextGapCode.HUMAN_ACCEPTANCE_STATE_UNAVAILABLE, "roster", "No auditable human acceptance state is present."))

    requested_profile = projected.gameplay_identity.combat_role_profile or plan.combat_role_profile
    if requested_profile is not None and requested_profile.is_unspecified:
        requested_profile = None
    combat = CombatPlanningContext(
        requested_role_profile=requested_profile,
        semantic_metadata=tuple(plan.selected_patterns),
    )
    identity = snapshot_id
    if identity is None:
        fingerprint = {
            "request_id": projected.request_id,
            "plan_v2": projected.to_dict(),
            "canon": [item.entity_id for item in canon],
            "roster": [item.character_id for item in roster],
            "relationships": [item.relation_id for item in canon_relationships],
            "references": [item.reference_id for item in references],
            "story": [item.story_id for item in story],
        }
        encoded = json.dumps(fingerprint, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        identity = f"planning-context-v2:{hashlib.sha256(encoded).hexdigest()[:16]}"

    return CharacterPlanningContextV2(
        schema_version=CHARACTER_PLANNING_CONTEXT_V2_SCHEMA,
        snapshot_id=identity,
        intent=plan.parsed_intent,
        plan_v1=plan,
        plan_v2=projected,
        canon=canon,
        roster=roster,
        drafts=draft_items,
        canon_relationships=tuple(canon_relationships),
        reference_relationships=reference_relationship_items,
        draft_relationships=draft_relationship_items,
        evaluation_relationships=evaluation_relationship_items,
        requested_relationships=requested,
        unresolved_relationships=unresolved,
        relationship_vocabulary=vocabulary,
        combat=combat,
        references=references,
        story=story,
        gaps=tuple(gaps),
        roster_coverage=coverage,
        roster_signatures=tuple(item.signature for item in roster if item.signature is not None),
        overlap_evidence=_overlap(tuple(item.signature for item in roster if item.signature is not None)),
        naming_craft_principles=summarize_naming_rules(naming_rules),
        world_ability_canon=tuple(world_ability_canon),
        limits=limits,
    )
