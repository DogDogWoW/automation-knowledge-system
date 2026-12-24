# DNF 业务契约 · loot

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/loot.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| query | `loot.room_items` | 1.0 | `expectedMapIndex`、`expectedRunId`、`expectedVisitId`? | 读取当前掉落、拾取候选及原生选中项。候选和消失均不证明已拾取，采样年龄单位为毫秒。 |
