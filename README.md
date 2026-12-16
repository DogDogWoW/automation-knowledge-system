# automation-knowledge-system

**Automation Knowledge System** 为服务端开发者和 AI Agent 提供可检索的客户端回归资料。可以按版本查询接口、查阅游戏规则、核对操作前提，也可以把验证经验整理成下一次回归能直接引用的条目。

[PyPI 安装包](https://pypi.org/project/automation-knowledge-system/) · [软件与独立知识包](https://github.com/DogDogWoW/automation-knowledge-system/releases) · [第一次检索](docs/快速开始.md) · [本地服务](docs/使用指南/本地服务.md) · [Agent 接入](docs/使用指南/智能体接入.md)

[文档导航](docs/文档导航.md) · [公共契约](docs/接口参考/公共契约.md) · [架构设计](docs/架构设计/整体架构.md) · [参与开发](CONTRIBUTING.md)

欢迎加入 [Discord 讨论群组](https://discord.gg/R3tbsfaBar)，交流使用经验、反馈问题和讨论开发。

## 快速开始

改动物品转移逻辑时，回归用例需要回答几个具体问题。要同时检查背包和个人金库吗？哪个接口可以读到目标格？任务结束时，什么读数能证明客户端已经更新？这里把这些问题的答案按适用版本和来源整理成知识包。

### 在已有的 Framework 项目中使用

[Framework](https://github.com/DogDogWoW/game-automation-framework) 可以自动安装隔离的知识服务。在已初始化且已停止的项目中执行以下命令。

```powershell
game-automation sync --with knowledge
game-automation start
game-automation knowledge list
game-automation knowledge search framework.runtime.lifecycle
```

核对活动包列表和返回的知识 ID。用完执行 `game-automation stop`。使用雾神项目时，先按[客户端接入指南](https://github.com/DogDogWoW/game-automation-framework/blob/master/docs/版本适配/S9A5/接入指南.md)准备并启动测试副本。只想查资料时，可以完全独立使用下面的方式。

### 单独安装并检索

在 Windows x64 上使用 PowerShell 7 和 [Python 3.11 独立环境](docs/快速开始.md#安装独立服务)。安装包自带四个知识包，无需启动游戏、克隆上游仓库或配置 Git。

```powershell
python -m pip install automation-knowledge-system
automation-knowledge version
```

在同一个 PowerShell 窗口直接从内置知识创建临时索引，按雾神版本查找个人金库的验证方法。

```powershell
@'
from pathlib import Path
from tempfile import TemporaryDirectory
from automation_knowledge_system import BUNDLED
from automation_knowledge_system.engine import KnowledgeEngine

with TemporaryDirectory() as temp:
    engine = KnowledgeEngine(Path(temp) / "index.sqlite3", BUNDLED)
    engine.rebuild()
    scope = {"game_id": "dnf", "game_version": "S9A5", "driver_id": "s9a5"}
    hit = engine.search({"query": "个人金库", "scope": scope, "limit": 1})["items"][0]
    print(hit["knowledge_id"], engine.get(hit["knowledge_id"], scope=scope)["summary"])
'@ | python -X utf8 -
```

预期命中 `dnf.s9a5.inventory`。临时目录随脚本退出清理。要让多个工具持续查询同一份知识，按[本地服务指南](docs/使用指南/本地服务.md)启动服务。`automation-knowledge search` 和 `packages` 访问运行中的服务。

## 接入 Agent

`automation-knowledge skill --output .agents/skills` 可将[内置 Skill](skills/automation-knowledge-system/SKILL.md) 导出到项目。让宿主加载这份操作说明，再按[Agent 接入指南](docs/使用指南/智能体接入.md)配置独立的 `automation-knowledge-mcp`，或让能执行本机命令的 Agent 使用已配置的 CLI。

> 查阅雾神版本的背包和个人金库知识，列出转移物品前后要读的字段、适用场景和知识 ID。再查 Framework 任务完成的判定方法。给出最小回归步骤，将需要客户端实际读数的部分标为待验证。

要让 Agent 继续执行用例，可接入 [Framework 的执行工具](https://github.com/DogDogWoW/game-automation-framework/blob/master/docs/使用指南/智能体接入.md)。执行后用 [Driver](https://github.com/DogDogWoW/game-client-driver) 返回的同一客户端实例读数判断结果，持久化另查服务端记录。

## 服务端回归示例

以物品转移为例，先检索雾神版本的仓储知识，确认需要分别读取背包和个人金库。再查 Driver 的读取接口和 Framework 的任务生命周期，决定在何时读回、怎样判断超时。最后用本次测试实例的读数核对源格与目标格。

```mermaid
flowchart LR
    A["确定改动和测试版本"] --> B["检索验证方法和接口"]
    B --> C["Framework 编排测试"]
    C --> D["Driver 读取客户端状态"]
    D --> E["核对实际结果"]
    E -.发现知识偏差.-> F["提交修订并复验"]
    F --> B
```

## 整体架构

```mermaid
flowchart TB
    A["开发者 / AI Agent"] -->|CLI / MCP| F["game-automation-framework"]
    A -->|查询 / 维护| K["automation-knowledge-system"]
    A -->|独立 CLI| D["game-client-driver"]
    F -->|Knowledge API v1| K
    F -->|Agent API| D
    D --> C["测试客户端 / Mock / Signal Garden"]
    D -.技术知识导出.-> K
    F -.技术知识导出.-> K
```

实线表示运行时调用，虚线表示上游技术资料通过审核后纳入知识包。单独安装 Knowledge 即可检索四个内置知识包。三个项目分别发版，运行时按公开接口、能力及适用范围判断兼容性。

## Knowledge 内部架构

```mermaid
flowchart TB
    M["社区 Markdown"] --> B["生成与校验"]
    T["领域资料 / 技术快照"] --> B
    B --> P["知识包"]
    P --> G["审核与版本治理"]
    G --> I["索引与快照"]
    E["CLI / Web / SDK / MCP"] --> H["HTTP API 与访问控制"]
    H --> Q["检索、激活与任务会话"]
    H --> G
    Q --> I
    Q --> R["本地纠错与复验记录"]
```

模块边界、依赖方向和发布流程见[整体架构](docs/架构设计/整体架构.md)。

## 当前适配范围

| 内置知识包 | 主要内容 | 查询示例 |
| --- | --- | --- |
| `driver.core` | 会话、协议、读写能力、事件、Mock 和雾神接口 | `driver.protocol.agent_api` |
| `framework.core` | 任务生命周期、规划依据、Skill 知识依赖 | `framework.runtime.lifecycle` |
| `game.dnf` | 游戏服务端公共知识、[雾神版本（S9A5）](docs/版本适配/S9A5/接入指南.md)及回归方法 | `dnf.s9a5.inventory` |
| `game.signal_garden` | [信号花园](docs/使用指南/信号花园.md)的灯光规则 | `signal_garden.rules.lamps` |

条目的适用范围由知识包和知识单元共同限定。文档核对、模拟验证和实机观察分别记录。

内容和引擎分别发布。初次安装可使用内置快照，已有服务按[知识包管理](docs/使用指南/知识包管理.md)独立更新或回滚。技术资料来自 Driver 和 Framework 的公开发行包，Git 来源用于追溯，日常查询无需本地 Git 历史。

## 多版本扩展与后续计划

可以先整理某个版本的机制和回归方法，等客户端接口可用后再补充自动化验证。不同版本共用的知识显式列出适用范围，有差异的部分单独维护。欢迎按游戏、版本或工具链分别贡献。

[新增知识](docs/扩展开发/知识贡献.md) · [横向扩展路线](docs/扩展开发/横向扩展路线.md) · [同步技术知识](docs/项目维护/知识发布.md)

## 参与开发

从一条可复核的知识或纠错开始。Agent 请先读[开发约定](AGENTS.md)，按[贡献指南](CONTRIBUTING.md)提交来源、适用范围和定向检查结果。涉及敏感资料请使用[安全报告渠道](SECURITY.md)。

## 开源许可

本项目自有代码采用 [AGPL-3.0-only](LICENSE) 许可证。第三方依赖及相关材料遵循各自的许可协议，详见[第三方声明](THIRD_PARTY_NOTICES.md)。

本仓库不分发游戏客户端、宿主程序、游戏资源、模型权重或个人运行数据。
