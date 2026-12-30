"use client";

import {useCallback, useEffect, useRef, useState, type CSSProperties, type MouseEvent} from "react";

import styles from "./CombatSandbox.module.css";
import {
  closeSandboxSession,
  createSandboxSession,
  readSandboxSession,
  sendSandboxInput,
  setSandboxPaused,
  type InputRequest,
  type SandboxActor,
  type SandboxEnemy,
  type SandboxEvent,
  type SandboxMode,
  type SandboxSnapshot,
} from "./sandbox-api";

const WORLD_WIDTH = 960;
const WORLD_HEIGHT = 540;
const ACTOR_RADIUS = 19;
const ENEMY_RADIUS = 22;
const BA_RANGE = 94;
const SKILL_RANGE = 210;
const MOVE_SPEED = 210;
const ACTOR_COLORS: Record<string, string> = {
  P01: "#f39a50",
  P06: "#79bce8",
  P05: "#62d5cb",
};
const ACTOR_START: Record<string, {x: number; y: number}> = {
  P01: {x: 150, y: 270},
  P06: {x: 114, y: 215},
  P05: {x: 114, y: 325},
};

type Point = {x: number; y: number};
type FloatingDamage = {id: string; enemyId: string; amount: number; bornAt: number; slot: string};

function formatNumber(value: number): string {
  return new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 1}).format(value);
}

