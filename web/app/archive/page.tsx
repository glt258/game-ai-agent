import type {Metadata} from "next";
import {Suspense} from "react";

import {CharacterArchive} from "../../features/character-archive/CharacterArchive";

export const metadata: Metadata = {
  title: "角色图鉴 | 游戏 AI 工作台",
  description: "只读浏览正式角色档案。",
};

export default function CharacterArchivePage() {
  return <Suspense fallback={<p role="status">正在读取角色档案…</p>}><CharacterArchive /></Suspense>;
}
