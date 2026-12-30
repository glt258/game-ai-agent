import type {Metadata} from "next";

import {CombatSandbox} from "../../features/combat-sandbox/CombatSandbox";

export const metadata: Metadata = {
  title: "战斗训练场 | 游戏 AI 工作台",
  description: "使用真实键盘操作测试《沿街》角色技能事件与战斗节奏。",
};

export default function CombatSandboxPage() {
  return <CombatSandbox />;
}
