"use client";

import {useCallback, useEffect, useMemo, useRef, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CombatDesignGuideResponse} from "../../lib/api/types";
import {COMBAT_IDENTITY_LABELS} from "../combat-designer/combat-labels";
import styles from "./ElementReactionGuide.module.css";

type ReactionRecord = CombatDesignGuideResponse["reactions"][number];
type ProfessionRecord = CombatDesignGuideResponse["professions"][number];

function pairKey(firstId: string, secondId: string): string {
  return [firstId, secondId].sort().join("|");
}

function attributeName(id: string): string {
  return COMBAT_IDENTITY_LABELS.element[id] ?? "待确认";
}

function professionName(id: string): string {
  return COMBAT_IDENTITY_LABELS.combat_profession[id] ?? "待确认";
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiClientError) return error.payload.error.message;
  return "暂时无法读取战斗设计资料，请检查 Studio 服务后重试。";
}

function ReactionStatus({proposal}: {proposal: ReactionRecord["proposal"]}) {
  return proposal
    ? <span className={styles.proposalStatus}>提案待评审</span>
    : <span className={styles.historyStatus}>历史实验 · 无独立提案</span>;
}

function AttributeLabel({id}: {id: string}) {
  return (
    <span className={styles.attributeLabel}>
      <span className={styles.attributeSwatch} data-attribute={id} aria-hidden="true" />
      <span>{attributeName(id)}</span>
    </span>
  );
}