function formatClock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60).toString().padStart(2, "0")}:${(whole % 60).toString().padStart(2, "0")}`;
}

function actorLabel(actorId: string): string {
  return ({P01: "主角", P06: "塞维琳", P05: "P05 实验演员"} as Record<string, string>)[actorId] ?? actorId;
}

function eventLabel(event: SandboxEvent): string {
  const kind = event.event_kind ?? event.type ?? "battle_event";
  const actor = event.actor_id ?? event.actor;
  const target = event.target_id ?? event.target;
  const map: Record<string, string> = {
    skill_input_accepted: "技能输入已接受",
    skill_input_rejected: "技能输入未生效",
    combat_start: "进入战斗",
    second_hit: "E 二段实际命中",
    direct_hit: "命中",
    player_dodge_started: "开始闪避",
    player_dodge_evaded_attack: "闪避成功",
    enemy_telegraph: "敌人预警",
    enemy_attack_hit: "敌人命中",
    enemy_attack_evaded: "敌人攻击落空",
    player_action_interrupted: "动作被打断",
    support_switch_committed: "Support 入场",
    support_skill_hit: "Support 命中",
    severine_first_beat: "双拍：第一拍",
    severine_second_beat: "双拍：第二拍",
    r4_reaction: "R02 候选反应触发",
    afterglow_completed: "后台追击兑现",
    support_candidate_recovery_timers_cancelled: "Support 充能候选规则：满层后清除计时",
  };
  const amount = typeof event.damage === "number" ? ` · ${formatNumber(event.damage)}` : "";
  const who = actor ? `${actorLabel(actor)} ` : "";
  const to = target ? ` → ${target}` : "";
  return `${who}${map[kind] ?? kind}${to}${amount}`;
}

function distance(a: Point, b: Point): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

export function CombatSandbox() {
  const [mode, setMode] = useState<SandboxMode>("dummy");
  const [chargeVariant, setChargeVariant] = useState<"A" | "B">("A");
  const [r02Enabled, setR02Enabled] = useState(true);
  const [snapshot, setSnapshot] = useState<SandboxSnapshot | null>(null);
  const [isRestarting, setIsRestarting] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState("WASD 移动，靠近目标后用 J 或鼠标左键攻击。");
  const [targetId, setTargetId] = useState<string | null>(null);
  const [supportTargetId, setSupportTargetId] = useState("P06");
  const [logsOpen, setLogsOpen] = useState(false);
  const [resetVersion, setResetVersion] = useState(0);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const snapshotRef = useRef<SandboxSnapshot | null>(null);
  const positionsRef = useRef<Record<string, Point>>({...ACTOR_START});
  const keysRef = useRef(new Set<string>());
  const qPressedAtRef = useRef<number | null>(null);
  const targetIdRef = useRef<string | null>(null);
  const sessionIdRef = useRef<string | null>(null);
  const seenActionsRef = useRef(new Set<string>());
  const floatingDamageRef = useRef<FloatingDamage[]>([]);
  const dashUntilRef = useRef(0);
  const dashVectorRef = useRef<Point>({x: 0, y: 0});

  useEffect(() => {
    snapshotRef.current = snapshot;
    targetIdRef.current = targetId;
    sessionIdRef.current = snapshot?.session_id ?? null;
  }, [snapshot, targetId]);

  useEffect(() => {
    let active = true;
    seenActionsRef.current.clear();
    floatingDamageRef.current = [];
    positionsRef.current = {...ACTOR_START};

    // The adapter keeps one session. A Strict Mode probe must not replace the real session.
    const start = async () => {
      if (!active) return;
      const created = await createSandboxSession({mode, charge_variant: chargeVariant, r02_enabled: r02Enabled});
      if (!active) {
        void closeSandboxSession(created.session_id).catch((closeError: unknown) => {
          console.warn("无法关闭已离开的训练会话", closeError);
        });
        return;
      }
      setSnapshot(created);
      setIsRestarting(false);
      setError(null);
      setTargetId(created.enemies[0]?.enemy_id ?? null);
      setMessage("战斗已开始。角色、冷却、命中和伤害均由共享结算事件推进。");
    };
    void Promise.resolve().then(start).catch((caught: unknown) => {
      if (active) {
        setSnapshot(null);
        setIsRestarting(false);
        setError(caught instanceof Error ? caught.message : "无法连接本机战斗训练服务。");
        setMessage("训练场没有运行。请按下方说明启动私有隔离服务。");
      }
    });

    return () => {
      active = false;
    };
  }, [mode, chargeVariant, r02Enabled, resetVersion]);

  useEffect(() => () => {
    const sessionId = sessionIdRef.current;
    if (sessionId) {
      void closeSandboxSession(sessionId).catch((closeError: unknown) => {
        console.warn("无法结束战斗训练会话", closeError);
      });
    }
  }, []);

  useEffect(() => {
    const sessionId = snapshot?.session_id;
    if (!sessionId || isRestarting) return;
    let active = true;
    let requestPending = false;
    const timer = window.setInterval(() => {
      if (requestPending) return;
      requestPending = true;
      readSandboxSession(sessionId).then((next) => {
        if (!active) return;
        if (!next.enemies.some((enemy) => enemy.enemy_id === targetIdRef.current && enemy.hp > 0)) {
          setTargetId(next.enemies.find((enemy) => enemy.hp > 0)?.enemy_id ?? null);
        }
        for (const action of next.recent_actions) {
          if (seenActionsRef.current.has(action.action_id)) continue;
          seenActionsRef.current.add(action.action_id);
          if (action.direct_damage > 0) {
            floatingDamageRef.current.push({
              id: action.action_id,
              enemyId: action.target_id,
              amount: action.direct_damage,
              bornAt: performance.now(),
              slot: action.skill_slot,
            });
          }
        }
        if (next.status === "error") {
          setError(next.failure ?? "隔离战斗引擎遇到错误。");
        }
        setSnapshot(next);
      }).catch((caught: unknown) => {
        if (!active) return;
        // Do not show a frozen battle as live or keep polling a missing session ten times per second.
        setSnapshot(null);
        setError(caught instanceof Error ? caught.message : "训练状态读取失败。");
        setMessage("训练连接已中断，请重试连接。");
      }).finally(() => {
        requestPending = false;
      });
    }, 100);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [snapshot?.session_id, isRestarting]);

  const sendInput = useCallback(async (payload: Omit<InputRequest, "actor_id"> & {actor_id?: string}) => {
    const current = snapshotRef.current;
    if (!current || isRestarting || current.status !== "running") return;
    const actorId = payload.actor_id ?? current.front_actor_id;
    const request: InputRequest = {...payload, actor_id: actorId};
    try {
      await sendSandboxInput(current.session_id, request);
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "输入没有送达战斗训练服务。");
    }
  }, [isRestarting]);

  const sendSkill = useCallback((slot: "E" | "Q", qMode?: "tap" | "hold") => {
    const current = snapshotRef.current;
    const target = current?.enemies.find((enemy) => enemy.enemy_id === targetIdRef.current);
    if (!current || !target) return;
    const actorPosition = positionsRef.current[current.front_actor_id];
    const targetPosition = enemyPositionFor(target, current.mode, current.time_seconds);
    if (distance(actorPosition, targetPosition) > SKILL_RANGE) {
      setMessage(`${slot} 超出原型技能范围。移动到目标附近后再施放。`);
      return;
    }
    void sendInput({action: slot, target_id: target.enemy_id, q_mode: qMode});
  }, [sendInput]);

  const selectActor = useCallback((actorId: string, support = false) => {
    if (support) {
      setSupportTargetId(actorId);
      return;
    }
    const current = snapshotRef.current;
    if (!current || actorId === current.front_actor_id) return;
    void sendInput({action: "switch", target_actor_id: actorId});
  }, [sendInput]);

  const attackTarget = useCallback((enemy: SandboxEnemy) => {
    const current = snapshotRef.current;
    if (!current) return;
    const actorPosition = positionsRef.current[current.front_actor_id];
    const enemyPosition = enemyPositionFor(enemy, current.mode, current.time_seconds);
    setTargetId(enemy.enemy_id);
    if (enemy.hp <= 0) {
      setMessage("目标已被击倒。按 Tab 选择其他目标，或重置训练。");
      return;
    }
    if (distance(actorPosition, enemyPosition) > BA_RANGE) {
      setMessage("BA 距离不足。用 WASD 靠近后再攻击；技能范围更大。");
      return;
    }
    void sendInput({action: "BA", target_id: enemy.enemy_id});
  }, [sendInput]);

  const togglePause = useCallback(async () => {
    const current = snapshotRef.current;
    if (!current) return;
    try {
      const next = await setSandboxPaused(current.session_id, current.status !== "paused");
      setSnapshot(next);
      setMessage(next.status === "paused" ? "战斗已暂停，冷却与状态计时冻结。" : "战斗继续。");
    } catch (caught) {
      setMessage(caught instanceof Error ? caught.message : "暂停状态更新失败。");
    }
  }, []);

  useEffect(() => {
    const isEditableTarget = (target: EventTarget | null) => {
      if (!(target instanceof HTMLElement)) return false;
      return ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName) || target.isContentEditable;
    };

    const onBlur = () => {
      keysRef.current.clear();
      qPressedAtRef.current = null;
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || isEditableTarget(event.target)) return;
      if (isRestarting || snapshotRef.current?.status !== "running") return;
      const key = event.key.toLowerCase();
      // Space belongs to a focused control. Tab cycles enemies only inside the arena.
      if (key === " " && event.target instanceof HTMLElement && event.target.closest("button, a, summary")) return;
      if (["w", "a", "s", "d"].includes(key)) {
        event.preventDefault();
        keysRef.current.add(key);
        return;
      }
      if (event.repeat) return;
      if (key === "q") {
        qPressedAtRef.current = performance.now();
        event.preventDefault();
      } else if (key === "e") {
        event.preventDefault();
        sendSkill("E");
      } else if (key === "j") {
        event.preventDefault();
        const current = snapshotRef.current;
        const target = current?.enemies.find((enemy) => enemy.enemy_id === targetIdRef.current);
        if (target) attackTarget(target);
      } else if (key === " ") {
        event.preventDefault();
        const current = snapshotRef.current;
        if (current) {
          const directions = movementDirection(keysRef.current);
          dashVectorRef.current = directions.x === 0 && directions.y === 0
            ? {x: -1, y: 0}
            : directions;
          dashUntilRef.current = performance.now() + 280;
          void sendInput({action: "dodge"});
        }
      } else if (key === "f") {
        event.preventDefault();
        const current = snapshotRef.current;
        if (current && supportTargetId !== current.front_actor_id) {
          void sendInput({action: "support", target_actor_id: supportTargetId});
        }
      } else if (/^Digit[1-3]$/.test(event.code)) {
        event.preventDefault();
        const digit = Number(event.code.slice(-1));
        const actor = currentActorList(snapshotRef.current)[digit - 1];
        if (actor && event.shiftKey) setSupportTargetId(actor.actor_id);
        else if (actor) selectActor(actor.actor_id);
      } else if (key === "tab" && !event.shiftKey && event.target === canvasRef.current) {
        const current = snapshotRef.current;
        const available = current?.enemies.filter((enemy) => enemy.hp > 0) ?? [];
        if (available.length > 1) {
          event.preventDefault();
          const index = available.findIndex((enemy) => enemy.enemy_id === targetIdRef.current);
          setTargetId(available[(index + 1) % available.length].enemy_id);
        }
      }
    };

    const onKeyUp = (event: KeyboardEvent) => {
      const key = event.key.toLowerCase();
      keysRef.current.delete(key);
      if (key !== "q" || qPressedAtRef.current === null || isEditableTarget(event.target)) return;
      event.preventDefault();
      const heldFor = performance.now() - qPressedAtRef.current;
      qPressedAtRef.current = null;
      const current = snapshotRef.current;
      if (current) sendSkill("Q", current.front_actor_id === "P06" && heldFor >= 260 ? "hold" : "tap");
    };

    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", onBlur);
    };
  }, [attackTarget, isRestarting, selectActor, sendInput, sendSkill, supportTargetId]);

  useEffect(() => {
    let frame = 0;
    let lastTime = performance.now();
    const draw = (time: number) => {
      const canvas = canvasRef.current;
      const current = snapshotRef.current;
      if (!canvas) {
        frame = window.requestAnimationFrame(draw);
        return;
      }
      const rect = canvas.getBoundingClientRect();
      const ratio = window.devicePixelRatio || 1;
      const width = Math.max(1, Math.round(rect.width * ratio));
      const height = Math.max(1, Math.round(rect.height * ratio));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      const context = canvas.getContext("2d");
      if (!context) return;
      const delta = Math.min(0.05, (time - lastTime) / 1000);
      lastTime = time;
      updateActorPosition(current, keysRef.current, positionsRef.current, delta);
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, rect.width, rect.height);
      drawArena(context, rect.width, rect.height, current, positionsRef.current, time, floatingDamageRef.current, targetIdRef.current, dashUntilRef.current, dashVectorRef.current);
      frame = window.requestAnimationFrame(draw);
    };
    frame = window.requestAnimationFrame(draw);
    return () => window.cancelAnimationFrame(frame);
  }, []);

  const handleCanvasClick = (event: MouseEvent<HTMLCanvasElement>) => {
    const current = snapshotRef.current;
    const canvas = canvasRef.current;
    if (!current || !canvas) return;
    const rect = canvas.getBoundingClientRect();
    const x = (event.clientX - rect.left) / rect.width * WORLD_WIDTH;
    const y = (event.clientY - rect.top) / rect.height * WORLD_HEIGHT;
    const liveEnemies = current.enemies.filter((enemy) => enemy.hp > 0);
    const clicked = liveEnemies
      .map((enemy) => ({enemy, position: enemyPositionFor(enemy, current.mode, current.time_seconds)}))
      .filter((item) => distance({x, y}, item.position) <= ENEMY_RADIUS * 1.8)
      .sort((a, b) => distance({x, y}, a.position) - distance({x, y}, b.position))[0];
    if (clicked) attackTarget(clicked.enemy);
  };

  const currentActor = snapshot?.actors.find((actor) => actor.actor_id === snapshot.front_actor_id);
  const supportTarget = snapshot?.actors.find((actor) => actor.actor_id === supportTargetId);

  return (
    <main className={styles.page}>
      <header className={styles.header}>
        <div>
          <p className={styles.kicker}>ALONG STREET · PLAYER TEST</p>
          <h1>战斗训练场</h1>
          <p className={styles.subtitle}>亲自操作角色，观察真实技能事件、冷却和伤害结算。</p>
        </div>
        <div className={styles.headerStatus}>
          <span className={snapshot?.status === "running" ? styles.liveDot : styles.idleDot} />
          <span>{snapshot?.status === "running" ? "训练中" : snapshot?.status === "paused" ? "已暂停" : "隔离原型"}</span>
          <strong>{snapshot ? formatClock(snapshot.time_seconds) : "--:--"}</strong>
        </div>
      </header>

      <section className={styles.toolbar} aria-label="训练设置">
        <label className={styles.setting}>
          <span>训练目标</span>
          <select aria-label="训练目标" value={mode} onChange={(event) => {
            setIsRestarting(true);
            setMessage("正在切换训练目标并重新开始……");
            setMode(event.target.value as SandboxMode);
          }}>
            <option value="dummy">静止木桩</option>
            <option value="attack">主动攻击</option>
            <option value="multi">多目标训练</option>
          </select>
        </label>
        <label className={styles.setting}>
          <span>P01 E 充能</span>
          <select aria-label="主角E充能方案" value={chargeVariant} onChange={(event) => {
            setIsRestarting(true);
            setMessage("正在切换 E 充能方案并重新开始……");
            setChargeVariant(event.target.value as "A" | "B");
          }}>
            <option value="A">A · 顺序 10 秒</option>
            <option value="B">B · 顺序 6 秒（候选）</option>
          </select>
        </label>
        <label className={styles.toggle}>
          <input type="checkbox" checked={r02Enabled} onChange={(event) => {
            setIsRestarting(true);
            setMessage("正在切换候选反应并重新开始……");
            setR02Enabled(event.target.checked);
          }} />
          <span>晶裂候选</span>
          <small>待审</small>
        </label>
        <div className={styles.toolbarActions}>
          <button type="button" className={styles.secondaryButton} onClick={togglePause} disabled={!snapshot || !["running", "paused"].includes(snapshot.status)}>
            {snapshot?.status === "paused" ? "继续" : "暂停"}
          </button>
          <button type="button" className={styles.primaryButton} onClick={() => {
            setIsRestarting(true);
            setMessage("正在重置训练……");
            setResetVersion((value) => value + 1);
          }}>
            重置训练
          </button>
        </div>
      </section>

      {error && (
        <div className={styles.errorBanner} role="alert">
          <strong>训练服务未就绪</strong>
          <span>{error}</span>
          <button type="button" className={styles.secondaryButton} onClick={() => {
            setIsRestarting(true);
            setError(null);
            setMessage("正在重新连接训练服务……");
            setResetVersion((value) => value + 1);
          }}>重试连接</button>
        </div>
      )}

      <section className={styles.trainingLayout} aria-label="实时训练区">
        <aside className={styles.leftRail}>
          <div className={styles.panelHeading}><span>当前角色</span><small>前台</small></div>
          <div className={styles.currentActor} data-testid="current-actor">
            <div className={styles.actorGlyph} style={{"--actor-color": ACTOR_COLORS[snapshot?.front_actor_id ?? "P01"]} as CSSProperties}>
              {snapshot?.front_actor_id === "P06" ? "霜" : snapshot?.front_actor_id === "P05" ? "P5" : "主"}
            </div>
            <div><strong>{currentActor?.label ?? "等待训练服务"}</strong><small>{snapshot?.front_actor_id ?? "—"}</small></div>
          </div>
          <div className={styles.healthBlock}>
            <div className={styles.barLabel}><span>生命值</span><strong>{currentActor ? `${formatNumber(currentActor.hp)} / ${formatNumber(currentActor.max_hp)}` : "—"}</strong></div>
            <Meter value={currentActor?.hp ?? 0} max={currentActor?.max_hp ?? 1} tone="health" />
          </div>

          {snapshot?.front_actor_id === "P01" && (
            <div className={styles.resourceBlock} data-testid="e-charges">
              <div className={styles.barLabel}><span>E 充能</span><strong>{snapshot.e_charges} / {snapshot.e_charge_cap}</strong></div>
              <Meter value={snapshot.e_charges} max={snapshot.e_charge_cap} tone="charge" />
              <small>{snapshot.e_recovery_remaining_seconds.length ? `下一层 ${snapshot.e_recovery_remaining_seconds[0].toFixed(1)} 秒` : "无恢复计时"}</small>
            </div>
          )}

          <div className={styles.supportBlock} data-testid="support-meter">
            <div className={styles.barLabel}><span>队伍支援条</span><strong>{formatNumber(snapshot?.support_meter ?? 0)} / 100</strong></div>
            <Meter value={snapshot?.support_meter ?? 0} max={snapshot?.support_meter_cap ?? 100} tone="support" />
          </div>

          <div className={styles.panelHeading}><span>队伍切换</span><small>1–3 普通换人</small></div>
          <div className={styles.roster}>
            {snapshot?.actors.map((actor, index) => (
              <div className={`${styles.rosterItem} ${actor.actor_id === snapshot.front_actor_id ? styles.rosterActive : ""}`} key={actor.actor_id}>
                <button type="button" className={styles.rosterSelect} onClick={() => selectActor(actor.actor_id)} aria-label={`普通切换至${actor.label}`}>
                  <span className={styles.rosterKey}>{index + 1}</span>
                  <span className={styles.rosterName}>{actor.label}</span>
                  <span className={styles.rosterHp}>{Math.ceil(actor.hp / Math.max(1, actor.max_hp) * 100)}%</span>
                </button>
                <button type="button" className={styles.rosterSupport} onClick={() => selectActor(actor.actor_id, true)} aria-label={`选择${actor.label}为Support目标`} aria-pressed={supportTargetId === actor.actor_id}>
                  Support 目标
                </button>
              </div>
            ))}
          </div>
          <button type="button" className={styles.supportButton} disabled={!snapshot || snapshot.status !== "running" || supportTargetId === snapshot.front_actor_id} onClick={() => void sendInput({action: "support", target_actor_id: supportTargetId})}>
            F · Support 切入 {supportTarget ? actorLabel(supportTarget.actor_id) : "队友"}
          </button>
          <p className={styles.helperText}>普通换人不会释放 Support。Support 充能恢复采用本训练场候选规则。</p>
        </aside>

        <section className={styles.arenaColumn}>
          <div className={styles.arenaTopline}>
            <div><strong>{modeLabel(mode)}</strong><span>{snapshot ? `${snapshot.enemies.filter((enemy) => enemy.hp > 0).length} 个目标` : "等待连接"}</span></div>
            <div className={styles.targetPicker} aria-label="选择训练目标">
              {snapshot?.enemies.map((enemy) => (
                <button type="button" key={enemy.enemy_id} className={targetId === enemy.enemy_id ? styles.targetActive : ""} aria-pressed={targetId === enemy.enemy_id} onClick={() => setTargetId(enemy.enemy_id)} disabled={enemy.hp <= 0}>
                  {enemy.enemy_id}
                </button>
              ))}
            </div>
          </div>

          <div className={styles.canvasFrame}>
            <canvas ref={canvasRef} className={styles.canvas} tabIndex={0} onClick={handleCanvasClick} aria-label="俯视角战斗训练场，Tab 切换目标，Shift+Tab 返回控制区" data-testid="combat-arena" />
            {(!snapshot || isRestarting) && <div className={styles.canvasOverlay}>{error ? "训练服务未连接" : "正在启动训练战斗"}</div>}
          </div>
          <div className={styles.arenaMessage} role="status">{message}</div>
          <div className={styles.controlLegend} aria-label="操作说明">
            <span><kbd>WASD</kbd> 移动</span><span><kbd>J</kbd> / 鼠标左键 BA</span><span><kbd>E</kbd> 技能</span><span><kbd>Q</kbd> 点按 / 长按</span><span><kbd>Space</kbd> 闪避</span><span><kbd>1–3</kbd> 普通切换</span><span><kbd>Shift+1–3</kbd> 选择 Support 目标</span><span><kbd>F</kbd> Support</span><span><kbd>Tab</kbd> 场内切换目标</span><span><kbd>Shift+Tab</kbd> 返回控制区</span>
          </div>
          <p className={styles.prototypeNote}>移动速度、碰撞半径、BA 距离、技能范围与闪避窗口是本地空间原型参数；技能冷却、充能、命中、伤害和 Support 事件由隔离角色适配器与共享结算处理。</p>
        </section>

        <aside className={styles.rightRail}>
          <div className={styles.panelHeading}><span>技能与状态</span><small>{snapshot?.front_actor_id ?? "—"}</small></div>
          {snapshot && <div className={styles.skillList}>
            <SkillStatus label="BA" hint="普通攻击" />
            <SkillStatus label="E" hint={snapshot?.front_actor_id === "P01" ? `充能 ${snapshot.e_charges}/${snapshot.e_charge_cap}` : "主动技能"} cooldown={currentActor?.cooldowns.E ?? 0} />
            <SkillStatus label="Q" hint={snapshot?.front_actor_id === "P06" ? "Q 按住 ≥ 260ms 为长按" : "主动技能"} cooldown={currentActor?.cooldowns.Q ?? 0} />
            <SkillStatus label="Support" hint="需明确切入" />
          </div>}

          <div className={styles.statusCard} data-testid="skill-status">
            {!snapshot ? <span>等待连接训练服务</span> : snapshot.front_actor_id === "P06" ? (
              <>
                <div className={styles.statusRow}><span>E 标记目标</span><strong>{snapshot.e_marks[0] ? `${snapshot.e_marks[0].target_id} · ${snapshot.e_marks[0].remaining_seconds.toFixed(1)}s` : "无有效标记"}</strong></div>
                <div className={styles.statusRow}><span>排轴</span><strong>{axisSummary(snapshot.axis, snapshot.time_seconds)}</strong></div>
                <div className={styles.statusRow}><span>第一拍</span><strong>{axisBeat(snapshot.axis, "first_at")}</strong></div>
                <div className={styles.statusRow}><span>第二拍窗口</span><strong>{axisWindow(snapshot.axis)}</strong></div>
                <div className={styles.statusRow}><span>晶裂资格</span><strong>{snapshot.r02_candidate.qualified ? "已取得" : "未取得"}</strong></div>
                <div className={styles.statusRow}><span>R02 候选层数</span><strong>{snapshot.r02_candidate.layers_by_target[targetId ?? ""]?.layers_remaining ?? 0}</strong></div>
                <div className={styles.statusRow}><span>候选状态</span><strong className={styles.candidateText}>{snapshot.r02_candidate.rule_status}</strong></div>
              </>
            ) : snapshot?.front_actor_id === "P01" ? (
              <>
                <div className={styles.statusRow}><span>衔接状态</span><strong>{snapshot.protagonist_seam_remaining_seconds > 0 ? `${snapshot.protagonist_seam_remaining_seconds.toFixed(1)} 秒` : "无有效状态"}</strong></div>
                <div className={styles.statusRow}><span>Q 后台追击</span><strong>{snapshot.afterglow ? `${Number(snapshot.afterglow.remaining_seconds).toFixed(1)}s` : "无待兑现追击"}</strong></div>
                <div className={styles.statusRow}><span>E 恢复候选</span><strong className={styles.candidateText}>满层清除多余计时</strong></div>
              </>
            ) : (
              <div className={styles.statusRow}><span>P05</span><strong>实验代理角色</strong></div>
            )}
            {snapshot?.enemies.map((enemy) => (
              <div className={styles.enemyHealth} key={enemy.enemy_id}>
                <div className={styles.barLabel}><span>{enemy.enemy_id} · {enemy.hp <= 0 ? "已击倒" : "目标生命"}</span><strong>{formatNumber(Math.max(0, enemy.hp))}</strong></div>
                <Meter value={enemy.hp} max={enemy.max_hp} tone="enemy" />
              </div>
            ))}
          </div>

          <div className={styles.panelHeading}><span>本次训练</span><small>仅统计真实输入事件</small></div>
          <div className={styles.metricGrid} data-testid="combat-metrics">
            <Metric label="总伤害" value={formatNumber(snapshot?.metrics.total_damage ?? 0)} />
            <Metric label="Support" value={String(snapshot?.metrics.support_uses ?? 0)} />
            <Metric label="后台追击" value={rateLabel(snapshot?.metrics.afterglow_rate ?? null)} />
            <Metric label="双拍完成" value={rateLabel(snapshot?.metrics.double_beat_rate ?? null)} />
            <Metric label="动作打断" value={String(snapshot?.metrics.interruptions ?? 0)} />
            <Metric label="闪避成功" value={`${snapshot?.metrics.dodge_successes ?? 0}/${snapshot?.metrics.dodge_attempts ?? 0}`} />
          </div>
          <div className={styles.frontTimeList}>
            {snapshot?.actors.map((actor) => (
              <div key={actor.actor_id}><span>{actor.label}</span><strong>{Math.round((snapshot.metrics.front_time_share[actor.actor_id] ?? 0) * 100)}%</strong></div>
            ))}
          </div>
        </aside>
      </section>

      <details className={styles.logDetails} open={logsOpen} onToggle={(event) => setLogsOpen(event.currentTarget.open)}>
        <summary>战斗记录 <span>{snapshot?.event_log.length ?? 0} 条最近事件</span></summary>
        <div className={styles.logList} data-testid="combat-log">
          {(snapshot?.event_log ?? []).slice(-48).reverse().map((event, index) => (
            <div className={styles.logRow} key={`${event.time ?? event.time_seconds ?? 0}-${event.type ?? event.event_kind}-${index}`}>
              <time>{(event.time ?? event.time_seconds ?? 0).toFixed(2)}s</time><span>{eventLabel(event)}</span>
            </div>
          ))}
          {!snapshot?.event_log.length && <p>还没有战斗事件。</p>}
        </div>
      </details>

      <footer className={styles.footerNote}>
        P05、R02 及 Support 充能计时规则均为隔离实验内容；所有立绘、圣遗物和正式档案写入均未启用。伤害使用实验归一化面板，不能作为正式平衡结论。
      </footer>
      <details className={styles.startupDetails}>
        <summary>本机训练服务启动方式</summary>
        <p>保持 Studio 前端运行，在另一个 PowerShell 窗口启动只绑定本机回环地址的私有战斗适配器：</p>
        <pre>{String.raw`$repoRoot = (Get-Location).Path
