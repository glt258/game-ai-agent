from types import SimpleNamespace

from src.web.services.combat_skill_references import (
    typed_skill_reference_actions,
    typed_skill_references,
)


class _Action:
    def __init__(self, kind: str, reference_id: str | None = None, condition_state_id: str | None = None):
        self.kind = kind
        self.reference_id = reference_id
        self.condition_state_id = condition_state_id

    def model_dump(self, *, mode: str) -> dict[str, str | None]:
        assert mode == "json"
        return {
            "kind": self.kind,
            "reference_id": self.reference_id,
            "condition_state_id": self.condition_state_id,
        }


def test_typed_reference_index_tracks_resources_states_and_damage_conditions() -> None:
    skill = SimpleNamespace(
        typed_mechanic=SimpleNamespace(
            actions=[
                _Action("resource_gain", reference_id="momentum"),
                _Action("damage", condition_state_id="marked"),
                _Action("damage"),
            ],
            modes=[SimpleNamespace(
                name="overdrive",
                actions=[
                    _Action("resource_spend", reference_id="momentum"),
                    _Action("state_apply", reference_id="marked"),
                ],
            )],
        ),
    )

    rows = typed_skill_reference_actions(skill, skill_slot="q")

    assert [(row["namespace"], row["reference_id"], row["relationship"]) for row in rows] == [
        ("resource", "momentum", "producer"),
        ("state", "marked", "condition"),
        ("resource", "momentum", "consumer"),
        ("state", "marked", "producer"),
    ]
    assert [row["field_path"] for row in rows] == [
        "skills.q.actions[0]",
        "skills.q.actions[1]",
        "skills.q.modes[0].actions[0]",
        "skills.q.modes[0].actions[1]",
    ]
    assert typed_skill_references(skill) == {("resource", "momentum"), ("state", "marked")}


def test_typed_reference_index_ignores_plain_text_and_empty_mechanics() -> None:
    assert typed_skill_reference_actions(SimpleNamespace(typed_mechanic=None)) == []
    assert typed_skill_references(SimpleNamespace(typed_mechanic=None)) == set()
