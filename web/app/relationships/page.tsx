import type {Metadata} from "next";

import {RelationshipGraph} from "../../features/relationship-graph/RelationshipGraph";

export const metadata: Metadata = {
  title: "角色关系图谱 | 游戏 AI 工作台",
  description: "只读查看公开 Canon 已登记的人物与组织关系。",
};

export default async function RelationshipGraphPage({
  searchParams,
}: {
  searchParams: Promise<{character_id?: string | string[]}>;
}) {
  const query = await searchParams;
  const characterId = Array.isArray(query.character_id) ? query.character_id[0] : query.character_id;
  return <RelationshipGraph initialCharacterId={characterId ?? null} />;
}
