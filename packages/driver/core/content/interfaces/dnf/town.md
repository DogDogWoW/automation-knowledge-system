# DNF 业务契约 · town

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/town.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `town.walk_direction` | 1.0 | `direction`、`durationMs` | 在当前城镇通过原生方向输入步行。返回应用帧数和释放结果，实际位置另读。 |
| event | `town.position_sampled` | 1.0 | `character` | 显式按当前角色订阅城镇位置样本。坐标使用场景单位，sampleAgeMs 为发布时样本已过去的毫秒数，不保证逐帧。 |
