"""Versioned, review-first proposal emitted by the Character Generation V2 model.

The provider-facing contract intentionally contains only creative content.
This module organizes that content without claiming Canon authority or
constructing a formal CharacterDraft before an explicit human review action.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any

from combat_semantics import CombatRoleProfile

from .character_draft import CharacterDraft
from .field_authorization import CharacterGenerationField, FieldAuthorizationState
from .finalization_input import CharacterFinalizationInputV1
from .taste_guard import evaluate_in_world_meta_game_text
from .weapon_design import (
    WEAPON_DESIGN_CONTENT_FIELDS,
    WEAPON_DESIGN_PROPOSAL_JSON_SCHEMA,
    CharacterWeaponDesign,
)

CHARACTER_DRAFT_PROPOSAL_V1 = "character_draft_proposal_v1"

# These are the only fields requested from the V2 Generator. Every content
# field may be omitted; the version discriminator is the sole required key.
CHARACTER_DRAFT_PROPOSAL_V1_PROVIDER_FIELDS = (
    "proposal_version",
    "name",
    "occupation",
    "social_role",
    "design_pitch",
    "personality",
    "background",
    "story_hook",
    "ability_concept",
    "knowledge_scope",
    "relationship_ideas",
    "visual_direction",
    "legal_age_status",
    "weapon_design",
)

CHARACTER_DRAFT_PROPOSAL_V1_SCHEMA: Mapping[str, Any] = MappingProxyType(
    {
        "type": "object",
        "required": ["proposal_version"],
        "properties": {
            "proposal_version": {
                "type": "string",
                "const": CHARACTER_DRAFT_PROPOSAL_V1,
            },
            "name": {"type": ["string", "null"]},
            "occupation": {"type": ["string", "null"]},
            "social_role": {"type": ["string", "null"]},
            "design_pitch": {"type": ["string", "null"]},
            "personality": {
                "anyOf": [
                    {"type": "string"},
                    {"type": "array", "items": {"type": "string"}},
                    {"type": "null"},
                ]
            },
            "background": {"type": ["string", "null"]},
            "story_hook": {"type": ["string", "null"]},
            "ability_concept": {"type": ["string", "null"]},
            "knowledge_scope": {"type": ["string", "null"]},
            "relationship_ideas": {
                "anyOf": [
                    {"type": "string"},
                    {"type": "array", "items": {"type": "string"}},
                    {"type": "null"},
                ]
            },
            "visual_direction": {"type": ["string", "null"]},
            "legal_age_status": {
                "type": ["string", "null"],
                "enum": ["minor", "adult", "unknown", None],
            },
            "weapon_design": dict(WEAPON_DESIGN_PROPOSAL_JSON_SCHEMA),
        },
        # Unknown properties are retained as review-only material by the
        # parser. They never become CharacterDraft or Canon fields directly.
        "additionalProperties": True,
    }
)

CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT = (
    "Return one root JSON object using proposal_version "
    f"{CHARACTER_DRAFT_PROPOSAL_V1!r}. The version field is required. "
    "Leave UNAUTHORIZED fields and ungrounded CANON_GROUNDED_ONLY facts omitted "
    "instead of fabricating Canon; however, for any playable character "
    "(non-npc_only) where NEW_DESIGN_AUTHORIZED applies, you MUST explicitly "
    "author concrete, non-null values for occupation, social_role, design_pitch, "
    "personality, background, story_hook, ability_concept (a bounded finite "
    "cognitive/combat bias with concrete triggers and limits), knowledge_scope, "
    "visual_direction, and weapon_design — NEVER escape by returning null for "
    "ability_concept or social_role. Do not add empty placeholders. The "
    "program supplies draft IDs, status, gender and affiliation from the "
    "frozen input, combat-role structure, Canon basis, relationships as "
    "formal references, and missing-field diagnostics. Keep relationship "
    "ideas as prose; do not invent target IDs. Keep visual_direction as a "
    "proposal, not a Canon fact. Do not output age, age_range, age_band, "
    "lifespan, or birth time. "
    "正文用 naming_design.selected_name 或自然代词指代本人。风格化本名、音译名、单名或代号可独立成立，无需额外编造法定真名。"
    "禁止在正文中复用未选中的命名候选或拒绝项，包括把它们写进 background、story_hook 或 social_role 充当原名、真名或化名。"
    "只有用户明确要求、Canon 已确立或冻结方向明确需要双重身份时，才可使用独立有依据的第二称呼。"
    "Each field has a distinct information role: consistency means fact-compatible "
    "facets, not one repeated personality label. Personality, background, interests, "
    "visual taste, and ability may have different origins; an interest need not "
    "become a combat mechanic. When authorized, keep background concise around "
    "defining choices, present standing, ordinary moments, or selective mystery; "
    "do not force a pre-enlistment civilian-trade resume, trauma, or a fixed "
    "turning-point story. Use supplied Canon roles "
    "and organization ecology for specific relationship tensions. New or old "
    "relationship people are review proposals, never established Canon facts; "
    "do not force a fixed count. Do not output "
    "draft_id, status, faction_id, combat_role_profile, canon_basis, "
    "relationships, new_design_elements, or approval states. Unknown fields "
    "will be retained for human review and will not be interpreted as formal "
    "design fields. Use legal_age_status only as minor, adult, or unknown; "
    "choose unknown unless the request or supported Canon establishes it. "
    "When designing a playable character, include a weapon_design that covers "
    "name, free-form category, physical form, operation, concrete combat "
    "expression, confirmed special properties, character fit and explicit "
    "limits. Never infer a fixed weapon family from occupation or personality, "
    "graft hobby hardware literally onto weapon shapes, or name weapons as "
    "office-task tools such as '签收锤'; "
    "NPCs may omit weapon_design. Keep main_dps triggers repeatable in live "
    "combat without pre-fight walk chores or once-per-day location lockouts, "
    "and keep story_hook as one coherent scene. Do not invent numeric balance or new world rules. "
    "Weapon design is an unreviewed proposal; do not output approval status. "
    "DIEGETIC PROSE BOUNDARY: A/S grades, rarity, stars, SSR/SR, banners, "
    "pulling, main/sub DPS, frontline/backline slots, multipliers, constellations, "
    "relics, T0 and internal IDs (such as faction_008 or division_022) are "
    "out-of-universe metadata. They may only appear in structured metadata fields. "
    "Never write them as in-world ranks, faction codes, career history, titles or "
    "events in occupation, social_role, design_pitch, personality, background, "
    "story_hook, ability_concept, knowledge_scope, visual_direction, weapon_design "
    "or relationship_ideas. Always use the official organization name and crisp, "
    "cinematic urban prose (no '玩家会想要……' pitch openers or 'XX·XX' weapon names). "
    "Close every JSON array field (personality and relationship_ideas) with ']' "
    "before starting the next root key, and keep weapon_design strictly to its "
    "8 content keys without repeating null root keys inside weapon_design.\n"
    "Return JSON only, without markdown or surrounding prose.\n"
    "Provider-facing shape (only proposal_version is required):\n"
    + json.dumps(
        dict(CHARACTER_DRAFT_PROPOSAL_V1_SCHEMA),
        ensure_ascii=False,
        separators=(",", ":"),
    )
)

PROMOTION_REQUIRED_FIELDS = (
    "name",
    "occupation",
    "social_role",
    "design_pitch",
    "background",
    "story_hook",
    "ability_concept",
    "knowledge_scope",
)

_GOVERNED_CONTENT_FIELDS = tuple(item.value for item in CharacterGenerationField)
_MAX_UNMAPPED_BYTES = 16_384
_MAX_UNMAPPED_DEPTH = 8
_MAX_UNMAPPED_ITEMS = 64


class ProposalGenerationStatus(str, Enum):
    GENERATED_DRAFT = "GENERATED_DRAFT"
    REJECTED = "REJECTED"


class ProposalReviewStatus(str, Enum):
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"


class ProposalCanonStatus(str, Enum):
    NOT_RUN = "NOT_RUN"
    PASSED = "PASSED"
    WARNING = "WARNING"
    FAILED = "FAILED"


class CharacterDraftProposalError(ValueError):
    """Safe, content-free error for an unsupported proposal contract."""

    def __init__(self, reason_code: str, field_path: str) -> None:
        self.reason_code = reason_code
        self.field_path = field_path
        super().__init__(f"{reason_code} at {field_path}")


class CharacterDraftProposalNeedsReview(ValueError):
    """Raised when explicit review cannot yet produce a complete strict draft."""

    def __init__(self, missing_fields: Sequence[str]) -> None:
        self.missing_fields = tuple(sorted(set(missing_fields)))
        super().__init__("Proposal requires human completion before validation")


@dataclass(frozen=True)
class ProposalFieldIssue:
    """Content-free field diagnosis; generated values stay in the proposal."""

    field_path: str
    code: str
    expected_type: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "field_path": self.field_path,
            "code": self.code,
            "expected_type": self.expected_type,
        }


@dataclass(frozen=True)
class CharacterDraftProposalV1:
    """Editable partial content, separate from the formal CharacterDraft."""

    draft_id: str
    proposal_version: str
    generation_status: ProposalGenerationStatus
    review_status: ProposalReviewStatus
    canon_status: ProposalCanonStatus
    frozen_name: str | None
    name: str | None
    legal_age_status: str
    gender: str | None
    faction_id: str | None
    combat_role_profile: CombatRoleProfile
    occupation: str | None
    social_role: str | None
    design_pitch: str | None
    personality: tuple[str, ...]
    background: str | None
    story_hook: str | None
    ability_concept: str | None
    knowledge_scope: str | None
    relationship_ideas: tuple[str, ...]
    visual_direction: str | None
    weapon_design: CharacterWeaponDesign | None
    missing_fields: tuple[str, ...]
    optional_missing_fields: tuple[str, ...]
    field_issues: tuple[ProposalFieldIssue, ...]
    unmapped_fields: Mapping[str, Any]
    normalized_fields: tuple[str, ...]
    new_design_fields: tuple[str, ...]
    playable: bool | None = None
    rarity: str | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"draft_[A-Za-z0-9][A-Za-z0-9_.-]*", self.draft_id):
            raise ValueError("draft_id must use the draft_ namespace")
        if self.proposal_version != CHARACTER_DRAFT_PROPOSAL_V1:
            raise ValueError("unsupported CharacterDraft proposal version")
        if self.legal_age_status not in {"minor", "adult", "unknown"}:
            raise ValueError("legal_age_status must be minor, adult, or unknown")
        if self.playable is not None and not isinstance(self.playable, bool):
            raise TypeError("playable must be a bool or None")
        if self.rarity is not None and self.rarity not in {"A", "S"}:
            raise ValueError("rarity must be 'A', 'S', or None")
        if not isinstance(self.combat_role_profile, CombatRoleProfile):
            raise TypeError("combat_role_profile must be a CombatRoleProfile")
        if self.weapon_design is not None and not isinstance(
            self.weapon_design, CharacterWeaponDesign
        ):
            raise TypeError("weapon_design must be a CharacterWeaponDesign or None")
        for name in (
            "personality",
            "relationship_ideas",
            "missing_fields",
            "optional_missing_fields",
            "field_issues",
            "normalized_fields",
            "new_design_fields",
        ):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        object.__setattr__(
            self,
            "unmapped_fields",
            _freeze_json_mapping(self.unmapped_fields),
        )
        if self.generation_status is ProposalGenerationStatus.REJECTED:
            if self.review_status is not ProposalReviewStatus.REJECTED:
                raise ValueError("a rejected proposal must have rejected review status")
        elif self.review_status is ProposalReviewStatus.REJECTED:
            raise ValueError("a generated proposal cannot start with rejected review status")

    def to_dict(self) -> dict[str, Any]:
        return {
            "draft_id": self.draft_id,
            "proposal_version": self.proposal_version,
            "generation_status": self.generation_status.value,
            "review_status": self.review_status.value,
            "canon_status": self.canon_status.value,
            "frozen_name": self.frozen_name,
            "name": self.name,
            "legal_age_status": self.legal_age_status,
            "gender": self.gender,
            "playable": self.playable,
            "rarity": self.rarity,
            "faction_id": self.faction_id,
            "combat_role_profile": self.combat_role_profile.to_dict(),
            "occupation": self.occupation,
            "social_role": self.social_role,
            "design_pitch": self.design_pitch,
            "personality": list(self.personality),
            "background": self.background,
            "story_hook": self.story_hook,
            "ability_concept": self.ability_concept,
            "knowledge_scope": self.knowledge_scope,
            "relationship_ideas": list(self.relationship_ideas),
            "visual_direction": self.visual_direction,
            "weapon_design": self.weapon_design.to_dict() if self.weapon_design else None,
            "missing_fields": list(self.missing_fields),
            "optional_missing_fields": list(self.optional_missing_fields),
            "field_issues": [item.to_dict() for item in self.field_issues],
            "unmapped_fields": _thaw_json(self.unmapped_fields),
            "normalized_fields": list(self.normalized_fields),
            "new_design_fields": list(self.new_design_fields),
        }

    @classmethod
    def from_provider_mapping(
        cls,
        payload: Mapping[str, Any],
        finalization_input: CharacterFinalizationInputV1,
    ) -> "CharacterDraftProposalV1":
        """Organize one JSON object; omissions remain review data, not failures."""

        if not isinstance(payload, Mapping):
            raise CharacterDraftProposalError("PROPOSAL_ROOT_NOT_OBJECT", "$")
        if not isinstance(finalization_input, CharacterFinalizationInputV1):
            raise TypeError("finalization_input must be CharacterFinalizationInputV1")
        version = payload.get("proposal_version")
        if version != CHARACTER_DRAFT_PROPOSAL_V1:
            raise CharacterDraftProposalError(
                "PROPOSAL_VERSION_INVALID", "proposal_version"
            )

        issues: list[ProposalFieldIssue] = []
        normalized: list[str] = []
        unmapped: dict[str, Any] = {}
        provider_fields = frozenset(CHARACTER_DRAFT_PROPOSAL_V1_PROVIDER_FIELDS)
        working_payload: dict[str, Any] = dict(payload)
        overflow_notes: dict[str, Any] = {}
        for array_field in _ARRAY_PROPOSAL_FIELDS:
            raw_array = working_payload.get(array_field)
            if isinstance(raw_array, list):
                working_payload[array_field] = _unpack_overflow_list(
                    array_field,
                    raw_array,
                    provider_fields,
                    working_payload,
                    overflow_notes,
                    normalized,
                )
        overflow_unpacked = any(
            entry.endswith(":unpacked_overflow_fields") for entry in normalized
        )

        def text_field(name: str) -> str | None:
            if name not in working_payload or working_payload[name] is None:
                return None
            value = working_payload[name]
            if not isinstance(value, str):
                issues.append(ProposalFieldIssue(name, "FIELD_TYPE_INVALID", "string|null"))
                unmapped[name] = value
                return None
            cleaned = value.strip()
            return cleaned or None

        def text_collection(name: str) -> tuple[str, ...]:
            if name not in working_payload or working_payload[name] is None:
                return ()
            value = working_payload[name]
            if isinstance(value, str):
                cleaned = value.strip()
                if not cleaned:
                    return ()
                normalized.append(f"{name}:string_to_array")
                return (cleaned,)
            if isinstance(value, list) and all(
                isinstance(item, str) and item.strip() for item in value
            ):
                return tuple(item.strip() for item in value)
            issues.append(
                ProposalFieldIssue(name, "FIELD_TYPE_INVALID", "string|array[string]|null")
            )
            unmapped[name] = value
            return ()

        semantic = finalization_input.semantic
        naming = semantic.get("naming_design")
        frozen_name = (
            naming.get("selected_name")
            if isinstance(naming, Mapping)
            and isinstance(naming.get("selected_name"), str)
            else None
        )
        generated_name = text_field("name")
        if frozen_name is not None:
            name = frozen_name
            if generated_name is None:
                normalized.append("name:from_frozen_naming")
            elif generated_name != frozen_name:
                issues.append(
                    ProposalFieldIssue("name", "FROZEN_NAME_MISMATCH", "frozen name")
                )
                unmapped["generated_name"] = generated_name
        else:
            name = generated_name

        semantic_age = semantic.get("legal_age_status")
        legal_age_status = working_payload.get("legal_age_status")
        if legal_age_status is None:
            if semantic_age in {"minor", "adult"}:
                legal_age_status = semantic_age
                normalized.append("legal_age_status:from_resolved_intent")
            else:
                legal_age_status = "unknown"
                normalized.append("legal_age_status:unknown_default")
        elif legal_age_status not in {"minor", "adult", "unknown"}:
            issues.append(
                ProposalFieldIssue(
                    "legal_age_status", "FIELD_ENUM_INVALID", "minor|adult|unknown"
                )
            )
            unmapped["legal_age_status"] = legal_age_status
            legal_age_status = semantic_age if semantic_age in {"minor", "adult"} else "unknown"
        elif legal_age_status == "unknown" and semantic_age in {"minor", "adult"}:
            legal_age_status = semantic_age
            normalized.append("legal_age_status:from_resolved_intent")

        raw_playable = semantic.get("playable")
        playable = raw_playable if isinstance(raw_playable, bool) else None
        raw_rarity = semantic.get("rarity")
        rarity = raw_rarity if raw_rarity in {"A", "S"} else None

        gender_requirement = semantic.get("gender_requirement")
        gender: str | None = None
        if isinstance(gender_requirement, Mapping):
            required_gender = gender_requirement.get("required_value")
            if isinstance(required_gender, str):
                gender = required_gender
            elif gender_requirement.get("remain_unspecified") is not True:
                issues.append(
                    ProposalFieldIssue(
                        "gender", "FROZEN_GENDER_UNRESOLVED", "resolved string|null"
                    )
                )

        faction_id = semantic.get("requested_affiliation_id")
        if faction_id is not None and not isinstance(faction_id, str):
            raise CharacterDraftProposalError(
                "FROZEN_AFFILIATION_INVALID", "requested_affiliation_id"
            )

        raw_profile = semantic.get("combat_semantics")
        try:
            combat_role_profile = (
                CombatRoleProfile.from_mapping(raw_profile)
                if isinstance(raw_profile, Mapping)
                else CombatRoleProfile()
            )
        except (TypeError, ValueError):
            raise CharacterDraftProposalError(
                "FROZEN_COMBAT_PROFILE_INVALID", "combat_semantics"
            ) from None

        occupation = text_field("occupation")
        social_role = text_field("social_role")
        design_pitch = text_field("design_pitch")
        personality = text_collection("personality")
        background = text_field("background")
        story_hook = text_field("story_hook")
        ability_concept = text_field("ability_concept")
        knowledge_scope = text_field("knowledge_scope")
        relationship_ideas = text_collection("relationship_ideas")
        visual_direction = text_field("visual_direction")
        weapon_design: CharacterWeaponDesign | None = None
        weapon_raw = working_payload.get("weapon_design")
        if weapon_raw is not None:
            if (
                isinstance(weapon_raw, Mapping)
                and set(WEAPON_DESIGN_CONTENT_FIELDS) <= set(weapon_raw)
                and "design_status" not in weapon_raw
            ):
                extra_keys = set(weapon_raw) - set(WEAPON_DESIGN_CONTENT_FIELDS)
                if extra_keys and all(
                    (extra_key in provider_fields and weapon_raw[extra_key] is None)
                    or (
                        overflow_unpacked
                        and extra_key.endswith("_note")
                        and isinstance(weapon_raw[extra_key], str)
                    )
                    for extra_key in extra_keys
                ):
                    for extra_key in sorted(extra_keys):
                        if weapon_raw[extra_key] is not None:
                            unmapped[extra_key] = weapon_raw[extra_key]
                            issues.append(ProposalFieldIssue(extra_key, "UNMAPPED_FIELD", None))
                    weapon_raw = {
                        field: weapon_raw[field] for field in WEAPON_DESIGN_CONTENT_FIELDS
                    }
                    normalized.append("weapon_design:stripped_spilled_sibling_keys")
            try:
                if not isinstance(weapon_raw, Mapping):
                    raise ValueError("weapon_design must be an object or null")
                weapon_design = CharacterWeaponDesign.from_provider_mapping(weapon_raw)
            except (TypeError, ValueError):
                issues.append(
                    ProposalFieldIssue("weapon_design", "FIELD_TYPE_INVALID", "weapon_design|null")
                )
                unmapped["weapon_design"] = weapon_raw

        for key, value in {**working_payload, **overflow_notes}.items():
            if key not in provider_fields:
                unmapped[str(key)] = value
                issues.append(
                    ProposalFieldIssue(str(key), "UNMAPPED_FIELD", None)
                )

        field_values: dict[str, Any] = {
            "occupation": occupation,
            "social_role": social_role,
            "design_pitch": design_pitch,
            "personality": personality,
            "background": background,
            "story_hook": story_hook,
            "ability_concept": ability_concept,
            "knowledge_scope": knowledge_scope,
            "weapon_design": weapon_design.content_dict() if weapon_design else None,
        }
        meta_leaks = evaluate_in_world_meta_game_text({
            **field_values,
            "relationship_ideas": relationship_ideas,
            "visual_direction": visual_direction,
        })
        issues.extend(
            ProposalFieldIssue(item.field_path, "META_GAME_TERMINOLOGY_LEAK", None)
            for item in meta_leaks
        )
        authorization_states, exact_values = _field_authority(finalization_input)
        unauthorized_content = False
        new_design_fields: list[str] = []
        for field_name, value in field_values.items():
            state = authorization_states[field_name]
            if state is FieldAuthorizationState.NEW_DESIGN_AUTHORIZED:
                new_design_fields.append(field_name)
                continue
            if not value:
                continue
            if state is FieldAuthorizationState.UNAUTHORIZED:
                issues.append(
                    ProposalFieldIssue(field_name, "UNAUTHORIZED_FIELD_CONTENT", None)
                )
                unauthorized_content = True
            elif state is FieldAuthorizationState.CANON_GROUNDED_ONLY:
                allowed = exact_values[field_name]
                if _plain_json(value) not in allowed:
                    issues.append(
                        ProposalFieldIssue(field_name, "CANON_VALUE_MISMATCH", None)
                    )
                    unauthorized_content = True

        missing_fields = tuple(
            field_name
            for field_name in PROMOTION_REQUIRED_FIELDS
            if not _nonempty_text(
                name if field_name == "name" else field_values.get(field_name)
            )
        )
        optional_missing = tuple(
            field_name
            for field_name, value in (
                ("personality", personality),
                ("relationship_ideas", relationship_ideas),
                ("visual_direction", visual_direction),
                ("weapon_design", weapon_design),
            )
            if not value
        )
        has_creative_content = any(
            bool(value)
            for value in (
                occupation,
                social_role,
                design_pitch,
                personality,
                background,
                story_hook,
                ability_concept,
                knowledge_scope,
                relationship_ideas,
                visual_direction,
                weapon_design,
            )
        )
        rejected = unauthorized_content or not has_creative_content
        if not has_creative_content:
            issues.append(
                ProposalFieldIssue("$", "MINIMUM_CREATIVE_CONTENT_MISSING", None)
            )
        generation_status = (
            ProposalGenerationStatus.REJECTED
            if rejected
            else ProposalGenerationStatus.GENERATED_DRAFT
        )
        review_status = (
            ProposalReviewStatus.REJECTED
            if rejected
            else ProposalReviewStatus.REVIEW_REQUIRED
        )
        return cls(
            draft_id=_proposal_draft_id(finalization_input),
            proposal_version=CHARACTER_DRAFT_PROPOSAL_V1,
            generation_status=generation_status,
            review_status=review_status,
            canon_status=ProposalCanonStatus.NOT_RUN,
            frozen_name=frozen_name,
            name=name,
            legal_age_status=legal_age_status,
            gender=gender,
            playable=playable,
            rarity=rarity,
            faction_id=faction_id,
            combat_role_profile=combat_role_profile,
            occupation=occupation,
            social_role=social_role,
            design_pitch=design_pitch,
            personality=personality,
            background=background,
            story_hook=story_hook,
            ability_concept=ability_concept,
            knowledge_scope=knowledge_scope,
            relationship_ideas=relationship_ideas,
            visual_direction=visual_direction,
            weapon_design=weapon_design,
            missing_fields=missing_fields,
            optional_missing_fields=optional_missing,
            field_issues=tuple(issues),
            unmapped_fields=unmapped,
            normalized_fields=tuple(normalized),
            new_design_fields=tuple(new_design_fields),
        )


def build_character_draft_from_review(
    payload: Mapping[str, Any],
    *,
    review_confirmed: bool,
) -> CharacterDraft:
    """Create a strict draft only after explicit review and complete fields.

    Human-confirmed creative fields are marked as proposed design so CanonChecker
    reviews them as candidates, never as unsupported claims of existing Canon.
    """

    if review_confirmed is not True:
        raise CharacterDraftProposalError("REVIEW_CONFIRMATION_REQUIRED", "confirmation")
    if not isinstance(payload, Mapping):
        raise CharacterDraftProposalError("PROPOSAL_REVIEW_INVALID", "proposal")
    if payload.get("proposal_version") != CHARACTER_DRAFT_PROPOSAL_V1:
        raise CharacterDraftProposalError("PROPOSAL_VERSION_INVALID", "proposal_version")
    if payload.get("generation_status") == ProposalGenerationStatus.REJECTED.value:
        raise CharacterDraftProposalError("PROPOSAL_REJECTED", "generation_status")

    meta_leaks = evaluate_in_world_meta_game_text({
        field_name: payload.get(field_name, ())
        for field_name in (
            "occupation", "social_role", "design_pitch", "personality", "background",
            "story_hook", "ability_concept", "knowledge_scope", "visual_direction",
            "weapon_design", "relationship_ideas",
        )
    })
    if meta_leaks:
        raise CharacterDraftProposalError(
            "META_GAME_TERMINOLOGY_LEAK", meta_leaks[0].field_path
        )

    missing = tuple(
        field_name
        for field_name in PROMOTION_REQUIRED_FIELDS
        if not _nonempty_text(payload.get(field_name))
    )
    if missing:
        raise CharacterDraftProposalNeedsReview(missing)

    def optional_text(field_name: str) -> str | None:
        value = payload.get(field_name)
        if value is None:
            return None
        if not isinstance(value, str):
            raise CharacterDraftProposalError("PROPOSAL_REVIEW_TYPE_INVALID", field_name)
        return value.strip() or None

    def strings(field_name: str) -> list[str]:
        value = payload.get(field_name, [])
        if not isinstance(value, (list, tuple)) or not all(
            isinstance(item, str) and item.strip() for item in value
        ):
            raise CharacterDraftProposalError("PROPOSAL_REVIEW_TYPE_INVALID", field_name)
        return [item.strip() for item in value]

    relationship_ideas = strings("relationship_ideas")
    visual_direction = optional_text("visual_direction")
    unmapped_fields = payload.get("unmapped_fields", {})
    if not isinstance(unmapped_fields, Mapping):
        raise CharacterDraftProposalError("PROPOSAL_REVIEW_TYPE_INVALID", "unmapped_fields")
    proposed_content = [
        f"关系构想（尚未建立正式角色关系）：{item}" for item in relationship_ideas
    ]
    if visual_direction:
        proposed_content.append(f"视觉方向构想（待人工审核）：{visual_direction}")
    for field_name, value in sorted(unmapped_fields.items()):
        encoded = json.dumps(
            _plain_json(_freeze_json_value(value)),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        proposed_content.append(f"未映射模型字段（待人工审核）{field_name}：{encoded}")

    try:
        profile = CombatRoleProfile.from_mapping(payload.get("combat_role_profile", {}))
    except (TypeError, ValueError):
        raise CharacterDraftProposalError(
            "PROPOSAL_REVIEW_TYPE_INVALID", "combat_role_profile"
        ) from None

    legal_age_status = payload.get("legal_age_status", "unknown")
    if legal_age_status not in {"minor", "adult", "unknown"}:
        raise CharacterDraftProposalError(
            "PROPOSAL_REVIEW_ENUM_INVALID", "legal_age_status"
        )
    gender = optional_text("gender")
    faction_id = optional_text("faction_id")
    draft_id = payload.get("draft_id")
    if not isinstance(draft_id, str) or not re.fullmatch(
        r"draft_[A-Za-z0-9][A-Za-z0-9_.-]*", draft_id
    ):
        raise CharacterDraftProposalError("PROPOSAL_REVIEW_ID_INVALID", "draft_id")

    new_design_values = {
        "occupation": optional_text("occupation"),
        "social_role": optional_text("social_role"),
        "design_pitch": optional_text("design_pitch"),
        "personality": strings("personality"),
        "background": optional_text("background"),
        "story_hook": optional_text("story_hook"),
        "ability_concept": optional_text("ability_concept"),
        "knowledge_scope": optional_text("knowledge_scope"),
    }
    raw_weapon_design = payload.get("weapon_design")
    weapon_design: CharacterWeaponDesign | None = None
    if raw_weapon_design is not None:
        if not isinstance(raw_weapon_design, Mapping):
            raise CharacterDraftProposalError(
                "PROPOSAL_REVIEW_TYPE_INVALID", "weapon_design"
            )
        raw_status = raw_weapon_design.get("design_status", "UNREVIEWED")
        if raw_status != "UNREVIEWED":
            raise CharacterDraftProposalError(
                "PROPOSAL_REVIEW_STATUS_INVALID", "weapon_design.design_status"
            )
        try:
            weapon_design = CharacterWeaponDesign.from_provider_mapping(
                {field: raw_weapon_design.get(field) for field in WEAPON_DESIGN_CONTENT_FIELDS}
            )
        except (TypeError, ValueError):
            raise CharacterDraftProposalError(
                "PROPOSAL_REVIEW_TYPE_INVALID", "weapon_design"
            ) from None
        new_design_values["weapon_design"] = weapon_design.content_dict()
    new_design_elements = [
        f"new_design:{field_name}:"
        for field_name in _GOVERNED_CONTENT_FIELDS
        if new_design_values.get(field_name)
    ]
    draft_mapping = {
        "draft_id": draft_id,
        "status": "draft",
        "name": optional_text("name"),
        "canonical_character_id": None,
        "legal_age_status": legal_age_status,
        "gender": gender,
        "faction_id": faction_id,
        "occupation": new_design_values["occupation"] or "",
        "social_role": new_design_values["social_role"] or "",
        "combat_role_profile": profile.to_dict(),
        "weapon_design": weapon_design.to_dict() if weapon_design else None,
        "design_pitch": new_design_values["design_pitch"] or "",
        "personality": new_design_values["personality"],
        "background": new_design_values["background"] or "",
        "story_hook": new_design_values["story_hook"] or "",
        "relationships": [],
        "ability_concept": new_design_values["ability_concept"] or "",
        "knowledge_scope": new_design_values["knowledge_scope"] or "",
        "canon_basis": [],
        "new_design_elements": new_design_elements,
        "open_questions": [],
        "constraint_notes": [],
        "story_link": None,
        "proposed_new_content": proposed_content,
    }
    try:
        return CharacterDraft.from_mapping(draft_mapping)
    except (TypeError, ValueError) as error:
        raise CharacterDraftProposalError(
            "PROPOSAL_REVIEW_DRAFT_INVALID", "draft"
        ) from error


def _field_authority(
    finalization_input: CharacterFinalizationInputV1,
) -> tuple[dict[str, FieldAuthorizationState], dict[str, tuple[Any, ...]]]:
    raw_policy = finalization_input.semantic.get("field_authorization_policy")
    raw_fields = raw_policy.get("field_authorizations") if isinstance(raw_policy, Mapping) else None
    if not isinstance(raw_fields, Mapping):
        raise CharacterDraftProposalError("FROZEN_FIELD_AUTHORITY_INVALID", "field_authorization_policy")
    states: dict[str, FieldAuthorizationState] = {}
    exact_values: dict[str, tuple[Any, ...]] = {}
    for field_value in CharacterGenerationField:
        entry = raw_fields.get(field_value.value)
        if not isinstance(entry, Mapping) or entry.get("field") != field_value.value:
            raise CharacterDraftProposalError(
                "FROZEN_FIELD_AUTHORITY_INVALID",
                f"field_authorization_policy.{field_value.value}",
            )
        try:
            states[field_value.value] = FieldAuthorizationState(entry.get("state"))
        except ValueError:
            raise CharacterDraftProposalError(
                "FROZEN_FIELD_AUTHORITY_INVALID",
                f"field_authorization_policy.{field_value.value}.state",
            ) from None
        values = entry.get("allowed_exact_values", ())
        if not isinstance(values, (list, tuple)):
            raise CharacterDraftProposalError(
                "FROZEN_FIELD_AUTHORITY_INVALID",
                f"field_authorization_policy.{field_value.value}.allowed_exact_values",
            )
        exact_values[field_value.value] = tuple(values)
    return states, exact_values


_ARRAY_PROPOSAL_FIELDS = ("personality", "relationship_ideas")


def _unpack_overflow_list(
    field_name: str,
    items: list[Any],
    sibling_fields: frozenset[str],
    recovered: dict[str, Any],
    overflow_notes: dict[str, Any],
    normalized: list[str],
) -> list[Any]:
    """Losslessly extract sibling fields spilled inside an unclosed JSON array."""

    first_key_index = next(
        (
            index
            for index, item in enumerate(items)
            if isinstance(item, str) and item in sibling_fields and item != field_name
        ),
        None,
    )
    if first_key_index is None:
        return items

    leading = list(items[:first_key_index])
    trailing = list(items[first_key_index:])
    index = 0
    while index < len(trailing):
        token = trailing[index]
        if (
            isinstance(token, str)
            and token in sibling_fields
            and token != field_name
            and index + 1 < len(trailing)
        ):
            value = trailing[index + 1]
            index += 2
            if token in _ARRAY_PROPOSAL_FIELDS and isinstance(value, list):
                value = _unpack_overflow_list(
                    token,
                    value,
                    sibling_fields,
                    recovered,
                    overflow_notes,
                    normalized,
                )
            if token not in recovered or recovered[token] is None:
                recovered[token] = value
            else:
                overflow_notes[token] = value
            continue
        if isinstance(token, str) and token.strip():
            overflow_notes.setdefault(token.strip(), None)
        index += 1
    normalized.append(f"{field_name}:unpacked_overflow_fields")
    return leading


def _proposal_draft_id(finalization_input: CharacterFinalizationInputV1) -> str:
    seed = f"{finalization_input.request_id}:{finalization_input.spec_digest}".encode("utf-8")
    return f"draft_{hashlib.sha256(seed).hexdigest()[:20]}"


def _nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _freeze_json_mapping(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise TypeError("unmapped_fields must be a string-keyed mapping")
    frozen = {key: _freeze_json_value(item) for key, item in sorted(value.items())}
    encoded = json.dumps(
        _plain_json(frozen),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    if len(encoded) > _MAX_UNMAPPED_BYTES:
        raise CharacterDraftProposalError("UNMAPPED_CONTENT_LIMIT", "unmapped_fields")
    return MappingProxyType(frozen)


def _freeze_json_value(value: Any, *, depth: int = 0) -> Any:
    if depth > _MAX_UNMAPPED_DEPTH:
        raise CharacterDraftProposalError("UNMAPPED_CONTENT_LIMIT", "unmapped_fields")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CharacterDraftProposalError("UNMAPPED_CONTENT_INVALID", "unmapped_fields")
        return value
    if isinstance(value, Mapping):
        if len(value) > _MAX_UNMAPPED_ITEMS or not all(isinstance(key, str) for key in value):
            raise CharacterDraftProposalError("UNMAPPED_CONTENT_LIMIT", "unmapped_fields")
        return MappingProxyType(
            {key: _freeze_json_value(value[key], depth=depth + 1) for key in sorted(value)}
        )
    if isinstance(value, (list, tuple)):
        if len(value) > _MAX_UNMAPPED_ITEMS:
            raise CharacterDraftProposalError("UNMAPPED_CONTENT_LIMIT", "unmapped_fields")
        return tuple(_freeze_json_value(item, depth=depth + 1) for item in value)
    raise CharacterDraftProposalError("UNMAPPED_CONTENT_INVALID", "unmapped_fields")


def _plain_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_json(item) for item in value]
    return value


def _thaw_json(value: Any) -> Any:
    return _plain_json(value)


__all__ = [
    "CHARACTER_DRAFT_PROPOSAL_V1",
    "CHARACTER_DRAFT_PROPOSAL_V1_PROVIDER_FIELDS",
    "CHARACTER_DRAFT_PROPOSAL_V1_SCHEMA",
    "CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT",
    "PROMOTION_REQUIRED_FIELDS",
    "CharacterDraftProposalError",
    "CharacterDraftProposalNeedsReview",
    "CharacterDraftProposalV1",
    "ProposalCanonStatus",
    "ProposalFieldIssue",
    "ProposalGenerationStatus",
    "ProposalReviewStatus",
    "build_character_draft_from_review",
]
