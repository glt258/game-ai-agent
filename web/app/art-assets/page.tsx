import type {Metadata} from "next";

import {ArtAssetsWorkspace} from "../../features/art-assets/ArtAssetsWorkspace";

export const metadata: Metadata = {
  title: "美术资产 | 游戏 AI 工作台",
  description: "按角色浏览、提交、审核和管理美术资产版本。",
};

export default function ArtAssetsPage() {
  return <ArtAssetsWorkspace />;
}
