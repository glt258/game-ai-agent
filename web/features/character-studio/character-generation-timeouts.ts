import type {
  GenerationTimeoutMode,
  GenerationTimeoutStageKey,
} from "../../lib/api/types";

export const CHARACTER_TIMEOUT_STAGES: Array<{
  key: GenerationTimeoutStageKey;
  label: string;
}> = [
  {key: "concept_search", label: "角色构思"},
  {key: "concept_selector", label: "方向筛选"},
  {key: "planner", label: "角色规划"},
  {key: "generator", label: "正文生成"},
];

export const DEFAULT_STAGE_TIMEOUT_SECONDS = {
  concept_search: 180,
  concept_selector: 180,
  planner: 180,
  generator: 180,
} as const satisfies Record<GenerationTimeoutStageKey, number>;

export const DEFAULT_CUSTOM_TOTAL_TIMEOUT_SECONDS = 600;

export interface GenerationTimeoutInput {
  mode: GenerationTimeoutMode;
  stageSeconds: Partial<Record<GenerationTimeoutStageKey, string | number | null>>;
  totalSeconds: string | number | null;
}

export interface ParsedGenerationTimeout {
  mode: GenerationTimeoutMode;
  stageSeconds: Record<GenerationTimeoutStageKey, number>;
  totalSeconds: number | null;
}

function parseInteger(value: string | number | null | undefined): number | null {
  if (typeof value === "number") {
    return Number.isInteger(value) ? value : null;
  }
  if (typeof value !== "string" || !value.trim()) return null;
  if (!/^\d+$/.test(value.trim())) return null;
  return Number(value);
}

export function validateGenerationTimeout(
  input: GenerationTimeoutInput,
): {error: string | null; parsed: ParsedGenerationTimeout | null} {
  if (input.mode !== "default" && input.mode !== "custom") {
    return {
      error: "等待时间策略必须是“使用默认策略”或“自定义”。",
      parsed: null,
    };
  }
  if (input.mode === "default") {
    return {
      error: null,
      parsed: {
        mode: "default",
        stageSeconds: {...DEFAULT_STAGE_TIMEOUT_SECONDS},
        totalSeconds: null,
      },
    };
  }
  const stageSeconds = {} as Record<GenerationTimeoutStageKey, number>;
  for (const stage of CHARACTER_TIMEOUT_STAGES) {
    const value = parseInteger(input.stageSeconds[stage.key]);
    if (value === null || value < 1 || value > 300) {
      return {
        error: `${stage.label}等待上限必须是 1 到 300 之间的整数秒。`,
        parsed: null,
      };
    }
    stageSeconds[stage.key] = value;
  }
  const total = parseInteger(input.totalSeconds);
  if (total === null || total < 1 || total > 600) {
    return {
      error: "整轮任务等待上限必须是 1 到 600 之间的整数秒。",
      parsed: null,
    };
  }
  return {
    error: null,
    parsed: {
      mode: "custom",
      stageSeconds,
      totalSeconds: total,
    },
  };
}

export function formatTimeoutSeconds(milliseconds: number | null | undefined): string {
  if (typeof milliseconds !== "number" || !Number.isFinite(milliseconds)) {
    return "未报告";
  }
  return `${Math.round(milliseconds / 1000)} 秒`;
}
