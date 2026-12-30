"use client";

import Link from "next/link";
import {useSearchParams} from "next/navigation";
import {useCallback, useEffect, useState} from "react";

import {ApiClientError, apiClient} from "../../lib/api/client";
import type {CanonEntityDetailResponse} from "../../lib/api/types";
import {
  CharacterArchiveRecord,
  combatRoleLabel,
  createArchiveRecord,
  developmentStatusLabel,
  rarityLabel,
  weaponStatusLabel,
} from "./archive-model";
import styles from "./CharacterArchive.module.css";

function errorMessage(error: unknown): string {
  if (error instanceof ApiClientError) return error.payload.error.message;
  return "角色档案暂时无法读取，请返回图鉴重试。";
}

function TextField({
  label,
  value,
  emptyLabel = "尚未登记",
}: {
  label: string;
  value: string | null | undefined;
  emptyLabel?: string;
}) {
  const content = value?.trim() ? value : emptyLabel;
  return (
    <div className={styles.infoField}>
      <span>{label}</span>
      <p className={value?.trim() ? "" : styles.muted}>{content}</p>
    </div>
  );
}

function TextList({
  label,
  items,
}: {
  label: string;
  items: string[] | undefined;
}) {
  const values = (items ?? []).filter((item) => item.trim());
  return (
    <div className={styles.infoField}>
      <span>{label}</span>
      {values.length ? (
        <ul className={styles.textList}>{values.map((item) => <li key={item}>{item}</li>)}</ul>
      ) : <p className={styles.muted}>尚未登记</p>}
    </div>
  );
}

function Section({
  title,
  note,
  children,
}: {
  title: string;
  note?: string;
  children: React.ReactNode;
}) {
  return (
    <section className={styles.profileSection}>
      <div className={styles.sectionHeading}>
        <h2>{title}</h2>
        {note && <p>{note}</p>}
      </div>
      {children}
    </section>
  );
}

function StatusPill({children, kind}: {children: React.ReactNode; kind: "confirmed" | "pending" | "missing"}) {
  const className = kind === "confirmed"
    ? styles.confirmedPill
    : kind === "pending"
      ? styles.pendingPill
      : styles.missingPill;
  return <span className={className}>{children}</span>;
}

function PortraitPlaceholder({name}: {name: string}) {
  return (
    <div className={styles.detailPortrait} role="img" aria-label="暂缺角色立绘">
      <svg className={styles.portraitEmblem} viewBox="0 0 96 96" aria-hidden="true">
        <path d="M48 8 80 27v42L48 88 16 69V27L48 8Z" />
        <path d="m48 23 18 11v28L48 73 30 62V34l18-11Z" />
        <path d="M48 37v22M37 48h22" />
      </svg>
      <span className={styles.detailPortraitCaption}>立绘待补</span>
      <span className={styles.detailPortraitInitial} aria-hidden="true">{name.slice(0, 1)}</span>
    </div>
  );
}

function relationshipTypeLabel(value: string): string {
  const labels: Record<string, string> = {
    family: "家庭关系",
    colleague: "工作关系",
    friend: "朋友",
    acquaintance: "熟人",
    rival: "竞争关系",
    mentor: "指导关系",
  };
  return labels[value.toLowerCase()] ?? "人物关系";
}

function ReleaseState({record}: {record: CharacterArchiveRecord}) {
  return (
    <div className={styles.developmentRows}>
      <div><span>人物档案</span><StatusPill kind="confirmed">正式资料</StatusPill></div>
      <div><span>角色规划</span><StatusPill kind="confirmed">{developmentStatusLabel(record.releaseStatus)}</StatusPill></div>
      <div>
        <span>战斗定位</span>
        {record.combatRole
          ? <StatusPill kind="pending">待审设计 · {combatRoleLabel(record.combatRole)}</StatusPill>
          : <StatusPill kind="missing">尚未设计</StatusPill>}
      </div>
      <div><span>属性分配</span><StatusPill kind="missing">尚未分配</StatusPill></div>
      <div><span>正式技能套件</span><StatusPill kind="missing">尚未登记</StatusPill></div>
      <div><span>成长机制</span><StatusPill kind="missing">尚未设计</StatusPill></div>
    </div>
  );
}

