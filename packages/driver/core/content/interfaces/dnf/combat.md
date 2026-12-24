# DNF 业务契约 · combat

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/combat.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `combat.cast_skill` | 1.0 | `skillId` | 按正整数技能编号和当前技能栏绑定进行一次输入，回执的证据以当前可读的施放记录为准。 |
| action | `combat.cast_slot` | 1.0 | `slot` | 按快捷栏或已配置的技能槽位进行一次输入。实际施放、命中和消耗按可用读数判断。 |
| query | `combat.room_enemies` | 1.0 | `expectedMapIndex`、`expectedRunId`、`expectedVisitId`、`includeCareerObjects`? | 按场次、地图和访房代次读取敌人存活、位置和结算状态。可请求修炼场职业对象，缺失时保留未知。 |
| query | `combat.vigilante_state` | 1.0 | `{}` | 读取支持的普通房间内妖护使的职业状态、武器与技能冷却对照，不触发攻击。 |
