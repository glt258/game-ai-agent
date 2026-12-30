import type {Metadata} from "next";

import {ElementReactionGuide} from "../../features/element-reaction-guide/ElementReactionGuide";

export const metadata: Metadata = {
  title: "属性反应速查 | 游戏 AI 工作台",
  description: "只读查看现有属性分类、反应提案和六职业设计边界。",
};

export default function ElementReactionGuidePage() {
  return <ElementReactionGuide />;
}