$adapterRoot = Join-Path $repoRoot 'private\along-street-world'
Set-Location $adapterRoot
$env:PYTHONPATH = "$(Join-Path $adapterRoot 'experiments');$repoRoot;$(Join-Path $repoRoot 'src');$(Join-Path $adapterRoot 'src')"
py -m character_gameplay_v1.playable_api`}</pre>
        <p>服务读取私有角色档案，经共享战斗事件结算运行；不访问数据库，也不调用 Provider。</p>
      </details>
    </main>
  );
}

function Meter({value, max, tone}: {value: number; max: number; tone: string}) {
  const percent = max > 0 ? Math.max(0, Math.min(100, value / max * 100)) : 0;
  return <div className={`${styles.meter} ${styles[`meter_${tone}`]}`} role="progressbar" aria-valuenow={Math.round(percent)} aria-valuemin={0} aria-valuemax={100}><span style={{width: `${percent}%`}} /></div>;
}

function SkillStatus({label, hint, cooldown = 0}: {label: string; hint: string; cooldown?: number}) {
  return <div className={styles.skillStatus}>
    <strong>{label}</strong><span>{hint}</span>{cooldown > 0 ? <small>{cooldown.toFixed(1)}s</small> : <small className={styles.readyText}>可用</small>}
  </div>;
}

function Metric({label, value}: {label: string; value: string}) {
  return <div className={styles.metric} data-metric={label}><span>{label}</span><strong>{value}</strong></div>;
}

function modeLabel(mode: SandboxMode): string {
  return mode === "attack" ? "主动攻击敌人" : mode === "multi" ? "多目标训练" : "静止木桩";
}

function rateLabel(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

function axisSummary(axis: SandboxSnapshot["axis"], now: number): string {
  if (!axis) return "无有效排轴";
  const first = Number(axis.first_at);
  const remaining = Number(axis.remaining_seconds ?? 0);
  const mode = axis.mode === "tap" ? "快轴" : axis.mode === "hold" ? "稳轴" : "简化稳轴";
  return `${mode} · ${remaining.toFixed(1)}s` + (Number.isFinite(first) && first > 0 ? ` · t${(now - first).toFixed(1)}` : "");
}

function axisBeat(axis: SandboxSnapshot["axis"], field: "first_at" | "second_at"): string {
  if (!axis) return "未开始";
  return axis[field] === null || axis[field] === undefined ? "待触发" : "已完成";
}

function axisWindow(axis: SandboxSnapshot["axis"]): string {
  if (!axis) return "—";
  if (axis.first_at === null || axis.first_at === undefined) return "第一拍后开始计时";
  if (axis.second_at !== null && axis.second_at !== undefined) return "已完成";
  return `${Number(axis.second_window_remaining_seconds ?? 0).toFixed(1)} 秒`;
}

function currentActorList(snapshot: SandboxSnapshot | null): SandboxActor[] {
  return snapshot?.actors ?? [];
}

function movementDirection(keys: Set<string>): Point {
  let x = 0;
  let y = 0;
  if (keys.has("a")) x -= 1;
  if (keys.has("d")) x += 1;
  if (keys.has("w")) y -= 1;
  if (keys.has("s")) y += 1;
  const length = Math.hypot(x, y) || 1;
  return {x: x / length, y: y / length};
}

function updateActorPosition(
  snapshot: SandboxSnapshot | null,
  keys: Set<string>,
  positions: Record<string, Point>,
  delta: number,
) {
  if (!snapshot || snapshot.status !== "running") return;
  const direction = movementDirection(keys);
  if (direction.x === 0 && direction.y === 0) return;
  const current = positions[snapshot.front_actor_id];
  if (!current) return;
  const candidate = {
    x: Math.max(ACTOR_RADIUS + 8, Math.min(WORLD_WIDTH - ACTOR_RADIUS - 8, current.x + direction.x * MOVE_SPEED * delta)),
    y: Math.max(ACTOR_RADIUS + 8, Math.min(WORLD_HEIGHT - ACTOR_RADIUS - 8, current.y + direction.y * MOVE_SPEED * delta)),
  };
  const collides = snapshot.enemies.some((enemy) => enemy.hp > 0 && distance(candidate, enemyPositionFor(enemy, snapshot.mode, snapshot.time_seconds)) < ACTOR_RADIUS + ENEMY_RADIUS + 2);
  if (!collides) positions[snapshot.front_actor_id] = candidate;
}

function enemyPositionFor(enemy: SandboxEnemy, mode: SandboxMode, timeSeconds: number): Point {
  const row = enemy.index;
  const base = {x: 736, y: 270 + (row - (mode === "multi" ? 1 : 0)) * 112};
  if (mode !== "attack") return base;
  return {x: base.x + Math.sin(timeSeconds * 0.65) * 52, y: base.y + Math.sin(timeSeconds * 0.95) * 30};
}

function drawArena(
  context: CanvasRenderingContext2D,
  width: number,
  height: number,
  snapshot: SandboxSnapshot | null,
  positions: Record<string, Point>,
  wallTime: number,
  floatingDamage: FloatingDamage[],
  selectedTarget: string | null,
  dashUntil: number,
  dashVector: Point,
) {
  context.save();
  context.scale(width / WORLD_WIDTH, height / WORLD_HEIGHT);
  context.fillStyle = "#101821";
  context.fillRect(0, 0, WORLD_WIDTH, WORLD_HEIGHT);
  context.strokeStyle = "rgba(146, 172, 190, 0.10)";
  context.lineWidth = 1;
  for (let x = 0; x <= WORLD_WIDTH; x += 48) {
    context.beginPath(); context.moveTo(x, 0); context.lineTo(x, WORLD_HEIGHT); context.stroke();
  }
  for (let y = 0; y <= WORLD_HEIGHT; y += 48) {
    context.beginPath(); context.moveTo(0, y); context.lineTo(WORLD_WIDTH, y); context.stroke();
  }
  context.strokeStyle = "rgba(255,255,255,0.12)";
  context.strokeRect(8, 8, WORLD_WIDTH - 16, WORLD_HEIGHT - 16);

  if (snapshot) {
    for (const enemy of snapshot.enemies) {
      const point = enemyPositionFor(enemy, snapshot.mode, snapshot.time_seconds);
      if (enemy.attack && enemy.attack.impact_in_seconds <= 0.65) {
        const actorPoint = positions[enemy.attack.target_actor_id] ?? positions[snapshot.front_actor_id];
        context.beginPath();
        context.arc(actorPoint.x, actorPoint.y, 72, 0, Math.PI * 2);
        context.fillStyle = "rgba(244, 91, 74, 0.14)";
        context.fill();
        context.strokeStyle = "rgba(255, 132, 110, 0.9)";
        context.setLineDash([7, 6]);
        context.stroke();
        context.setLineDash([]);
        context.fillStyle = "#ffb09a";
        context.font = "12px system-ui";
        context.fillText(`攻击预警 ${enemy.attack.impact_in_seconds.toFixed(1)}s`, actorPoint.x - 40, actorPoint.y - 84);
      }

      context.beginPath();
      context.arc(point.x, point.y, ENEMY_RADIUS, 0, Math.PI * 2);
      context.fillStyle = enemy.hp <= 0 ? "#424d57" : "#d05e52";
      context.fill();
      context.lineWidth = selectedTarget === enemy.enemy_id ? 3 : 1.5;
      context.strokeStyle = selectedTarget === enemy.enemy_id ? "#ffe0a2" : "#ffad96";
      context.stroke();
      context.fillStyle = "#fff1e7";
      context.font = "bold 11px system-ui";
      context.textAlign = "center";
      context.fillText(enemy.hp <= 0 ? "×" : enemy.enemy_id.split("-").pop() ?? "E", point.x, point.y + 4);
      const barWidth = 78;
      context.fillStyle = "rgba(3, 8, 13, 0.72)";
      context.fillRect(point.x - barWidth / 2, point.y + 30, barWidth, 6);
      context.fillStyle = "#e77c66";
      context.fillRect(point.x - barWidth / 2, point.y + 30, barWidth * Math.max(0, enemy.hp) / Math.max(1, enemy.max_hp), 6);
      context.textAlign = "left";
    }

    for (const actor of snapshot.actors) {
      const point = positions[actor.actor_id] ?? ACTOR_START[actor.actor_id];
      const active = snapshot.front_actor_id === actor.actor_id;
      if (active) {
        context.beginPath(); context.arc(point.x, point.y, BA_RANGE, 0, Math.PI * 2);
        context.strokeStyle = "rgba(194, 225, 237, 0.22)"; context.lineWidth = 1; context.stroke();
      }
      context.beginPath();
      context.arc(point.x, point.y, ACTOR_RADIUS + (active ? 4 : 0), 0, Math.PI * 2);
      context.fillStyle = actor.hp <= 0 ? "#49535d" : ACTOR_COLORS[actor.actor_id];
      context.fill();
      context.lineWidth = active ? 3 : 1;
      context.strokeStyle = active ? "#f2f4df" : "rgba(244,250,255,0.55)";
      context.stroke();
      context.fillStyle = "#12202b";
      context.textAlign = "center";
      context.font = "bold 11px system-ui";
      context.fillText(actor.actor_id === "P06" ? "霜" : actor.actor_id === "P05" ? "5" : "主", point.x, point.y + 4);
      context.fillStyle = "#e8eef4";
      context.font = "12px system-ui";
      context.fillText(actor.label, point.x, point.y - 32);
      if (active && wallTime < dashUntil) {
        context.beginPath(); context.moveTo(point.x, point.y); context.lineTo(point.x - dashVector.x * 46, point.y - dashVector.y * 46);
        context.strokeStyle = "rgba(165, 230, 245, 0.72)"; context.lineWidth = 8; context.stroke();
      }
    }

    floatingDamageRefCleanup(floatingDamage, wallTime, context);
  } else {
    context.fillStyle = "rgba(230,240,247,.65)";
    context.font = "14px system-ui";
    context.textAlign = "center";
    context.fillText("连接本机隔离战斗服务后，训练场将在这里启动。", WORLD_WIDTH / 2, WORLD_HEIGHT / 2);
  }
  context.restore();
}

function floatingDamageRefCleanup(items: FloatingDamage[], wallTime: number, context: CanvasRenderingContext2D) {
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index];
    const elapsed = wallTime - item.bornAt;
    if (elapsed > 1150) {
      items.splice(index, 1);
      continue;
    }
    const enemyIndex = Number(item.enemyId.split("-").pop() ?? 1) - 1;
    const x = 710 + enemyIndex * 12 + Math.sin(elapsed * 0.006) * 9;
    const y = 225 - elapsed * 0.035;
    context.globalAlpha = Math.max(0, 1 - elapsed / 1150);
    context.fillStyle = item.slot === "Q" ? "#ffe0a2" : item.slot === "Passive" ? "#b9dcff" : "#ffffff";
    context.textAlign = "center";
    context.font = "bold 16px system-ui";
    context.fillText(formatNumber(item.amount), x, y);
    context.globalAlpha = 1;
  }
}
