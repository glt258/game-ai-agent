"""Strict, non-applicable presentation proposals for one Design-first source."""

from __future__ import annotations

import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

COMBAT_DESIGN_FIRST_AESTHETIC_V1 = "combat_design_first_aesthetic_v1"

_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
_Image = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
_Slot = Literal["passive", "basic_attack", "e", "q", "support", "r"]


class AestheticTermProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_term: _Name
    display_name: _Name


class AestheticRouteProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    route_name: _Name
    imagery: list[_Name] = Field(min_length=4, max_length=6)
    visual_note: _Image
    skill_names: dict[_Slot, _Name]
    terms: list[AestheticTermProposal] = Field(max_length=16)


class CombatDesignFirstAestheticProposalV1(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["combat_design_first_aesthetic_v1"]
    routes: list[AestheticRouteProposal] = Field(min_length=2, max_length=3)

    def validate_source(
        self, *, markdown: str, slots: tuple[str, ...], term_targets: tuple[str, ...] | None,
    ) -> None:
        """Check complete coverage and exact anchors without rewriting source text."""
        def normalized(value: str) -> str:
            return "".join(unicodedata.normalize("NFKC", value).casefold().split())

        def unique(values: list[str]) -> bool:
            return len({normalized(value) for value in values}) == len(values)

        if not unique([route.route_name for route in self.routes]):
            raise ValueError("aesthetic routes must have distinct names")

        expected_terms = set(term_targets) if term_targets is not None else {
            item.source_term for item in self.routes[0].terms
        }
        if any(term not in markdown for term in expected_terms):
            raise ValueError("term anchors must appear in the source Markdown")

        for route in self.routes:
            if set(route.skill_names) != set(slots):
                raise ValueError("each route must name exactly the source skill slots")
            if (
                not unique(route.imagery)
                or not unique(list(route.skill_names.values()))
                or not unique([item.display_name for item in route.terms])
            ):
                raise ValueError("imagery and display names must be distinct within their groups")
            if len(route.terms) != len(expected_terms) or {item.source_term for item in route.terms} != expected_terms:
                raise ValueError("all routes must cover the same source terms exactly once")
            if any(normalized(item.display_name) == normalized(item.source_term) for item in route.terms):
                raise ValueError("term proposals must provide a replacement name")

        signatures = {
            (
                tuple(normalized(route.skill_names[slot]) for slot in slots),
                tuple(sorted((item.source_term, normalized(item.display_name)) for item in route.terms)),
            )
            for route in self.routes
        }
        if len(signatures) != len(self.routes):
            raise ValueError("aesthetic routes must differ in their proposed names")
