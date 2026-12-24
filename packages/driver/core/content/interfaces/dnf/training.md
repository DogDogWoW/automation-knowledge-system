# DNF 业务契约 · training

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/training.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `training.clear` | 1.0 | `node` | 使用当前修炼场面板已列出的可用按钮清除当前召唤物。仅投递一次，效果另行核对。 |
| action | `training.reset_skill_cooldown` | 1.0 | `node` | 使用当前修炼场面板已列出的可用按钮重置技能冷却。仅投递一次，效果另行核对。 |
| action | `training.return_to_town` | 1.0 | `node` | 使用当前修炼场面板已列出的可用按钮发起修炼场返城。仅投递一次，效果另行核对。 |
| action | `training.select_health` | 1.0 | `character`、`index`?、`percent`、`visitId` | 按百分比选择训练生命选项，重复项须提供对应索引。控件确认不能证明实际生命变化。 |
| action | `training.select_monster` | 1.0 | `character`、`monsterId`、`visitId` | 仅选择支持的修炼怪物并核对回读，不召唤、不攻击。 |
| action | `training.set_critical` | 1.0 | `character`、`checked`、`visitId` | 勾选或取消最大暴击选项。复选框状态不能证明战斗暴击结果。 |
| action | `training.summon` | 1.0 | `node` | 使用当前修炼场面板已列出的可用按钮召唤当前选定的训练目标。仅投递一次，效果另行核对。 |
| query | `training.buff` | 1.0 | `{}` | 在空闲状态读取技能 115 的效果、状态条目及图标，不施放技能。 |
| query | `training.critical` | 1.0 | `{}` | 读取最大暴击复选框及可用性，不改变勾选。 |
| query | `training.cutting_shadow` | 1.0 | `{}` | 读取斩影技当前目标、候选和实际命中序列，保留重复接触与不可读项。 |
| query | `training.health` | 1.0 | `{}` | 读取玩家生命比例选择器及可用选项，不更改当前选择。 |
| query | `training.monster` | 1.0 | `{}` | 读取修炼场当前怪物选项，不展开选择器，不召唤。 |
| query | `training.panel` | 1.0 | `{}` | 按需读回修炼场面板、控件、职业、武器、冷却及伤害统计。未激活时给出原因，未知读数不作零值处理。 |
| query | `training.shortcut_icons` | 1.0 | `{}` | 读取技能页、快捷图标、魔法值、形态、能量及移动状态。 |
| query | `training.skill_objects` | 1.0 | `skillId` | 读取训练房指定技能对应对象族的归属、位置、动画和状态。未读到有效表时返回未知。 |
| query | `training.tp` | 1.0 | `{}` | 在空闲状态读取 TP 参数列、防御及觉醒选择。数值为技能系数，不代表实际伤害。 |
