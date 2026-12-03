"""Pure indexing for typed Resource and State references in combat mechanics.

The returned paths are evidence for review and dependency checks; they do not
infer behavior from prose or mutate a skill.
"""

from typing import Any


def typed_skill_reference_actions(
    skill: Any,
    *,
    skill_slot: str | None = None,
) -> list[dict[str, Any]]:
    """Index typed Resource/State reads and writes with their exact action paths."""
    mechanic = getattr(skill, "typed_mechanic", None)
    if mechanic is None:
        return []
    rows: list[dict[str, Any]] = []
    groups = [(None, None, mechanic.actions)]
    groups.extend(
        (mode_index, mode.name, mode.actions)
        for mode_index, mode in enumerate(mechanic.modes)
    )
    for mode_index, mode_name, actions in groups:
        for action_index, action in enumerate(actions):
            namespace = None
            reference_id = getattr(action, "reference_id", None)
            relationship = None
            if action.kind in {"resource_gain", "resource_spend"}:
                namespace = "resource"
                relationship = "producer" if action.kind == "resource_gain" else "consumer"
            elif action.kind in {"state_apply", "state_consume", "state_clear"}:
                namespace = "state"
                relationship = "producer" if action.kind == "state_apply" else "consumer"
            elif action.kind == "damage":
                namespace = "state"
                reference_id = getattr(action, "condition_state_id", None)
                relationship = "condition" if reference_id else None
            if namespace is None or not isinstance(reference_id, str):
                continue
            field_prefix = f"skills.{skill_slot}." if skill_slot else ""
            field_path = (
                f"{field_prefix}actions[{action_index}]"
                if mode_index is None
                else f"{field_prefix}modes[{mode_index}].actions[{action_index}]"
            )
            rows.append({
                "namespace": namespace,
                "reference_id": reference_id,
                "mode_name": mode_name,
                "action_index": action_index,
                "field_path": field_path,
                "kind": action.kind,
                "relationship": relationship,
                "action": action.model_dump(mode="json"),
            })
    return rows

def typed_skill_references(skill: Any) -> set[tuple[str, str]]:
    """Return typed references, including State conditions read by Damage."""
    references = set()
    for row in typed_skill_reference_actions(skill):
        references.add((row["namespace"], row["reference_id"]))
    return references
