# 信号花园的三盏灯

游戏始于 `garden` 场景，三盏灯初始均熄灭。琥珀 `amber`、蓝 `blue`、绿 `green` 同时点亮时，`/details/complete` 为真。熄灭任意一盏后，完成状态恢复为假。

使用 `signal_garden.set_lamp` 指定 `lamp` 和布尔 `lit`，以设置对应灯的目标状态。动作完成后，用独立的 `state.read` 读取 `/details/lamps` 与 `/details/complete`，分别核对每盏灯和完成状态。
