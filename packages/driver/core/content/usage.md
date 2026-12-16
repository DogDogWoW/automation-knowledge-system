# Driver CLI 使用

Windows CLI 为 `game-driverctl`。可先用 `version --json` 核对兼容范围 (docs/接口参考/协议兼容与迁移.md)，或用 `doctor --json` 查看同目录发行组件与本机端点。运行 `game-driverctl sessions` 发现实例，以 `--pid`、`--instance` 或 `--endpoint` 明确选择，再执行 `info` 核对构建和能力。默认命名管道为 `\\.\pipe\game-driver-<instance>`，CLI 的本地会话管道使用 `game-driverctl-session-` 前缀。

场景可在 `launch.mode` 选择 `background`（默认）、`visible_no_activate`、`minimized` 或 `visible`。匹配 Driver 的游戏进程静音独立于窗口模式。通过 `GAME_DRIVER_LOG=0` 启动时关闭操作日志，或在已连接实例调用 `logging.set`。事件订阅独立于操作日志。

以 `cargo build --locked -p game-driverctl -p driver-mock` 构建 CLI 和模拟客户端，按快速开始 (docs/快速开始.md)核对动作和最终状态。Agent 可以通过命令行或 Agent API 操作已接入的客户端，示例见服务端回归与 Agent 接入 (docs/使用指南/服务端回归与智能体接入.md)。技术知识包从本仓库提交导出，见导出说明 (docs/测试与诊断/检查与知识导出.md)。
