export const CREATION_NAVIGATION = [
  {href: "/studio", label: "角色设计"},
  {href: "/skills", label: "技能设计"},
  {href: "/stories", label: "剧情设计"},
  {href: "/saved-characters", label: "我的作品"},
] as const;

export const STUDIO_NAVIGATION_GROUPS = [
  {label: "素材与资料", items: [
    {href: "/art-assets", label: "美术资产"},
    {href: "/archive", label: "角色图鉴"},
    {href: "/canon", label: "世界观资料"},
    {href: "/relationships", label: "关系图谱"},
    {href: "/characters", label: "参考角色库"},
  ]},
  {label: "战斗工具", items: [
    {href: "/reactions", label: "属性反应"},
    {href: "/calculator", label: "伤害计算器"},
    {href: "/combat-sandbox", label: "战斗训练场"},
  ]},
  {label: "设置", items: [{href: "/studio/settings", label: "模型设置"}]},
] as const;
