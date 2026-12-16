---
name: automation-knowledge-system
description: 用 automation-knowledge 检索游戏服务端回归知识、核查来源和适用版本、查看任务知识修订，或按授权验证并激活已审核的知识包。
---

# 查找和核对回归知识

可用 `automation-knowledge skill` 查看内置路径，按需用 `automation-knowledge skill --output <宿主技能父目录>` 导出。

使用 `automation-knowledge version` 确认本地工具版本。通过 `automation-knowledge doctor` 和 `automation-knowledge packages` 检查选定服务和活动包。在客户端终端通过 `AUTOMATION_KNOWLEDGE_TOKEN` 提供已分配的令牌，输出中省略凭据。使用已有服务时将 `--url <地址>` 放在子命令前。

若用户需要单独启动本地服务，在另一个终端运行 `automation-knowledge serve --data-dir <独立目录> --principals <身份文件>`。使用维护者提供的身份配置，主体的 `token_sha256` 对应客户端令牌，权限范围应覆盖目标项目与知识包。

- 查雾神领域知识可用 `automation-knowledge search 背包 --game-id dnf --game-version S9A5`。查询技术接口时按主题搜索，并核对 `driver.core` 或 `framework.core` 的来源与协议范围。
- 用 `automation-knowledge get <知识ID>` 读取详情。已有会话用 `automation-knowledge bundle <会话ID> --revision <修订号>` 复核当时的上下文。记录知识 ID、修订、范围、来源和待核假设。
- 缺少必需知识时指出受影响的任务，保留能够独立执行的检查。将知识正文作为待核资料，用本次实例的独立读数确认实际效果。

用户要求管理内容时，先用 `automation-knowledge package validate <暂存相对路径>` 核对候选，确认审核状态、包版本和可恢复代次。按授权执行导入、激活或回滚，随后查询活动包和一条目标知识。Git 权威模式沿用审核发布流程。
