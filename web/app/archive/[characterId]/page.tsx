import type {Metadata} from "next";

import {CharacterArchiveProfile} from "../../../features/character-archive/CharacterArchiveProfile";

export const metadata: Metadata = {
  title: "角色档案 | 游戏 AI 工作台",
};

export default async function CharacterArchiveDetailPage({
  params,
}: {
  params: Promise<{characterId: string}>;
}) {
  const {characterId} = await params;
  return <CharacterArchiveProfile characterId={characterId} />;
}
