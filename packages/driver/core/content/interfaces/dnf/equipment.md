# DNF 业务契约 · equipment

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/equipment.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `equipment.change_worn_item` | 1.1 | `bagItemId`、`bagSlot`、`characterId`、`container`、`wornItemId`、`wornSlot` | 按当前角色、容器、部位和两端预期模板执行一次穿戴、卸下或互换。空端必须显式传 null，同模板拒绝。符文卸下用 bagSlot=0 且 bagItemId=null，回包落点另行核验。 |
