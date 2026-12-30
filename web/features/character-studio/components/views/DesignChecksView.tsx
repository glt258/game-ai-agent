import type {CharacterGenerationResponse} from "../../../../lib/api/types";
import type {EditableDraftField} from "../../studio-state";
import {validationTarget} from "../../studio-state";
import {projectCharacterPlanner, type CharacterPlannerProjection} from "../../character-planner-view";

function CheckCard({title, status}: {title: string; status: string}) {
  const passed = status === "通过";
  return <div className={`planner-check-card ${passed ? "passed" : status === "未通过" ? "failed" : "unavailable"}`}><span>{title}</span><strong>{status}</strong></div>;
}

export function DesignChecksView({result, affiliationName, onOpenField}: {
  result: CharacterGenerationResponse;
  affiliationName: string | null;
  onOpenField: (field: EditableDraftField) => void;
}) {
  const view: CharacterPlannerProjection = projectCharacterPlanner(result, affiliationName);
  const findings = result.validators.filter((validator) => validator.status === "failed" || validator.status === "warning");
  return (
    <div className="stack" data-testid="character-design-checks">
      <div className={`planner-check-banner ${view.evaluationStatus === "通过" ? "passed" : view.evaluationStatus === "未通过" ? "failed" : "unavailable"}`}>
        <strong>{view.evaluationStatus === "通过" ? "设计检查通过" : view.evaluationStatus === "未通过" ? "设计检查未通过" : "设计检查未提供"}</strong>
        <span>此处忠实展示角色评估器返回的结果，不在前端新增判断。</span>
      </div>
      <p role="note">这份结果只说明生成时的检查情况，不会自动修改、保存或确认角色方案。可定位到可编辑字段的问题会提供直接入口；没有安全编辑位置的问题会明确标出。</p>
      <div className="planner-check-grid">
        <CheckCard title="设计检查" status={view.evaluationStatus} />
        <CheckCard title="世界观检查" status={view.canonStatus} />
        <CheckCard title="自动修正" status={view.repairStatus} />
      </div>
      {findings.length > 0 ? <div className="stack" aria-label="设计检查问题">{findings.map((validator, index) => {
        const finding = view.findings[index];
        const target = validationTarget(validator);
        return <div className="finding-card" key={`${validator.code}-${validator.field_path ?? validator.name}`}>
          <strong>{validator.status === "failed" ? "需要处理" : "建议确认"} · {finding?.title ?? "设计检查发现"}</strong>
          <span>{validator.message}</span>
          <p>检查不会自动修改方案。保存草稿与世界观更新由独立操作控制。</p>
          {target.field
            ? <button className="button-secondary" type="button" onClick={() => onOpenField(target.field!)}>前往修改 · {fieldLabel(target.field)}</button>
            : <p role="note">当前没有安全的字段级编辑入口；相关区域：{sectionLabel(target.section)}。请在角色方案中人工检查，不会跳转到无关内容。</p>}
          <details><summary>技术详情</summary><dl>
            <dt>技术代码</dt><dd>{validator.code ?? "未提供"}</dd>
            <dt>原始字段路径</dt><dd>{validator.field_path ?? "未记录"}</dd>
            <dt>原始检查证据</dt><dd>{validator.message}</dd>
          </dl><pre>{JSON.stringify(validator, null, 2)}</pre></details>
        </div>;
      })}</div> : <div className="field-card"><p className="field-value">没有返回需要处理的设计问题。</p></div>}
    </div>
  );
}

function fieldLabel(field: EditableDraftField): string {
  const labels: Record<EditableDraftField, string> = {
    name: "姓名",
    occupation: "职业",
    social_role: "社会身份",
    faction_id: "所属组织编号",
    gender: "性别",
    legal_age_status: "法律成年状态",
    design_pitch: "角色定位",
    personality: "性格关键词",
    background: "背景经历",
    story_hook: "剧情钩子",
    ability_concept: "能力构想",
    knowledge_scope: "知识范围",
  };
  return labels[field];
}

function sectionLabel(section: string): string {
  switch (section) {
    case "identity": return "身份与定位";
    case "personality": return "性格";
    case "narrative": return "背景与能力";
    case "combat": return "战斗设计";
    case "canon": return "世界观依据";
    case "evaluation": return "设计检查";
    case "request": return "角色设计需求";
    default: return "角色方案";
  }
}
