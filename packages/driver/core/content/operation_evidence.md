# Driver 操作证据

Driver 在启动前通过 `GAME_DRIVER_LOG_DIR` 选择本轮操作 JSONL 的目录。使用 `python scripts/export_operation_evidence.py --input <LOG> --commit <DRIVER_SHA> --project-id <PROJECT> --output <JSON>` 生成可注册的私有 Knowledge `runtime_log`。来源应填写产生该日志的 Driver 提交。导出只保留已知调用方法、阶段、状态、错误码、重放标志以及本材料内的实例、会话和动作序号。原始文件哈希用于核对来源。原始日志、原始 ID、操作目标、扩展参数、错误正文、账号和路径留在采集环境。

将生成的 JSON 作为 Knowledge `/api/v1/artifacts` 注册请求体，再引用返回的 artifact ID 创建候选并绑定证据。导出记录是素材，候选的验证和发布由 Knowledge 治理完成。
