import type {ModelInvocation} from "../../lib/api/types";

export type CharacterV2StageId =
  | "concept_search"
  | "concept_selector"
  | "planner"
  | "generator";

export const CHARACTER_V2_STAGES: ReadonlyArray<{
  id: CharacterV2StageId;
  label: string;
}> = [
  {id: "concept_search", label: "Concept Search（角色构思）"},
  {id: "concept_selector", label: "Concept Selector（方向筛选）"},
  {id: "planner", label: "Planner（角色规划）"},
  {id: "generator", label: "Generator（正文生成）"},
];

export function stageIdForInvocation(
  invocation: Pick<ModelInvocation, "purpose" | "response_contract">,
): CharacterV2StageId | null {
  const purpose = invocation.purpose ?? "";
  const contract = invocation.response_contract ?? "";
  if (contract === "character_concept_search" || purpose === "character_concept_search_v2") {
    return "concept_search";
  }
  if (contract === "character_concept_selection" || purpose === "character_concept_selection_v2") {
    return "concept_selector";
  }
  if (contract === "character_planner_proposal" || purpose === "character_planner_v1") {
    return "planner";
  }
  if (
    contract === "character_draft_proposal_v1"
    || contract === "character_draft"
    || contract === "character_draft_recovery"
    || purpose === "generation"
    || purpose === "structural_recovery"
  ) {
    return "generator";
  }
  return null;
}

export function stageLabelForInvocation(
  invocation: Pick<ModelInvocation, "purpose" | "response_contract">,
): string {
  const stageId = stageIdForInvocation(invocation);
  if (!stageId) return invocation.purpose || "其他调用";
  return CHARACTER_V2_STAGES.find((stage) => stage.id === stageId)?.label ?? stageId;
}

export interface CharacterV2StageInvocationSummary {
  stage: CharacterV2StageId;
  label: string;
  routeLabels: string[];
  called: boolean;
}

export function summarizeCharacterV2StageInvocations(
  invocations: readonly ModelInvocation[],
): CharacterV2StageInvocationSummary[] {
  return CHARACTER_V2_STAGES.map((stage) => {
    const matched = invocations.filter(
      (invocation) => stageIdForInvocation(invocation) === stage.id,
    );
    const routeLabels = Array.from(
      new Set(matched.map((invocation) => `${invocation.provider} / ${invocation.model}`)),
    );
    return {
      stage: stage.id,
      label: stage.label,
      routeLabels,
      called: matched.length > 0,
    };
  });
}
