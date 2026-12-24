# DNF 业务契约 · npc

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/npc.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `npc.open_menu` | 1.1 | `npcId`、`npcRef` | 在当前城镇按唯一编号和本次对象引用打开 NPC 菜单，不移动、不自动选择。 |
| action | `npc.select_menu_option` | 1.0 | `menuRef`、`npcId`、`optionId` | 复核当前菜单所属 NPC、分类和选项后选择一次，目标窗口或业务结果另行查证。 |
| query | `npc.menu` | 1.0 | `npcId` | 核对当前 NPC 和活跃菜单，读取分类和选项编号。 |
| query | `npc.town` | 1.0 | `{}` | 读取本次城镇可辨认的 NPC 及位置，位置未知时不推断交互距离。 |
