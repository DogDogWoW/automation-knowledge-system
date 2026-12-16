# Driver 动作

写入前确认实例身份和公开能力，并取同一实例的新鲜基线。每个意图使用一个新的 `<Unix 毫秒>:<UUID>` 作为 `actionId`。超时或断线后先恢复原会话，用 `action.status` 查原 ID，或重发完全相同的意图和 ID。运行时会回放缓存的回执。同一 ID 对应不同载荷返回 `ACTION_CONFLICT`。运行时对接收、执行和回执分别记录日志。

`waitFor: "accepted"` 返回接收序号及当前阶段。排队和执行中可经同会话的 `stop_action` 请求取消，也可为可停止的任务提交声明 `supersedesActionId` 的替换任务。执行中的取消和替换依赖适配器能安全停止，持有输入的前序任务还需松开证据。`dispatched` 表示已投递，`observed` 表示已获得独立观察。按同一实例的后置查询确认所需效果。
