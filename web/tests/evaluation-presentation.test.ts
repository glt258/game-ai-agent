import assert from "node:assert/strict";
import test from "node:test";

import {evaluationEditTarget, mechanismStatusLabel, presentEvaluationFinding} from "../features/combat-designer/evaluation-presentation";

test("explains missing mechanism evidence as a verification task, not a design defect", () => {
  const presented = presentEvaluationFinding({
    code: "MECHANISM_VERIFICATION_REQUIRED",
    field_path: "mechanic_program",
    blocking: true,
    approval_only: true,
    message: "internal fallback",
    suggestion: "internal fallback",
  });

  assert.equal(presented.category, "验证证据");
  assert.match(presented.title, /还没有通过当前场景验证/);
  assert.match(presented.explanation, /不表示技能设计一定错误/);
  assert.match(presented.action, /配队推演/);
  assert.equal(mechanismStatusLabel("STRUCTURAL_ONLY"), "结构可检查，尚无完整推演证据");
});

test("describes capability gaps without treating them as user design errors", () => {
  const presented = presentEvaluationFinding({
    code: "MECHANIC_CAPABILITY_GAP",
    field_path: "mechanic_program.rules[0]",
    blocking: true,
    message: "internal capability gap",
    suggestion: "internal suggestion",
  });

  assert.equal(presented.category, "能力限制");
  assert.match(presented.explanation, /不一定是用户设计错误/);
  assert.match(presented.impact, /不能作为机制已验证的证据/);
});

test("maps diagnostic paths to existing exact editable controls", () => {
  assert.deepEqual(evaluationEditTarget("skills.r.cooldown_seconds"), {
    label: "R 技能 · 冷却时间",
    panel: "skills",
    slot: "r",
    diagnosticPath: "skills.r.cooldown_seconds",
  });
  assert.deepEqual(evaluationEditTarget("skills.r"), {
    label: "R 技能 · 状态",
    panel: "skills",
    slot: "r",
    diagnosticPath: "skills.r.status",
  });
  assert.deepEqual(evaluationEditTarget("constellations.C2.effect"), {
    label: "C2 命座 · 效果说明",
    panel: "growth",
    diagnosticPath: "constellations.C2.effect",
  });
  assert.equal(evaluationEditTarget("mechanic_program.rules[0]"), null);
  assert.equal(evaluationEditTarget("constellations.C3.progression_modifiers"), null);
});

test("explains a schema failure as data format, not as a creative quality problem", () => {
  const finding = {
    code: "COMBAT_SKILLKIT_SKILL_IR_INVALID",
    field_path: "skills.e.actions[0]",
    blocking: true,
    message: "STAGE_RESPONSE_SCHEMA_INVALID: expected object at skills.e.actions[0]",
    suggestion: "fix the IR field",
  };
  const presented = presentEvaluationFinding(finding);

  assert.equal(presented.category, "数据格式");
  assert.match(presented.title, /数据格式校验未通过/);
  assert.match(presented.explanation, /不代表玩法创意质量有问题/);
  assert.doesNotMatch(presented.title, /已通过|验证通过/);
  // Presentation never replaces the source evidence.
  assert.equal(finding.code, "COMBAT_SKILLKIT_SKILL_IR_INVALID");
  assert.equal(finding.field_path, "skills.e.actions[0]");
  assert.equal(finding.blocking, true);
});

test("uses planner language for common field checks while preserving blocking severity", () => {
  const finding = {
    code: "RESOURCE_CAP_MISSING",
    field_path: "resources[0].cap",
    blocking: false,
    message: "可累积资源未声明上限。",
    suggestion: "提供容量上限，或明确写出不可累积。",
  };
  const presented = presentEvaluationFinding(finding);

  assert.equal(presented.title, "可累积资源没有设置上限");
  assert.equal(presented.category, "建议确认");
  assert.equal(finding.blocking, false);

  const blocking = presentEvaluationFinding({
    code: "RESOURCE_AMOUNT_INVALID",
    field_path: "resources[0].amount",
    blocking: true,
    message: "资源收支必须是非负数值。",
    suggestion: "填写合法金额。",
  });
  assert.equal(blocking.category, "设计问题");
});

test("keeps runtime capability limits separate from schema failures", () => {
  const capability = presentEvaluationFinding({
    code: "MECHANIC_CAPABILITY_GAP",
    field_path: "mechanic_program.rules[0]",
    blocking: true,
    message: "机制覆盖存在缺口：gap-unmodeled。",
    suggestion: "补全规则映射后重新推演。",
  });
  const schema = presentEvaluationFinding({
    code: "SCHEMA_VALIDATION_FAILED",
    field_path: "skills.q",
    blocking: true,
    message: "schema validation failed",
    suggestion: "fix schema",
  });

  assert.equal(capability.category, "能力限制");
  assert.match(capability.explanation, /不一定是用户设计错误/);
  assert.equal(schema.category, "数据格式");
  assert.notEqual(capability.category, schema.category);
});

test("unknown diagnostics fall back safely without inventing a cause or a pass", () => {
  const presented = presentEvaluationFinding({
    code: "NEW_UNCLASSIFIED_DIAGNOSTIC",
    field_path: "mystery_blob[0].secret_part",
    blocking: true,
    message: "internal parser rejected pointer /mystery_blob/0",
    suggestion: "inspect raw IR",
  });

  assert.equal(presented.category, "诊断信息");
  assert.equal(presented.title, "这项检查没有通过");
  assert.match(presented.explanation, /没有提供足够信息/);
  assert.doesNotMatch(presented.explanation, /internal parser|raw IR/);
  assert.doesNotMatch(presented.title, /已通过|验证通过/);
});

test("explains a revision conflict without implying the old edit was accepted", () => {
  const presented = presentEvaluationFinding({
    code: "COMBAT_SKILLKIT_CONFLICT",
    field_path: "skills.e",
    blocking: true,
    message: "revision conflict",
    suggestion: "reload draft",
  });

  assert.equal(presented.title, "当前作品已被其他修改更新");
  assert.equal(presented.category, "建议确认");
  assert.match(presented.explanation, /没有覆盖新内容/);
});

test("an unknown mechanism status is never displayed as verified", () => {
  assert.equal(mechanismStatusLabel("UNKNOWN"), "状态未知，不能视为通过");
  assert.equal(mechanismStatusLabel(undefined), "状态未知，不能视为通过");
  assert.equal(mechanismStatusLabel("MECHANISM_VERIFIED"), "已在声明场景中观察到预期行为");
});
