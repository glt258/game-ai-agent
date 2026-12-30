export type SandboxMode = "dummy" | "attack" | "multi";
export type SandboxSlot = "BA" | "Passive" | "E" | "Q" | "Support";

export interface SandboxActor {
  actor_id: string;
  label: string;
  experimental: boolean;
  hp: number;
  max_hp: number;
  cooldowns: Record<string, number>;
  front_seconds: number;
}

export interface SandboxEnemy {
  enemy_id: string;
  hp: number;
  max_hp: number;
  training_label: string;
  index: number;
  attack: {target_actor_id: string; impact_in_seconds: number; attack_type: string} | null;
}

export interface SandboxActionEvent {
  actor_id: string;
  skill_slot: string;
  target_id: string;
  direct_damage: number;
  time_hit_seconds: number;
  action_id: string;
}

export interface SandboxEvent {
  type?: string;
  event_kind?: string;
  time?: number;
  time_seconds?: number;
  actor?: string;
  actor_id?: string;
  target?: string;
  target_id?: string;
  enemy?: string;
  enemy_id?: string;
  damage?: number;
  skill_slot?: string;
  reason?: string;
}

export interface SandboxSnapshot {
  session_id: string;
  mode: SandboxMode;
  status: "starting" | "running" | "paused" | "complete" | "stopped" | "error";
  time_seconds: number;
  charge_variant: "A" | "B";
  r02_enabled: boolean;
  front_actor_id: string;
  actors: SandboxActor[];
  enemies: SandboxEnemy[];
  e_charges: number;
  e_charge_cap: number;
  e_recovery_remaining_seconds: number[];
  support_meter: number;
  support_meter_cap: number;
  axis: Record<string, unknown> | null;
  e_marks: Array<{target_id: string; remaining_seconds: number}>;
  afterglow: Record<string, unknown> | null;
  protagonist_seam_remaining_seconds: number;
  r02_candidate: {enabled: boolean; qualified: boolean; rule_status: string; layers_by_target: Record<string, {layers_remaining: number; expires_at: number}>};
  metrics: {
    total_damage: number;
    skill_counts: Record<string, Record<string, number>>;
    front_time_share: Record<string, number>;
    support_uses: number;
    afterglow_completed: number;
    afterglow_scheduled: number;
    afterglow_rate: number | null;
    double_beat_completed: number;
    double_beat_started: number;
    double_beat_rate: number | null;
    interruptions: number;
    support_meter_overflow: number;
    support_charge_timer_cancellations: number;
    dodge_attempts: number;
    dodge_successes: number;
  };
  recent_actions: SandboxActionEvent[];
  event_log: SandboxEvent[];
  failure: string | null;
}

export interface CreateSessionRequest {
  mode: SandboxMode;
  charge_variant: "A" | "B";
  r02_enabled: boolean;
}

export interface InputRequest {
  action: "BA" | "E" | "Q" | "dodge" | "switch" | "support";
  actor_id: string;
  target_id?: string;
  target_actor_id?: string;
  q_mode?: "tap" | "hold";
}

const API_BASE = process.env.NEXT_PUBLIC_COMBAT_SANDBOX_API_URL
  ?? "http://127.0.0.1:18502/api/combat-sandbox";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API_BASE + path, {
      ...init,
      headers: {...init?.headers, "Content-Type": "application/json"},
    });
  } catch {
    throw new Error("本机战斗训练服务未连接。请按页面启动说明运行私有实验服务后重试。");
  }

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const body = await response.json() as {detail?: string};
      if (body.detail) detail = body.detail;
    } catch {
      detail = `HTTP ${response.status}`;
    }
    throw new Error(detail);
  }
  return await response.json() as T;
}

export function createSandboxSession(payload: CreateSessionRequest): Promise<SandboxSnapshot> {
  return request<SandboxSnapshot>("/sessions", {method: "POST", body: JSON.stringify(payload)});
}

export function readSandboxSession(sessionId: string): Promise<SandboxSnapshot> {
  return request<SandboxSnapshot>(`/sessions/${encodeURIComponent(sessionId)}`);
}

export function sendSandboxInput(sessionId: string, payload: InputRequest): Promise<{queued: boolean}> {
  return request<{queued: boolean}>(`/sessions/${encodeURIComponent(sessionId)}/inputs`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function setSandboxPaused(sessionId: string, paused: boolean): Promise<SandboxSnapshot> {
  return request<SandboxSnapshot>(`/sessions/${encodeURIComponent(sessionId)}/pause`, {
    method: "POST",
    body: JSON.stringify({paused}),
  });
}

export async function closeSandboxSession(sessionId: string): Promise<void> {
  await request<{closed: boolean}>(`/sessions/${encodeURIComponent(sessionId)}`, {method: "DELETE"});
}