function WeaponSection({record}: {record: CharacterArchiveRecord}) {
  const weapon = record.profile.weapon_design;
  if (!weapon) {
    return (
      <div className={styles.emptyCombatField}>
        <div><strong>专属武器</strong><StatusPill kind="missing">尚未设计</StatusPill></div>
        <p>正式角色档案中还没有登记专属武器资料。</p>
      </div>
    );
  }

  const status = weaponStatusLabel(weapon.design_status);
  const kind = weapon.design_status === "CONFIRMED" ? "confirmed" : "pending";
  return (
    <div className={styles.weaponCard}>
      <div className={styles.weaponHeading}>
        <div><span>武器 / 战斗媒介</span><h3>{weapon.name}</h3></div>
        <StatusPill kind={kind}>{status}</StatusPill>
      </div>
      <div className={styles.infoGrid}>
        <TextField label="类别" value={weapon.category} />
        <TextField label="形态" value={weapon.form} />
        <TextField label="操作方式" value={weapon.operation} />
        <TextField label="战斗表现" value={weapon.combat_expression} />
        <TextField label="特殊性质" value={weapon.special_properties} />
        <TextField label="人物关联" value={weapon.character_connection} />
        <TextField label="限制" value={weapon.limitations} />
      </div>
    </div>
  );
}

function SkillStatusSection({record}: {record: CharacterArchiveRecord}) {
  const slots = [
    ["普攻", "basic_attack"],
    ["被动", "passive"],
    ["E 技能", "e"],
    ["Q 技能", "q"],
    ["Support", "support"],
  ];

  return (
    <div className={styles.skillStatusBlock}>
      <p>正式角色档案尚未登记技能套件；待审方案在设计台单独管理，不会显示为正式技能。</p>
      <div className={styles.skillStatusGrid}>
        {slots.map(([label, key]) => (
          <div className={styles.skillStatusItem} key={key}>
            <strong>{label}</strong>
            <span>正式资料待登记</span>
          </div>
        ))}
      </div>
      <Link
        className={styles.designLink}
        href={"/skills?character_id=" + encodeURIComponent(record.id) + "&view=overview&from=archive"}
      >
        前往技能设计台 <span aria-hidden="true">↗</span>
      </Link>
    </div>
  );
}

function CharacterProfileBody({record}: {record: CharacterArchiveRecord}) {
  const profile = record.profile;
  const personality = profile.personality;
  const narrative = profile.narrative;
  const life = profile.life;
  const ability = profile.ability;
  const relationships = life?.social_connections ?? [];
  const abilityStatus = ability?.status === "none"
    ? "没有超自然能力登记"
    : ability?.status === "trained"
      ? "人物能力背景"
      : ability?.status
        ? "能力资料已记录"
        : "待确认";

  return (
    <div className={styles.profileContent}>
      <Section title="人物档案" note="展示正式角色资料中已有的人物信息。">
        <div className={styles.summaryCard}>
          <span>人物介绍</span>
          <p>{record.character.first_impression || record.summary || "人物介绍尚未登记。"}</p>
        </div>
        <div className={styles.infoGrid}>
          <TextField label="所属组织" value={record.factionName} />
          <TextField label="身份与职业" value={record.occupation} />
          <TextField label="公众印象" value={record.character.public_reputation} />
          <TextField label="工作或活动背景" value={profile.basic_profile?.workplace_or_school} />
        </div>
        <div className={styles.subsectionGrid}>
          <TextList label="性格特征" items={personality?.surface_traits} />
          <TextList label="内在特点" items={personality?.underlying_traits} />
          <TextList label="重视的事" items={personality?.values} />
          <TextList label="习惯与爱好" items={[...(personality?.habits ?? []), ...(life?.hobbies ?? [])]} />
          <TextList label="日常关注" items={life?.current_concerns} />
          <TextList label="日常节奏" items={life?.routine} />
        </div>
        <div className={styles.infoGrid}>
          <TextField label="人物主题" value={narrative?.core_theme} />
          <TextField label="个人冲突" value={narrative?.personal_conflict} />
          <TextField label="成长方向" value={narrative?.growth_direction} />
          <TextField label="人物能力状态" value={abilityStatus} />
        </div>
        {ability?.rule && (
          <div className={styles.summaryCard}>
            <span>已有能力背景</span>
            <p>{ability.rule}</p>
            {ability.limitation && <p className={styles.limitation}>限制：{ability.limitation}</p>}
          </div>
        )}
      </Section>

      <Section title="人物关系" note="只展示角色资料中已经登记的关系。">
        {relationships.length ? (
          <div className={styles.relationshipGrid}>
            {relationships.map((relationship, index) => (
              <article className={styles.relationshipCard} key={relationship.type + ":" + index}>
                <div>
                  <strong>{relationshipTypeLabel(relationship.type)}</strong>
                  {relationship.target_character_id && (
                    <Link href={"/archive/" + encodeURIComponent(relationship.target_character_id)}>
                      查看相关角色
                    </Link>
                  )}
                </div>
                <p>{relationship.description}</p>
              </article>
            ))}
          </div>
        ) : (
          <div className={styles.emptySection}>暂无已登记的人物关系。</div>
        )}
      </Section>

      <Section title="战斗资料" note="正式确认、待审设计和未登记内容分别标注。">
        <div className={styles.combatOverview}>
          <div className={styles.combatFact}>
            <span>稀有度</span>
            <StatusPill kind={record.rarity ? "confirmed" : "missing"}>{rarityLabel(record.rarity)}</StatusPill>
          </div>
          <div className={styles.combatFact}>
            <span>属性</span>
            <StatusPill kind="missing">尚未分配</StatusPill>
          </div>
          <div className={styles.combatFact}>
            <span>战斗职业</span>
            {record.combatRole
              ? <StatusPill kind="pending">待审 · {combatRoleLabel(record.combatRole)}</StatusPill>
              : <StatusPill kind="missing">尚未设计</StatusPill>}
          </div>
          <div className={styles.combatFact}>
            <span>角色开发状态</span>
            <StatusPill kind="confirmed">{developmentStatusLabel(record.releaseStatus)}</StatusPill>
          </div>
        </div>
        <WeaponSection record={record} />
        <div className={styles.subsectionHeading}>
          <h3>技能资料</h3>
          <StatusPill kind="missing">尚无正式技能套件</StatusPill>
        </div>
        <SkillStatusSection record={record} />
        <div className={styles.growthNote}>
          <span>成长机制</span>
          <p>正式角色档案中尚未登记成长机制。</p>
        </div>
        {record.profile.combat?.notes && (
          <div className={styles.pendingNote}>
            <div><strong>战斗设计备注</strong><StatusPill kind="pending">待审设计</StatusPill></div>
            <p>{record.profile.combat.notes}</p>
          </div>
        )}
      </Section>

      <Section title="开发状态" note="人物档案已确认，不代表战斗设计已经定稿。">
        <ReleaseState record={record} />
      </Section>
    </div>
  );
}

