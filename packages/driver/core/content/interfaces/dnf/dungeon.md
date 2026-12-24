# DNF 业务契约 · dungeon

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/dungeon.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `dungeon.enter_selected` | 1.0 | `acceptUnverifiedCost`、`difficultyIndex`、`dungeonId` | 复核当前选中的副本与难度后提交入场。须明确接受无法独立报价的原生消耗，是否已进首房须另查。 |
| action | `dungeon.enter_selected` | 1.1 | `acceptUnverifiedCost`、`difficultyIndex`、`dungeonId` | 复核唯一已选副本和 0–5 难度序号，明确接受未核价消耗后单次申请进入。通过房间查询独立核对入场。 |
| action | `dungeon.move_room` | 1.0 | `direction`?、`expectedMapIndex`、`expectedRunId`、`expectedVisitId`、`timeoutMs`? | 按当前真实出口逐段步行。可指定方向，省略时排除原路。原单可停止，只有同一战局下一访房、目标房格和加载回执共同证明换房。 |
| action | `dungeon.select_by_id` | 1.0 | `difficultyIndex`、`dungeonId` | 在当前选图界面按副本编号和难度选择同一有效候选。难度序号从零开始，不提交入场。 |
| action | `dungeon.select_by_id` | 1.1 | `difficultyIndex`、`dungeonId` | 在当前候选中按唯一副本编号选择 0–5 难度序号并读回，不申请进入。 |
| action | `dungeon.test_clear_room` | 1.0 | `expectedMapIndex`、`expectedRunId`、`expectedVisitId`、`timeoutMs`? | 隔离调试清场。仅处理本次访房的普通存活目标，连续两次确认清空。逐怪死亡应答和本房结算分别取证，不自动过门。 |
| action | `dungeon.test_damage_monsters` | 1.0 | `allOrdinary`?、`damage`、`expectedMapIndex`、`expectedRunId`、`expectedVisitId`、`includeScripted`?、`monsterUids`?、`timeoutMs`? | 隔离调试伤害。显式选择互不重复的存活目标 UID 或 allOrdinary。剧情对象必须明确指定并允许 includeScripted，至少保留 1 HP。逐个核对生命值和死亡应答。 |
| action | `dungeon.test_kill_monsters` | 1.0 | `allOrdinary`?、`expectedMapIndex`、`expectedRunId`、`expectedVisitId`、`monsterUids`?、`timeoutMs`? | 隔离调试击杀。指定一个或多个互不重复的普通存活目标 UID，或显式选择 allOrdinary。不会击杀剧情对象。血量与死亡应答独立取证。 |
| action | `dungeon.test_move_room` | 1.0 | `direction`?、`expectedMapIndex`、`expectedRunId`、`expectedVisitId`、`timeoutMs`? | 隔离调试快速过门。只在当前房间已清、本人存活且出口可用时提交一次。读回下一访房及目标房格，不自动清场。 |
| query | `dungeon.catalogue` | 1.0 | `{}` | 读取当前地下城选择界面的区域、已选项和候选，不改变难度或入场。 |
| query | `dungeon.map` | 1.0 | `expectedRunId` | 按副本场次读取迷宫布局、当前位置与访房代次。载入中或缺少地图时保留未知。 |
| query | `dungeon.room` | 2.0 | `{}` | 按本轮与本次访房读取当前房格、玩家、敌人、出口和复活窗。出口未知时为 null。剧情目标只在隔离授权的单人场景独立返回，对象消失不证明死亡。 |
