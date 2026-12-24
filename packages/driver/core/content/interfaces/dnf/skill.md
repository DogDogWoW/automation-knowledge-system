# DNF 业务契约 · skill

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/skill.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `skill.confirm_learn` | 1.1 | `allowUnknownCost`、`character`、`expectedLevel`、`skillId`、`targetLevel`、`windowRef` | 只确认本次普通学习打开并绑定的提示。核对原正式等级、唯一的一级升降及对未知费用的授权，独立读取正式等级。 |
| action | `skill.decrease_draft` | 1.1 | `level`、`skillId`、`windowRef` | 核对当前窗口、所选技能和草稿等级，使用原生等级编辑器降低一级。不提交、不确认。 |
| action | `skill.increase_draft` | 1.0 | `level`、`skillId`、`windowRef` | 为指定技能增加一级待提交草稿，不提交学习。 |
| action | `skill.learn` | 1.1 | `allowUnknownCost`、`character`、`expectedLevel`、`skillId`、`targetLevel`、`windowRef` | 提交唯一的一级升降，可能直接生效或停在新提示。只接受显式授权的未知普通学习费用，不代为确认。 |
| action | `skill.move_shortcut` | 1.1 | `character`、`level`、`page`、`skillId`、`sourceSlot`、`targetLevel`?、`targetSkillId`?、`targetSlot`、`windowRef` | 未指定目标技能时只向空槽移动。交换须同时明确当前目标技能与等级，拖放一次并核对两端技能、等级及释放。 |
| action | `skill.scroll_grid` | 1.0 | `position`、`windowRef` | 滚动当前技能网格至指定位置，复核原窗口与位置。操作后须重新读取网格。 |
| action | `skill.select` | 1.0 | `level`、`skillId`、`windowRef` | 选中指定技能，核对窗口与当前界面等级。 |
| query | `skill.grid` | 1.0 | `{}` | 读取当前窗口的技能、界面等级和待提交变更。等级来源见 scope.levelSource，草稿等级不证明已正式学习。 |
| query | `skill.learned` | 1.0 | `skillId` | 读取指定技能的当前正式等级，独立于技能窗口和未提交草稿。 |
| query | `skill.learned_list` | 1.0 | `skillId`? | 读取当前技能页已学技能，可按编号过滤。冷却毫秒数与快捷栏、指令按键均允许独立未知。 |
| query | `skill.learning` | 1.0 | `{}` | 读取单项学习草稿、当前确认框及其归属、相关任务窗口。只用 ready 为真时的 windowRef 执行对应阶段。费用无法核实时保留 null。 |
| query | `skill.shortcut_state` | 1.0 | `{}` | 一次读取快捷栏和拖动界面状态。以当前页、指定起止槽、来源等级及窗口引用核对操作，缺失读数保留未知。 |
| query | `skill.shortcuts` | 1.0 | `{}` | 读取当前快捷栏页及可核实的技能信息。 |
