import type {Metadata} from "next";

import {DamageCalculator} from "../../features/damage-calculator/DamageCalculator";

export const metadata: Metadata = {
  title: "战斗伤害计算器 | 游戏 AI 工作台",
  description: "使用现有实验公式比较两组战斗参数。",
};

export default function DamageCalculatorPage() {
  return <DamageCalculator />;
}
