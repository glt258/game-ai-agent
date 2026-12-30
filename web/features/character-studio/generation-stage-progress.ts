/**
 * Deterministic progress model for the Character Studio generation activity.
 *
 * INVARIANT: this module never invents a completion percentage. It only knows
 * which real phase the backend reported and how long the browser has been in
 * that phase. The per-stage fill is a bounded time cue (never above 90%), the
 * copy shows elapsed time only, and no value is exposed to assistive tech as a
 * percentage.
 */

export interface GenerationStageDefinition {
  id: string;
  label: string;
  /** Asymptotic time constant for the in-stage fill, in milliseconds. */
  tauMs: number;
}

export type GenerationStages = readonly GenerationStageDefinition[];

/** Real phases that only prepare the pipeline; they sit before stage one. */
export const PREPARATION_PHASES: ReadonlySet<string> = new Set([
  "request_validation",
  "v2_generation",
]);

const INITIAL_STAGES: GenerationStages = [
  { id: "concept_search", label: "候选方向", tauMs: 12_000 },
  { id: "selector", label: "筛选方向", tauMs: 8_000 },
  { id: "planner", label: "规划设定与命名", tauMs: 24_000 },
  { id: "generator", label: "生成提案", tauMs: 18_000 },
  { id: "response_mapping", label: "整理结果", tauMs: 4_000 },
];

const SWITCHING_STAGES: GenerationStages = [
  { id: "planner", label: "规划设定", tauMs: 24_000 },
  { id: "generator", label: "生成提案", tauMs: 18_000 },
];

/** Hard ceiling for the in-stage cue; the last 10% only arrives with a real phase change. */
export const STAGE_FILL_CEILING = 0.9;

export function generationStages(switching: boolean): GenerationStages {
  return switching ? SWITCHING_STAGES : INITIAL_STAGES;
}

/**
 * Map a real backend phase to its stage index.
 *
 * Returns `null` for a phase this client does not know, which means "keep the
 * state you already reached" rather than guessing a position.
 */
export function resolveStageIndex(
  phase: string | null | undefined,
  stages: GenerationStages,
): number | null {
  if (!phase || PREPARATION_PHASES.has(phase)) return -1;
  const index = stages.findIndex((stage) => stage.id === phase);
  return index >= 0 ? index : null;
}

/** Asymptotic fill for one stage: 1 - exp(-t/tau), clamped to [0, ceiling]. */
export function stageFillRatio(elapsedMs: number, tauMs: number): number {
  if (!Number.isFinite(elapsedMs) || elapsedMs <= 0) return 0;
  const tau = tauMs > 0 ? tauMs : 1;
  const ratio = 1 - Math.exp(-elapsedMs / tau);
  return Math.max(0, Math.min(STAGE_FILL_CEILING, ratio));
}

/** Minutes and seconds only. No remaining-time estimate exists by design. */
export function formatElapsed(milliseconds: number): string {
  const totalSeconds = Math.max(0, Math.floor(milliseconds / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

export interface StageSnapshot {
  stages: GenerationStages;
  pending: boolean;
  /** Index of the stage in progress; -1 means preparation or queue. */
  activeIndex: number;
  reachedIndex: number;
  fill: readonly number[];
  stageLabel: string;
  stageElapsedMs: number;
  totalElapsedMs: number;
}

export interface StageSnapshotInput {
  /** Raw live-job status; only PENDING changes the presentation. */
  status: string | null | undefined;
  phase: string | null | undefined;
  switching: boolean;
  /** When the current phase started, in epoch milliseconds. */
  enteredAt: number;
  /** When the activity mounted, in epoch milliseconds. */
  startedAt: number;
  now: number;
  /** Highest stage index reached so far; guards against phase rollback. */
  reachedIndex: number;
}

/**
 * Build one immutable render snapshot.
 *
 * Rollback safety: the active stage is the maximum of the phase-derived index
 * and the caller's reached index, so a repeated or regressed phase never walks
 * the bar backwards.
 */
export function stageSnapshot(input: StageSnapshotInput): StageSnapshot {
  const stages = generationStages(input.switching);
  const totalElapsedMs = Math.max(0, input.now - input.startedAt);
  const pending = input.status === "PENDING";

  if (pending) {
    return {
      stages,
      pending: true,
      activeIndex: -1,
      reachedIndex: -1,
      fill: stages.map(() => 0),
      stageLabel: "排队中",
      stageElapsedMs: 0,
      totalElapsedMs,
    };
  }

  const resolved = resolveStageIndex(input.phase, stages);
  const activeIndex = Math.max(input.reachedIndex, resolved ?? -1);
  const stageElapsedMs = Math.max(0, input.now - input.enteredAt);
  const fill = stages.map((stage, index) => {
    if (index < activeIndex) return 1;
    if (index > activeIndex) return 0;
    return stageFillRatio(stageElapsedMs, stage.tauMs);
  });

  const stageLabel = activeIndex >= 0
    ? stages[activeIndex].label
    : "准备角色方案";

  return {
    stages,
    pending: false,
    activeIndex,
    reachedIndex: activeIndex,
    fill,
    stageLabel,
    stageElapsedMs: activeIndex >= 0 ? stageElapsedMs : 0,
    totalElapsedMs,
  };
}

/** Human description for assistive tech; intentionally not a percentage. */
export function stageAriaValueText(snapshot: StageSnapshot): string {
  const total = snapshot.stages.length;
  if (snapshot.pending) return `正在排队，共 ${total} 步`;
  if (snapshot.activeIndex < 0) return `准备中，共 ${total} 步`;
  return `第 ${snapshot.activeIndex + 1} 步，共 ${total} 步：${snapshot.stages[snapshot.activeIndex].label}`;
}
