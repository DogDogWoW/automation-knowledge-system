# Driver 分层与后端

`automation-core` 持有状态、动作、事件和错误的公共类型。`driver-api` 定义 `DriverV1`，`automation-runtime` 负责会话、去重、事件游标和恢复。`driver-contract` 校验静态契约，`driver-dnf-core` 负责实例注册与分发，各版本装配自己的原生处理器。Signal Garden 直接实现 `DriverV1`，用游戏状态和动作提供独立的 `loopback-tcp` 例子。开发时按所需游戏及传输分别选择适配器和接入入口。参见模块依赖 (docs/架构设计/模块职责.md)、执行时序 (docs/架构设计/请求与动作时序.md)和横向扩展路线 (docs/扩展开发/横向扩展路线.md)。
