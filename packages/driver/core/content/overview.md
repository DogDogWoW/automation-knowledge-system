# Driver 分层与后端

`automation-core` 持有状态、动作、事件和错误的公共类型。`driver-api` 定义 `DriverV1`，`automation-runtime` 负责会话、去重、事件游标和恢复。游戏服务端回归测试涉及的客户端字段解释、约束和 XUI 能力位于 `driver-dnf` 和版本 Driver。Signal Garden 直接实现 `DriverV1`，用游戏状态和动作提供独立的 `loopback-tcp` 例子。开发时按所需游戏及传输分别选择适配器和接入入口。参见模块依赖 (docs/架构设计/模块职责.md)、执行时序 (docs/架构设计/请求与动作时序.md)和横向扩展路线 (docs/扩展开发/横向扩展路线.md)。
