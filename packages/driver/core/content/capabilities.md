# Driver 能力与公开原语

客户端先协商 Agent API，再从 `info` 或握手取得 `capabilities`、`actionCapabilities`、`uiReadCapabilities`、`eventCapabilities`、面板和扩展。DNF 业务从同一实例进一步读取已装配契约。根据实际协商能力选择 `state.read`、`ui.read`、`panel.read` 等基础观察，或执行已声明的高层动作。`actionCapabilities[].transport` 说明动作投递路径，`identity.backendId` 说明 Agent 连接所用后端。
