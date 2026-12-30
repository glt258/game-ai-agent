"""JSON repair preview and authoring completeness contracts."""

from __future__ import annotations

import pytest

from web.services.combat_designer import _authoring_skill_is_complete, _json_diff


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ({}, {"v": None}, {"field_path": "v", "after": None}),
        ({"v": None}, {}, {"field_path": "v", "before": None}),
        ({"v": 0}, {}, {"field_path": "v", "before": 0}),
        ([], [None], {"field_path": "[0]", "after": None}),
        ([None], [], {"field_path": "[0]", "before": None}),
        (True, 1, {"field_path": "$", "before": True, "after": 1}),
        (0, False, {"field_path": "$", "before": 0, "after": False}),
    ],
)
def test_diff_preserves_missing_null_and_boolean_types(before, after, expected):
    [change] = _json_diff(before, after)
    assert change == expected
    # Python equality alone would accept a bool silently converted to 0/1.
    for side in ("before", "after"):
        if side in expected:
            assert type(change[side]) is type(expected[side])


def test_nested_diff_preserves_numeric_equality_order_and_preview_limits():
    before = {"rows": [{"a": 1, "b": None}, False], "tail": ""}
    after = {"rows": [{"a": 1.0}, 0, None], "tail": "x" * 600}
    expected = [
        {"field_path": "rows[0].b", "before": None},
        {"field_path": "rows[1]", "before": False, "after": 0},
        {"field_path": "rows[2]", "after": None},
        {"field_path": "tail", "before": "", "after": "x" * 512},
    ]
    assert _json_diff(before, after) == expected
    assert _json_diff(before, after, maximum_entries=2) == expected[:2]
    assert _json_diff(after, after) == []


@pytest.mark.parametrize(
    ("change", "complete"),
    [
        ({}, True),
        ({"name": " "}, False),
        ({"trigger": None}, False),
        ({"description": 1}, False),
        ({"actions": "attack"}, False),
        ({"actions": []}, False),
        ({"actions": [None, "  "]}, False),
        ({"actions": [None, " ", "attack"]}, True),
    ],
)
def test_authoring_skill_requires_text_and_one_action(change, complete):
    skill = {"name": "A", "description": "B", "trigger": "C", "actions": ["D"]}
    assert _authoring_skill_is_complete({**skill, **change}) is complete
    assert not _authoring_skill_is_complete(None)
