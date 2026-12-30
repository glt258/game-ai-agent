"""Keep the Studio guide projection aligned with its read-only input contracts."""

from web.services import combat_design_guide


class FakeCatalog:
    schema_version = "along-street-combat-design/1.0.0"

    def list_records(self, *, category: str, limit: int) -> list[dict[str, object]]:
        records = {
            "attribute": [{
                "id": "kinetic",
                "name": "动能",
                "design_status": "CONFIRMED_DESIGN",
                "confirmed_scope": "name_and_stable_id",
                "mechanic_status": "EXPERIMENTAL_FIXTURE",
                "mechanic_scope": "机制未正式确认。",
            }],
            "archetype": [{
                "id": "assault",
                "name": "强袭",
                "design_status": "CONFIRMED_DESIGN",
                "confirmed_scope": "taxonomy_name_and_stable_id",
                "core_mechanics_proposal_v1": {
                    "status": "DESIGN_PROPOSAL",
                    "review_status": "PENDING_HUMAN_REVIEW",
                    "core_action_verbs": ["连续"],
                    "player_pursuit": "维持进攻节奏。",
                    "basic_mechanic": {"name": "攻势连段", "definition": "推进攻击连段。"},
                    "complete_loop": "提案循环。",
                    "design_limits": ["具体数值待定。"],
                },
                "core_mechanics_proposal_v1_1": {
                    "status": "DESIGN_PROPOSAL",
                    "review_status": "PENDING_HUMAN_REVIEW",
                },
            }],
            "reaction": [],
            "reaction_experiment": [
                {
                    "id": "kinetic-sonic",
                    "name": "震裂",
                    "elements": ["kinetic", "sonic"],
                    "design_status": "EXPERIMENTAL_FIXTURE",
                    "concept_status": "USER_PROVIDED_EXPERIMENT_CONCEPT",
                    "prototype_summary": "额外失衡",
                },
                {
                    "id": "generic-electromagnetic-heat",
                    "name": "通用联动",
                    "elements": ["electromagnetic", "heat"],
                    "design_status": "EXPERIMENTAL_FIXTURE",
                    "concept_status": "SHARED_GENERIC_EXPERIMENTAL_ASSIGNMENT",
                    "prototype_summary": "无独立设计。",
                },
            ],
        }
        return records[category][:limit]


PROPOSAL_DOCUMENT = """\
> 设计状态：DESIGN_PROPOSAL
> 实验状态：EXPERIMENTAL_FIXTURE
> 审批状态：PENDING_HUMAN_REVIEW

## 4. 六种候选反应规则

只有以下六种异属性组合有候选反应。两种有效附着都存在。

| ID / 名称 | 设计方向 | 消费 | 候选实际效果 | 边界 |
| --- | --- | --- | --- | --- |
| kinetic-sonic 震裂 | 额外削韧 | 消费两种附着。 | 增加候选失衡进程。 | 仅主目标；数值待定。 |

## 5. 其他规则
"""


def test_guide_keeps_confirmed_names_separate_from_proposals(monkeypatch) -> None:
    monkeypatch.setattr(combat_design_guide, "_load_public_catalog", lambda: FakeCatalog())
    monkeypatch.setattr(
        combat_design_guide,
        "_read_reaction_proposal_document",
        lambda: PROPOSAL_DOCUMENT,
    )

    guide = combat_design_guide.read_combat_design_guide()

    assert guide["attributes"][0]["design_status"] == "CONFIRMED_DESIGN"
    assert guide["professions"][0]["design_status"] == "CONFIRMED_DESIGN"
    assert guide["professions"][0]["proposal_review_status"] == "PENDING_HUMAN_REVIEW"
    assert guide["reaction_summary"]["confirmed_rule_count"] == 0
    assert guide["reaction_summary"]["formal_numeric_status"] == "待定"
    assert guide["reaction_summary"]["approval_status"] == "PENDING_HUMAN_REVIEW"
    assert guide["reactions"][0]["proposal"]["name"] == "震裂"
    assert guide["reactions"][1]["proposal"] is None