function Matrix({
  guide,
  selectedId,
  onSelect,
}: {
  guide: CombatDesignGuideResponse;
  selectedId: string | null;
  onSelect: (record: ReactionRecord, cell: HTMLButtonElement) => void;
}) {
  const attributeOrder = Object.keys(COMBAT_IDENTITY_LABELS.element)
    .filter((id) => id !== "unresolved");
  const attributes = [...guide.attributes].sort(
    (left, right) => attributeOrder.indexOf(left.id) - attributeOrder.indexOf(right.id),
  );
  const reactionsByPair = useMemo(
    () => new Map(guide.reactions.map((record) => [pairKey(record.elements[0], record.elements[1]), record])),
    [guide.reactions],
  );

  return (
    <div className={styles.matrixScroller}>
      <table className={styles.matrix} aria-label="六属性反应组合矩阵">
        <thead>
          <tr>
            <th scope="col"><span className={styles.matrixCorner}>组合</span></th>
            {attributes.map((attribute) => (
              <th scope="col" key={attribute.id}>
                <AttributeLabel id={attribute.id} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {attributes.map((rowAttribute) => (
            <tr key={rowAttribute.id}>
              <th scope="row"><AttributeLabel id={rowAttribute.id} /></th>
              {attributes.map((columnAttribute) => {
                if (rowAttribute.id === columnAttribute.id) {
                  return <td key={columnAttribute.id}><span className={styles.diagonalCell}>同属性</span></td>;
                }
                const reaction = reactionsByPair.get(pairKey(rowAttribute.id, columnAttribute.id));
                if (!reaction) {
                  return <td key={columnAttribute.id}><span className={styles.unlistedCell}>未登记</span></td>;
                }
                const proposedName = reaction.proposal?.name;
                const cellName = proposedName ?? "待定";
                const label = attributeName(rowAttribute.id) + "与" + attributeName(columnAttribute.id);
                const selected = reaction.id === selectedId;
                return (
                  <td key={columnAttribute.id}>
                    <button
                      type="button"
                      className={[
                        styles.matrixCell,
                        reaction.proposal ? styles.proposedCell : styles.genericCell,
                        selected ? styles.selectedCell : "",
                      ].filter(Boolean).join(" ")}
                      data-testid={"reaction-cell-" + rowAttribute.id + "-" + columnAttribute.id}
                      aria-label={"查看" + label + "组合：" + (proposedName ?? "暂无独立提案")}
                      aria-pressed={selected}
                      onClick={(event) => onSelect(reaction, event.currentTarget)}
                    >
                      <span>{cellName}</span>
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ReactionDetail({
  guide,
  reaction,
}: {
  guide: CombatDesignGuideResponse;
  reaction: ReactionRecord;
}) {
  const first = reaction.elements[0];
  const second = reaction.elements[1];
  const proposal = reaction.proposal;
  return (
    <section className={styles.detailPanel} aria-labelledby="reaction-detail-title">
      <div className={styles.detailEyebrow}>
        <span>反应资料</span>
        <ReactionStatus proposal={proposal} />
      </div>
      <div className={styles.pairTitle}>
        <AttributeLabel id={first} />
        <span className={styles.pairPlus} aria-hidden="true">+</span>
        <AttributeLabel id={second} />
      </div>
      <h2 id="reaction-detail-title" tabIndex={-1}>{proposal?.name ?? "暂无独立反应提案"}</h2>

      {proposal ? (
        <>
          <div className={styles.directionLine}>
            <span>设计方向</span>
            <strong>{proposal.design_direction}</strong>
          </div>
          <div className={styles.detailField}>
            <h3>触发条件</h3>
            <p>{guide.reaction_summary.common_trigger_condition}</p>
          </div>
          <div className={styles.detailField}>
            <h3>属性消耗</h3>
            <p>{proposal.consumption}</p>
          </div>
          <div className={styles.effectCallout}>
            <span>候选效果</span>
            <p>{proposal.candidate_effect}</p>
          </div>
          <div className={styles.detailField}>
            <h3>适用范围与限制</h3>
            <p>{proposal.boundaries}</p>
          </div>
          <div className={styles.pendingNumber}>
            正式伤害、削韧、持续时间、冷却及其他数值：待定。
          </div>
        </>
      ) : (
        <>
          <div className={styles.noProposal}>
            <strong>没有独立反应设计</strong>
            <p>当前资料只记录了共用历史实验夹具，没有为这组属性确定专属名称、触发效果或适用场景。</p>
          </div>
          <div className={styles.detailField}>
            <h3>触发条件</h3>
            <p>正式触发条件待定。历史实验配置不作为当前玩法规则。</p>
          </div>
          {reaction.prototype_summary && (
            <div className={styles.detailField}>
              <h3>历史实验记录</h3>
              <p>{reaction.prototype_summary}</p>
            </div>
          )}
          <div className={styles.pendingNumber}>
            独立效果、适用场景与正式数值：待定。
          </div>
        </>
      )}

      <details className={styles.evidenceDetails}>
        <summary>状态与来源</summary>
        <p>当前记录状态：{proposal ? "设计提案，待人工评审" : "历史实验夹具，无独立提案"}。</p>
        <p>{reaction.experiment_summary}</p>
        <p>正式反应规则数：{guide.reaction_summary.confirmed_rule_count}。</p>
      </details>
    </section>
  );
}

function ProfessionCard({profession}: {profession: ProfessionRecord}) {
  return (
    <article className={styles.professionCard}>
      <div className={styles.professionHeading}>
        <span className={styles.professionMark} data-profession={profession.id} aria-hidden="true">
          {profession.name.slice(0, 1)}
        </span>
        <div>
          <h3>{professionName(profession.id)}</h3>
          <span className={styles.confirmedStatus}>职业名称已确认</span>
        </div>
      </div>
      <p className={styles.professionPursuit}>{profession.player_pursuit ?? "定位提案待补充。"}</p>
      <div className={styles.professionDuty}>
        <span>基本职责 · 提案待评审</span>
        <p>{profession.basic_mechanic_definition ?? "职责提案待补充。"}</p>
      </div>
      <details className={styles.evidenceDetails}>
        <summary>循环与边界</summary>
        {profession.complete_loop && <p>{profession.complete_loop}</p>}
        {profession.design_limits.length > 0 && (
          <ul>{profession.design_limits.map((limit) => <li key={limit}>{limit}</li>)}</ul>
        )}
      </details>
    </article>
  );
}

export function ElementReactionGuide() {
  const [guide, setGuide] = useState<CombatDesignGuideResponse | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selectedCell = useRef<HTMLButtonElement | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setGuide(await apiClient.getCombatDesignGuide());
      setSelectedId(null);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(() => load());
  }, [load]);

  const reactionsById = useMemo(
    () => new Map(guide?.reactions.map((reaction) => [reaction.id, reaction]) ?? []),
    [guide],
  );
  const defaultReaction = guide?.reactions.find((reaction) => reaction.proposal) ?? guide?.reactions[0] ?? null;
  const selectedReaction = selectedId ? reactionsById.get(selectedId) ?? null : defaultReaction;
  const professionOrder = Object.keys(COMBAT_IDENTITY_LABELS.combat_profession)
    .filter((id) => id !== "unresolved");
  const professions = guide?.professions.slice().sort(
    (left, right) => professionOrder.indexOf(left.id) - professionOrder.indexOf(right.id),
  ) ?? [];

  return (
    <main className={styles.guideShell}>
      <header className={styles.guideHeader}>
        <div>
          <p className={styles.kicker}>战斗百科 · COMBAT FIELD GUIDE</p>
          <h1>属性反应速查</h1>
          <p className={styles.intro}>查询六属性的组合提案与历史实验记录；矩阵状态不会把实验结果当成正式规则。</p>
        </div>
        <span className={styles.readOnlyMark}>只读资料</span>
      </header>

      {!loading && !error && guide && (
        <>
          <section className={styles.statusStrip} aria-label="资料状态说明">
            <span className={styles.confirmedStatus}>六属性名称与 ID 已确认</span>
            <span className={styles.proposalStatus}>六种反应提案 · 待评审</span>
            <span className={styles.historyStatus}>15 条历史实验记录 · 非正式规则</span>
            <span className={styles.pendingNumber}>正式反应数值：待定</span>
          </section>

          <section className={styles.reactionSection} aria-labelledby="matrix-title">
            <div className={styles.sectionHeading}>
              <div>
                <p className={styles.kicker}>REACTION MATRIX</p>
                <h2 id="matrix-title">属性组合矩阵</h2>
              </div>
              <div className={styles.matrixLegend}>
                <span><i className={styles.legendProposal} />当前提案</span>
                <span><i className={styles.legendHistory} />无独立提案</span>
              </div>
            </div>
            <div className={styles.reactionLayout}>
              <div className={styles.matrixCard}>
                <Matrix
                  guide={guide}
                  selectedId={selectedReaction?.id ?? null}
                  onSelect={(reaction, cell) => {
                    selectedCell.current = cell;
                    setSelectedId(reaction.id);
                    // In the stacked layout the selected result can be entirely below the fold.
                    if (window.matchMedia("(max-width: 1160px)").matches) {
                      requestAnimationFrame(() => {
                        const title = document.getElementById("reaction-detail-title");
                        title?.focus({preventScroll: true});
                        title?.scrollIntoView({block: "center"});
                      });
                    }
                  }}
                />
                <p className={styles.matrixNote}>
                  6 个异属性组合有待评审提案，其余 9 组只有历史通用实验记录；同属性不计入 15 组异属性组合。
                </p>
              </div>
              {selectedReaction && <ReactionDetail guide={guide} reaction={selectedReaction} />}
              {selectedId && <button type="button" className={styles.backToMatrix} onClick={() => {
                selectedCell.current?.focus({preventScroll: true});
                selectedCell.current?.scrollIntoView({block: "center", inline: "nearest"});
              }}>返回组合矩阵</button>}
            </div>
          </section>

          <section className={styles.professionSection} aria-labelledby="profession-title">
            <div className={styles.sectionHeading}>
              <div>
                <p className={styles.kicker}>SIX PROFESSIONS</p>
                <h2 id="profession-title">六职业定位与基本职责</h2>
              </div>
              <span className={styles.proposalStatus}>机制提案待人工评审</span>
            </div>
            <p className={styles.professionNote}>
              职业名称与稳定 ID 已确认；以下定位和职责来自设计提案，不代表已批准的技能映射或正式战斗循环。
            </p>
            <div className={styles.professionGrid}>
              {professions.map((profession) => (
                <ProfessionCard key={profession.id} profession={profession} />
              ))}
            </div>
          </section>
        </>
      )}

      {loading && <div className={styles.statePanel} role="status">正在读取战斗设计资料…</div>}
      {!loading && error && (
        <div className={styles.errorPanel} role="alert">
          <div><strong>属性反应资料暂时无法打开</strong><p>{error}</p></div>
          <button type="button" onClick={() => void load()}>重试</button>
        </div>
      )}
    </main>
  );
}
