# Story Canon and StoryState v0.1

## 1. Vertical Slice

`story_after_the_show_001`（《散场之后》）是第一个 Narrative Runtime
vertical slice。重写后的故事从玩家收到南栈某小剧场的「我们剧场好像闹鬼了？」委托开始，围绕旧布景自行重现过去舞台片段展开。正式委托文案保存在 Story Canon；故事包含五幕、局部异常体「换景客」和余弦与 Milo 的有限关系变化。

当前故事对应的 Case / Incident 为：

- `incident_nanzhan_theater_reenactment_001`
- `case_nanzhan_theater_anomaly_investigation_001`

旧版 `incident_nanzhan_postshow_route_conflict_001` 与
`case_nanzhan_postshow_coordination_001` 保留为 `historical` 注册记录，彼此关系仍然双向，但已从本 Story 的 `story_refs` 中解除。普通散场动线事故不再是新版故事的前置事件或核心事实。

Incident 是本故事中具体发生的剧场舞台异常；Case 是受理并调查该异常的工作单元。两者拥有不同 ID、不同 active set 和不同 assignment map，不能互换。

## 2. Layer boundaries

`data/stories/story_canon.yaml` 保存客观、instance-level Story 事实，并为本轮 Case / Incident 提供 `story_refs` 证据。Case / Incident 中的 generic `lore_refs` 只说明制度背景，不声称旧 Lore 已经描述本次事故。

`data/stories/story_definitions.yaml` 保存节点、合法 transition 和白名单 effects，回答“这段剧情如何推进”。

`StoryState` 保存单次 playthrough 的当前位置、已完成节点、active Case / Incident、明确的角色运行时 assignments 与 flags，回答“这次推进到了哪里”。它不保存静态角色身份、Canon 内容或权限结论。

## 3. Deterministic runtime

Story v0.1 是五节点单线图，依次对应接收委托、异常调查、舞台分歧、最后一次换景和剧场恢复。相同 StoryDefinition、initial state 和 transition sequence 必须产生语义相同的 StoryState。Runtime 不使用 LLM、随机数、网络或任意代码执行。

Story Canon 保存完整五幕叙事、对白和 Boss 遭遇设计；当前 Runtime 只推进五个线性节点、激活 Case / Incident、记录唐栖的 Case assignment 并设置结局 flags。具体探索谜题、战斗阶段、场景互动和对白播放尚未由 Runtime 实现。

允许的 effects 只有：

- `activate_incident`
- `activate_case`
- `assign_character_to_incident`
- `assign_character_to_case`
- `unassign_character_from_incident`
- `unassign_character_from_case`
- `set_story_flag`
- `complete_node`

Effect payload 使用严格字段白名单。错误 current node、unknown transition、unknown reference、向 inactive 对象赋值或 permission-like flag 都产生明确 Domain Error。

Assignments 使用集合语义；重复 assign 不会产生重复值。每次 transition 返回新 StoryState，不原地修改输入。

## 4. Serialization and restore

`StoryState.to_dict()` 对集合和 mapping keys 做稳定排序。`StoryRuntime.restore()` 通过严格 schema 恢复并重新验证 Story、Node、Case、Incident、Character 和 active-assignment invariants。未知字段不会被静默保留。

序列化形状固定为以下 mapping；八个字段都必须存在，且所有 field name 必须是字符串：

```json
{
  "story_id": "non-empty-story-id",
  "current_node_id": "non-empty-node-id",
  "completed_node_ids": ["node-id"],
  "active_case_ids": ["case-id"],
  "active_incident_ids": ["incident-id"],
  "character_case_assignments": {
    "character-id": ["case-id"]
  },
  "character_incident_assignments": {
    "character-id": ["incident-id"]
  },
  "story_flags": {
    "flag-name": true
  }
}
```

`to_dict()` 总是输出排序后的数组和 mapping；空 ID 集合输出 `[]`，空 assignment 条目不输出。构造 `StoryState` 或 restore 时，三个 ID 字段及 assignment value 可接受 `list`、`tuple`、`set`、`frozenset`，但每个元素必须是非空字符串；重复值按集合语义合并。`story_flags` 的 value 只能是 `bool`、`str` 或 `int`，显式 `None` 不会被当作默认值。

payload 形状、ID 集合、assignment、story flag、runtime state 类型和初始 story ID 的输入边界错误统一抛出 `StoryStateValidationError`，不会泄露 Python 原生 `TypeError` 或 `AttributeError`。合法但未注册的字符串 story ID 仍抛出 `UnknownStoryError`。

这个 round trip 为未来 Save System 与 Agent Memory 提供确定性基础，但本轮没有实现这些系统。

## 5. Runtime Assignment is not Character Identity

唐栖在玩家接受委托后得到 runtime case assignment；新版故事不向任何角色分配 Incident。余弦是剧场表演者和舞台工作人员，Milo 是设备维护人员；他们的故事参与不等于 Incident assignment，因此不会从 StoryState 获得 `active_incidents`。纪衡不是新版故事的必需登场角色，也没有被分配到本 Story。

