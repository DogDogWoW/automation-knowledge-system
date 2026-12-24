# 雾神城镇背包数据读取与核验

核对实例、构建、当前角色与城镇场景，确认实例公开的 `inventory` 面板、槽位和字段。用 `panel.read` 读取指定槽位的 `occupancy`、`itemId` 等已声明字段。仅在 `status=loaded`、角色匹配、目标槽位和所需字段齐全时采用结果。`occupancy=unknown` 不代表空槽。

同时核对背包和装备栏时，若支持，用 `panels.read` 的 `sameFrame=true` 取得同一角色的两端读数。分次读取不能作为同帧证据。涉及穿戴容器时，先从本次 `dnf.contracts` 确认 `inventory.wearable_slots` 已绑定并支持目标容器，再按公布的契约版本查询。

角色变化、未加载或读数不完整时保留未知并重新观察。读取栏位不要求先执行窗口开关，也不能据此确认窗口可见性或服务端持久化。
