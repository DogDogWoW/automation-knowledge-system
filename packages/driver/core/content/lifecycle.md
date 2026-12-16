# Driver 实例生命周期

发现后须显式选择实例，保存握手返回的 `instanceId`、`sessionId` 和恢复凭据。只有原运行实例上保留的会话才可恢复，实例重启后重新发现、读取状态和建立游标。会话恢复优先使用原传输目标，目标不匹配时由运行时拒绝。适配器在原生控件重建或角色切换后核对引用归属，调用方重新枚举已失效的节点。

公共运行时的 `DriverRuntime::start` 关联一份 Driver 实例，之后把该实例的客户端连接交给 `serve_connection`。安装可识别的后端时，通过 `start_with_backend` 绑定后端 ID 和软件版本。Windows 命名管道通过 `windows-pipe` Cargo 特性接入此入口，监听拒绝远程客户端。Signal Garden 在本机 TCP 输出实际端点，由上层显式连接。
