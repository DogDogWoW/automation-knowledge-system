# DNF 业务契约 · settlement

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/settlement.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `settlement.reselect` | 1.0 | `expectedRunId` | 在本次普通副本结算中请求返回选图，需另行确认选图状态。 |
| action | `settlement.retry` | 1.0 | `acceptUnverifiedCost`、`expectedRunId` | 在本次普通副本结算中按当前重试键提交一次再挑战。须明确接受无法独立报价的原生消耗，另查下一轮。 |
| action | `settlement.return_for_run` | 1.0 | `expectedRunId` | 核对通关状态和运行编号后请求返城。需要主机观测许可的结算面板先调用 settlement.prepare_return。投递未决时须查原结果，不重复发送。 |
| query | `settlement.stage` | 1.0 | `expectedRunId`?、`expectedVisitId`? | 读取当前已加载房间的原生结算窗口阶段。可指定预期战局及访房。阶段不证明领奖、到账或持久化。 |
