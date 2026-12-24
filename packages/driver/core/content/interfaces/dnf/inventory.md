# DNF 业务契约 · inventory

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/inventory.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `inventory.use_shortcut` | 1.0 | `expectedItemId`、`slot` | 核对角色、快捷格与物品编号后使用一次快捷物品，消耗和效果需另行读回。 |
| query | `inventory.pet_slots` | 1.0 | `limit`?、`offset`?、`slots`? | 按 pet:序号指定宠物格，或以 offset、limit 分页。两种方式互斥，未加载时槽位总数和续页偏移为空。 |
| query | `inventory.wearable_slots` | 1.1 | `container` | 按指定穿戴容器读取角色、背包和穿戴区。容器内分区独立，未知槽位不能当作空槽，符文取下后按实际落点核验。 |
| query | `inventory.window_state` | 1.0 | `{}` | 读取城镇背包开关和当前引用，原生状态不可读时保留空值。 |