玩家主角是接单、调查、现场判断、交互和战斗的主要行动者。其正式身份现登记在独立的 `characters/player_protagonist.yaml`，稳定 ID 为 `player_defined_protagonist`，不创建普通 Character ID。Story Canon 的 `player_entity_id` 指向该独立资料；`player_identity_integration: deferred` 仅表示 StoryState / Character assignment 尚未建模为普通角色 assignment。

## 6. Knowledge trust boundary

`KnowledgeContextProvider` 只做两项映射：

- character Case assignments → `KnowledgeContext.active_cases`
- character Incident assignments → `KnowledgeContext.active_incidents`

Provider 不从 occupation、faction、tags、witness 或 story flags 推断 role、responsibility、authorization、project 或权限，也不返回 ALLOW / DENY。

纪衡即使拥有本次 `active_incidents`，仍不具备 knowledge_rule_027 所需的 division_015、`department_training` 或 `incident_professional_lead` Subject，因此访问 `lore_027` 仍然 DENY。他的现场 assignment 也没有被 Canon 为该 Lore 的内部复盘 assignment。

唐栖即使拥有本次 `active_cases`，仍不具备 knowledge_rule_005 所需的 faction/division Subject；本 Case 也没有被纳入 Lore 005 的跨行业能力评级研究语料，因此访问 `lore_005` 仍然 DENY。

StoryState 拒绝 `allow_lore`、`grant_knowledge`、`can_access`、`permission`、`authorization`、`responsibility`、`role` 和 `project` 等权限或静态身份字段。LLM 与 caller 都不能通过 StoryState 直接决定访问权。

## 7. Ability boundaries

本故事不包含普通散场事故、轻伤处置或纪衡的现场任务。余弦使用现实参照点帮助相关者辨认注意和站位，不控制思想、强迫移动、跨越距离或改变空间；异常布景可独立移动，参照点与旧走位重合只可能间接加强局部响应。Milo 仅在理解兼容连接并亲自正确扣合后短时稳定同类连接，不会自动维修或切断异偏。唐栖只通过亲自走通并确认过的现实节点形成短行动链，不是万能导航或全知调查者。

## 8. Knowledge Scope impact

本 Story 新增的 Case / Incident 与 Lore 005、022、027、032 所述对象都没有 Canon 同一关系。相关 scope bindings 继续 unresolved，values 保持为空。Coverage 仍为 9 / 32（28.12%）；coverage 不是 KPI。

## 9. Deferred work

本轮未实现 NPC / Quest Agent、Belief、Rumor、RAG、Embedding、Vector DB、branching narrative、dialogue playback、Agent Memory 或 LLM planning。独立玩家身份资料已正式入库，但它不成为普通 Character assignment，也不扩展 StoryState 的身份权限。对白和探索、Boss 机制只作为故事创作内容入库，不代表已实现游戏关卡。后续委托流程留给未来 Story slice。

## 10. 《第零号出口》主线序章

`story_zero_exit_prologue_001` 是独立于 `story_after_the_show_001` 的玩家主线序章，按五节点线性推进。故事顺叙并从灾难正在发生的现场开始；地点、机制、伤亡等未批准的具体细节仍保留在候选稿中：

1. `node_zero_exit` — 玩家直接进入灾难现场，按事件发生顺序参与主角现场协作；个人所见、判断、他人说法和官方核实事实分开。
2. `node_linzhou_clue` — 主角因怀疑临洲线索相关而主动赴临洲，并提交补充材料。
3. `node_official_review` — 市应急局依法核验；现有证据无法确认关联，主角不获得特殊档案或执法权限。
4. `node_association_referral` — 主角通过协理人联合会的合法推荐渠道联系事务所；玩家在职业推荐介绍函的本人签名环节输入并签署姓名，姓名保存于既有 `player_defined_protagonist.identity.name.value`。
5. `node_office_onboarding` — 主角到达事务所门前，唐栖开门欢迎；这是本 Story 的终端节点。主角不跨进事务所、不办理正式报到、不开始委托。正式报到属于后续任务；具体后续 Story ID 尚未登记。

完成状态以 StoryState 的终端节点表示：`current_node_id=node_office_onboarding`，其正式含义是“唐栖开门欢迎”；状态不再包含 `office_formal_onboarding_complete`。保留 flags：`linzhou_link_status=unconfirmed`、`lawful_material_channel_available=true`、`association_referral_used=true`、`zero_exit_investigation_open=true`。玩家姓名属于独立主角资料，不写入 StoryState；`player_identity_integration: deferred` 仍只表示 StoryState 不做普通 Character 身份/assignment 集成。Story Loader 读取正式剧情描述与姓名时点，但当前 Runtime 没有对白播放或姓名输入 UI。Story 没有 Case / Incident 引用；旧灾难的地点、机制及参与组织未确认，不能虚构关联方以满足注册表字段。
