from knowledge import KnowledgeResolver
from knowledge.errors import UnknownCharacterError, UnknownLoreError
from knowledge.loader import load_canon


def test_canonical_public_lore_is_accessible_without_faction():
    assert KnowledgeResolver().resolve("char_launch_002", "lore_018").reason_code == "public_lore"


def test_canonical_faction_does_not_grant_secret_access():
    result = KnowledgeResolver().resolve("char_launch_006", "lore_secret_002")
    assert result.decision == "deny"
    assert result.reason_code == "default_deny"


def test_canonical_public_safety_member_needs_context_for_restricted_lore():
    result = KnowledgeResolver().resolve("char_launch_007", "lore_027")
    assert result.decision == "deny"
    assert result.reason_code == "default_deny"


def test_canonical_minor_boundary_is_policy_denial_not_age_rule():
    result = KnowledgeResolver().resolve("char_launch_002", "lore_secret_001")
    assert result.decision == "deny"
    assert result.reason_code == "default_deny"
    assert "minor" not in result.reason.lower()


def test_invalid_query_is_not_disguised_as_deny():
    resolver = KnowledgeResolver()
    try:
        resolver.resolve("missing", "lore_001")
    except UnknownCharacterError:
        pass
    else:
        raise AssertionError("expected UnknownCharacterError")
    try:
        resolver.resolve("char_launch_001", "missing")
    except UnknownLoreError:
        pass
    else:
        raise AssertionError("expected UnknownLoreError")


def test_mujian_lore_requires_its_specific_role_or_explicit_grant():
    data = load_canon()

    def character(character_id, *, faction_id, division_ids=(), roles=(), explicit_grants=()):
        return {
            "id": character_id,
            "identity": {
                "faction_id": faction_id,
                "division_ids": list(division_ids),
                "roles": list(roles),
                "responsibilities": [],
                "assignments": [],
                "explicit_grants": list(explicit_grants),
            },
        }

    resolver = KnowledgeResolver(
        characters_data=[
            character(
                "ordinary_niqiao_employee",
                faction_id="faction_004",
                division_ids=("division_033",),
            ),
            character(
                "mujian_core_member",
                faction_id="faction_004",
                roles=("mujian_core_member",),
            ),
            character(
                "mujian_collaborator",
                faction_id="faction_004",
                roles=("mujian_professional_collaborator",),
            ),
            character(
                "explicit_external_partner",
                faction_id=None,
                explicit_grants=("mujian_external_partner_brief",),
            ),
        ],
        lore_data=data["lore"],
        knowledge_rules_data=data["knowledge_rules"],
        factions_data=data["factions"],
    )

    assert resolver.resolve("ordinary_niqiao_employee", "lore_039").decision == "allow"
    for lore_id in ("lore_040", "lore_041", "lore_042", "lore_043"):
        assert resolver.resolve("ordinary_niqiao_employee", lore_id).decision == "deny"

    for lore_id in ("lore_040", "lore_041", "lore_042", "lore_043"):
        assert resolver.resolve("mujian_core_member", lore_id).decision == "allow"

    for character_id in ("mujian_collaborator", "explicit_external_partner"):
        assert resolver.resolve(character_id, "lore_043").decision == "allow"
        for lore_id in ("lore_040", "lore_041", "lore_042"):
            assert resolver.resolve(character_id, lore_id).decision == "deny"
