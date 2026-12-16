# Driver Agent API

Agent API 使用 UTF-8 JSON Lines，每行一个请求、响应或事件。请求含 `requestId`、`method` 和可选的 `params`。响应复用原 `requestId`，通过 `ok` 区分 `result` 与 `error`。同一连接可同时处理多个请求，事件通过 `eventSeq` 区别于响应。先发 `session.open` 并从 `apiVersions` 协商最高共同版本。当前支持 1.0、1.1 和 1.2。后续仅调用握手或 `info` 公布的能力，按选定的版本解释载荷。

`state.read` 投影状态 JSON Pointer，`ui.read` 读取活跃控件，`panel.read` 过滤和投影已声明的面板字段。`panels.read` 的同帧模式要求同一归属且每个请求都得到对应面板。控件 ID 只标识本实例中存活的控件。动作体、状态细节和面板业务字段由适配器定义，扩展通过名称、版本、入参和返回结构在 `info` 声明。

Agent API 1.2 的 `session.open`、`session.resume` 和 `info` 可包含 `identity`，分别给出 `gameId`、`gameVersion`、`driverId`、`driverVersion`、`backendId` 和 `backendVersion`。`instanceId` 用于实例与会话归属，`info.build` 用于核对客户端构建，Agent API 和 Driver API 版本仍由已有协商字段给出。已接入版本使用 `named-pipe` 或 `loopback-tcp`。调用方应接受旧端或自定义端点缺省的 `identity`。
