# DNF 业务契约 · ui

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/ui.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `ui.acknowledge_awakening` | 1.0 | `node` | 确认当前已读的觉醒提示，其他窗口不受影响。 |
| action | `ui.click` | 1.0 | `guardInventoryGeneration`?、`node` | 点击当前可用的控件。按节点复核所属树、可见性和动作范围。投递后通过目标视图另行确认。背包页签可显式要求校验当前代次，未取得代次时拒绝该请求。 |
| action | `ui.close_client` | 1.0 | `confirm`、`pid` | 向当前实例已核对进程的主窗口请求正常关闭。必须明确确认，进程退出另行核对。 |
| action | `ui.open_game_menu` | 1.0 | `node` | 按当前城镇 HUD 节点打开游戏菜单。菜单是否打开另行观察。 |
| action | `ui.return_to_town` | 1.0 | `acceptPenalty`、`expectedVisitId`、`node` | 按当前访房与菜单节点请求返回城镇。须明确接受原生退本代价，后续确认另行决定。 |
| action | `ui.select_entry` | 1.0 | `index`、`node` | 按从零开始的索引选择当前控件中的条目。 |
| action | `ui.select_entry_text` | 1.0 | `node`、`text` | 按文本匹配当前控件中的条目并选择，匹配不唯一时拒绝。 |
| action | `ui.set_checked` | 1.0 | `checked`、`node` | 按布尔值设置当前可操作控件的勾选状态。 |
| action | `ui.set_entry_selected` | 1.0 | `index`、`node`、`selected` | 设置当前条目的选中状态。索引从零开始，要求目标支持该操作。 |
| action | `ui.set_panel_open` | 1.0 | `character`、`expectedOpen`、`open`、`panel` | 在城镇按角色和预期原状态设置面板开关。重复目标不反向切换。 |
| action | `ui.set_text` | 1.0 | `node`、`text` | 替换可编辑控件的文本。空字符串表示清空，受目标控件的长度和写入权限限制。 |
| action | `ui.set_value` | 1.0 | `node`、`value` | 设置当前控件的整数值。范围由实时控件约束。 |
| event | `ui.panel_closed` | 1.0 | `{}` | 同一角色的面板从打开变为关闭，旧引用失效。 |
| event | `ui.panel_opened` | 1.0 | `{}` | 同一角色的面板从关闭变为打开。 |
| event | `ui.panel_tab_changed` | 1.0 | `{}` | 在同一面板的连续有效样本中观察到页签变化。 |
| query | `ui.menu_entries` | 1.0 | `{}` | 读取已打开菜单的入口及可用性。 |
| query | `ui.menu_target` | 1.0 | `target` | 按意图查找唯一可用的当前菜单节点，未找到时不点击。 |
| query | `ui.panel_state` | 1.0 | `panel` | 读取面板开关和当前场景引用。城镇可读菜单和背包，副本可读背包。打开的背包另报主分页和可识别的子页。 |
| query | `ui.window_roots` | 1.0 | `{}` | 枚举当前角色实际可见的根窗口。 |
| query | `ui.xui_snapshot` | 1.0 | `layout` | 按已声明的布局读取当前可见窗口同一代次的控件快照，部分树保留不完整原因。 |
