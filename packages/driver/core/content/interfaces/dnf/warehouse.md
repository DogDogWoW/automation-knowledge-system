# DNF 业务契约 · warehouse

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/warehouse.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| query | `warehouse.list` | 1.0 | `{}` | 枚举可辨认的仓库归属与引用。同一归属下的不同仓库按引用区分。序号仅供展示，是否覆盖全部仓库见 complete。 |
| query | `warehouse.slots` | 1.0 | `ownerRef`、`warehouseRef` | 按归属和当代仓库引用读取格位。换库或引用失效时拒绝，不自动切换到同号格。 |
