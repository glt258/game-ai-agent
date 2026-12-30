"""Independent contracts for Combat generation failure diagnostics."""

from web.services.combat_generation_diagnostics import (
    _generation_failure_category,
    _generation_failure_issues,
    _generation_failure_stage_label,
)


def test_failure_issue_projection_deduplicates_and_rejects_untrusted_paths() -> None:
    values = [
        {
            "field_path": "skills.r.actions[0].condition_state.id",
            "rule_code": "UNKNOWN_STATE",
            "error_type": "missing",
            "expected_type": "state reference",
        },
        {
            "field_path": "skills.r.actions[0].condition_state.id",
            "rule_code": "UNKNOWN_STATE",
            "error_type": "missing",
        },
        {"field_path": "../../private", "rule_code": "UNKNOWN_STATE"},
        {"field_path": "skills.r.actions[0].bad/path", "rule_code": "bad code"},
    ]

    issues = _generation_failure_issues(values, source="INITIAL_RESPONSE")

    assert len(issues) == 1
    assert issues[0]["field_path"] == "skills.r.actions[0].condition_state.id"
    assert issues[0]["label"] == "R 技能 · 第 1 个动作 · 状态前置"
    assert issues[0]["rule_code"] == "UNKNOWN_STATE"
    assert "没有可验证的创建来源" in issues[0]["reason"]
    assert issues[0]["expected_type"] == "state reference"
    assert values[0]["field_path"] == "skills.r.actions[0].condition_state.id"


def test_failure_category_uses_bounded_mechanic_and_provider_codes() -> None:
    mechanism_category = _generation_failure_category(
        {"code": "COMBAT_SKILLKIT_SKILL_IR_INVALID", "reason_code": "UNKNOWN"},
        {},
        stage="skill_mechanics",
        field_errors=[{"rule_code": "STATE_CREATION_PATH_REQUIRED"}],
    )
    provider_category = _generation_failure_category(
        {"code": "COMBAT_SKILLKIT_PROVIDER_FAILED", "reason_code": "PROVIDER_TIMEOUT"},
        {},
        stage="skill_mechanics",
        field_errors=[],
    )

    assert mechanism_category == "MECHANISM_CONTRACT_INVALID"
    assert provider_category == "PROVIDER_TIMEOUT"
    assert _generation_failure_category(
        {"code": "COMBAT_SKILLKIT_AI_FAILED", "reason_code": "UNKNOWN"},
        {"failure_category": "provider"}, stage="skill_mechanics", field_errors=[],
    ) == "PROVIDER_REQUEST_FAILED"


def test_unknown_failure_stages_use_a_fixed_safe_label() -> None:
    assert _generation_failure_stage_label("skill_mechanics") == "完整技能机制生成（Stage B）"
    assert _generation_failure_stage_label("untrusted-stage-text") == "生成阶段"
    assert _generation_failure_stage_label(None) == "生成阶段"
