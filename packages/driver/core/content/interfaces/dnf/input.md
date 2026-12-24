# DNF 业务契约 · input

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/input.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `input.move` | 1.0 | `direction`、`durationMs`、`gait`? | 在当前城镇或副本按指定方向移动。默认步行，跑动要求副本内有水平分量。输入释放后按可读位置判断是否移动。 |
| action | `input.press_binding` | 1.0 | `bindingId`、`durationMs` | 按实时绑定发出一次客户端输入。绑定标识为一个大写字母和两位数字。 |
| action | `input.press_binding_chord` | 1.0 | `bindingIds`、`durationMs`、`gait`?、`leadFrames`? | 在已加载的副本房间按两个实时绑定进行组合输入。首键可提前给定帧数，默认零帧。跑动要求首键为水平移动并提前至少一帧。 |
| action | `input.press_key` | 1.0 | `durationMs`、`engineKeyIndex` | 按引擎键表索引发出一次客户端输入。调试观测环境按原生对话范围和按键限制执行。 |
| action | `input.tap_key` | 1.0 | `key` | 按客户端当前键表轻按一个命名按键，持续 80 毫秒。按键发布、释放和业务效果分别判断。 |
| query | `input.action_binding` | 1.0 | `bindingId` | 读取当前操作映射，bindingId 为一位大写字母与两位十进制数字。 |
| query | `input.key_bindings` | 1.0 | `logicalIds`? | 读取引擎逻辑键到扫描码的映射。未就绪时返回原因。 |
| query | `input.movement_bindings` | 1.0 | `{}` | 读取当前上下左右四方向绑定。未绑定方向保留空值。 |