export function CharacterArchiveProfile({characterId}: {characterId: string}) {
  const params = useSearchParams();
  const [record, setRecord] = useState<CharacterArchiveRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const detail: CanonEntityDetailResponse = await apiClient.getCanonEntity(characterId);
      if (detail.entity_type !== "character") {
        throw new Error("The selected Canon record is not a character.");
      }
      const summary = {
        entity_id: detail.entity_id,
        entity_type: detail.entity_type,
        name: detail.name,
        aliases: detail.aliases,
        summary: detail.summary,
        tags: detail.tags,
        relation_count: detail.relationships.length,
        visibility: detail.visibility,
        playable: detail.sections.character?.profile.gameplay?.playable ?? null,
        rarity: detail.sections.character?.profile.gameplay?.rarity ?? null,
      };
      setRecord(createArchiveRecord(summary, detail));
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, [characterId]);

  useEffect(() => {
    void Promise.resolve().then(() => load());
  }, [load]);

  return (
    <main className={styles.profileShell}>
      <Link className={styles.backLink} href={params.size ? "/archive?" + params.toString() : "/archive"}>← 返回角色图鉴</Link>
      {loading && <div className={styles.statePanel} role="status">正在读取人物档案…</div>}
      {!loading && error && (
        <div className={styles.errorPanel} role="alert">
          <div><strong>角色档案暂时无法打开</strong><p>{error}</p></div>
          <button className={styles.secondaryButton} onClick={() => void load()}>重试</button>
        </div>
      )}
      {!loading && !error && record && (
        <>
          <header className={styles.profileHero}>
            <PortraitPlaceholder name={record.name} />
            <div className={styles.profileHeroBody}>
              <p className={styles.kicker}>正式角色档案</p>
              <h1>{record.name || "未命名角色"}</h1>
              {record.aliases.length > 0 && <p className={styles.aliases}>{record.aliases.join(" · ")}</p>}
              <p className={styles.profileIntro}>{record.summary || "人物介绍尚未登记。"}</p>
              <div className={styles.heroFacts}>
                <StatusPill kind={record.rarity ? "confirmed" : "missing"}>{rarityLabel(record.rarity)}</StatusPill>
                <StatusPill kind="confirmed">{developmentStatusLabel(record.releaseStatus)}</StatusPill>
                {record.factionName && <span className={styles.heroOrganization}>{record.factionName}</span>}
              </div>
              <div className={styles.profileActions}>
                {record.factionId && record.factionName && (
                  <Link className={styles.textLink} href={"/canon/" + encodeURIComponent(record.factionId)}>
                    查看所属组织
                  </Link>
                )}
                <Link
                  className={styles.textLink}
                  href={"/relationships?character_id=" + encodeURIComponent(record.id)}
                >
                  查看人物关系
                </Link>
                <Link
                  className={styles.designLink}
                  href={"/skills?character_id=" + encodeURIComponent(record.id) + "&view=overview&from=archive"}
                >
                  打开技能设计台 <span aria-hidden="true">↗</span>
                </Link>
              </div>
            </div>
          </header>
          <CharacterProfileBody record={record} />
        </>
      )}
    </main>
  );
}
