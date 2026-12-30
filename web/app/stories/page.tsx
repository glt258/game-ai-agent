import type {Metadata} from "next";
import {StoryDesigner} from "../../features/story-designer/StoryDesigner";

export const metadata: Metadata = {
  title: "剧情设计 | 游戏 AI 工作台",
  description: "编排任务场景，查阅设定，保存和回看本地剧情草稿。",
};

export default function StoriesPage() {
  return <StoryDesigner />;
}
