# DNF 业务契约 · quest

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/quest.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `quest.accept_from_book` | 1.0 | `questId`、`windowRef` | 在本次任务簿中已选任务上触发接受。投递仅说明已触发控件，不确认任务状态或继续下一步。 |
| action | `quest.accept_from_dialogue` | 1.0 | `questId`、`windowRef` | 在本次唯一可用任务对话上触发接受。投递仅说明已触发控件，不确认任务状态或继续下一步。 |
| action | `quest.complete_from_book` | 1.0 | `questId`、`windowRef` | 在本次任务簿中已选任务上触发完成。投递仅说明已触发控件，不确认任务状态或继续下一步。 |
| action | `quest.complete_from_dialogue` | 1.0 | `questId`、`windowRef` | 在本次唯一可用任务对话上触发完成。投递仅说明已触发控件，不确认任务状态或继续下一步。 |
| action | `quest.open_book` | 1.1 | `{}` | 打开任务簿，不选择页签或任务。已经打开时只核对当前状态。 |
| action | `quest.select` | 1.0 | `page`、`questId`、`windowRef` | 在原页选中任务，可能联开交付预览，不接取或提交任务。 |
| action | `quest.select_page` | 1.0 | `page`、`targetPage`、`windowRef` | 在任务簿中从指定原页切换到目标页，页码从 0 开始。 |
| query | `quest.book` | 1.0 | `{}` | 读取任务簿的开关状态，以及打开时可以确认的页码、分组、条目和当前选择。 |
| query | `quest.dialogue` | 1.0 | `{}` | 读取当前任务对话的阶段及行号，不推进对话。 |
