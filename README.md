# automation-knowledge-system

**Automation Knowledge System（自动化知识系统）** 用于整理游戏服务端开发中的客户端回归经验。开发者和 AI Agent 可以按游戏版本、接口和任务检索资料，了解该读哪些状态、怎样核对结果，以及结论适用于什么范围。

[快速开始](docs/快速开始.md) · [文档导航](docs/文档导航.md) · [接口参考](docs/接口参考/公共契约.md) · [架构设计](docs/架构设计/整体架构.md) · [参与开发](CONTRIBUTING.md)

欢迎加入 [Discord 讨论群组](https://discord.gg/R3tbsfaBar)，交流使用经验、反馈问题和讨论开发。

## 项目背景

修改一次背包逻辑，下次回归时往往还要重新确认几个问题。客户端提供哪些读数？背包和金库需要分开检查吗？动作已经返回成功，物品状态是否真的发生了变化？

[Game Client Driver](https://github.com/DogDogWoW/game-client-driver) 提供客户端接口，[Game Automation Framework](https://github.com/DogDogWoW/game-automation-framework) 负责组织和执行测试。这个仓库把接口约定、游戏机制和以往的验证方法整理到一起，让下一次回归可以直接复用。遇到不再适用的结论，也能定位受影响的知识并修订。

## 主要功能

| 功能 | 开发时可以做什么 |
| --- | --- |
| 知识检索 | 按 ID、关键词、别名、标签和版本定位资料，查看适用范围和来源 |
| 任务上下文 | 为 Agent 选择必要和可选知识，按预算提供摘要、操作说明或原文 |
| 来源与纠错 | 记录资料依据，复核问题条目，分析影响并安排复验 |
| 版本管理 | 导入、激活知识包，按索引代次回滚，保留任务使用的知识修订 |
| 工具接入 | 使用本地 Web 界面、CLI、Python SDK、HTTP API 或 MCP |

## 使用场景

### 服务端改动后的回归测试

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

### 让 AI Agent 辅助定位问题

给同时接入知识服务和自动化工具的 Agent 一项任务。

> 查一下雾神版本中背包和个人金库的读回约定。核对当前测试实例支持的接口，整理一个最小回归用例。执行后分别列出预期变化、实际读数和没有覆盖的条件。

只接入知识服务时，Agent 可以查阅资料、整理用例。实际操作需要单独授权的执行工具。动作回执与客户端读回分别记录，知识引用只用于解释判断依据。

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

## 快速开始

正式发行使用 Python 3.11。推荐在独立 Python 环境安装。

```powershell
python -m pip install automation-knowledge-system
automation-knowledge version
```

按[本地服务指南](docs/使用指南/本地服务.md)启动服务，再使用 CLI 检索资料。内容可[独立更新与回滚](docs/使用指南/知识包管理.md)。

### 源码验证

使用本地源码时，在仓库根目录执行下列命令。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -c requirements.lock ".[test]"
python scripts/check_imports.py
```

查询一个实际的回归问题。

```powershell
@'
from pathlib import Path
from tempfile import TemporaryDirectory
from automation_knowledge_system.engine import KnowledgeEngine

with TemporaryDirectory() as temp:
    engine = KnowledgeEngine(Path(temp) / "index.sqlite3", Path("packages"))
    engine.rebuild()
    scope = {"game_id": "dnf", "game_version": "S9A5", "driver_id": "s9a5"}
    hit = engine.search({"query": "个人金库", "scope": scope, "limit": 1})["items"][0]
    print(hit["knowledge_id"], engine.get(hit["knowledge_id"], scope=scope)["summary"])
'@ | python -X utf8 -
```

预期命中 `dnf.s9a5.inventory`。继续参阅[本地服务](docs/使用指南/本地服务.md)、[Agent 接入](docs/使用指南/智能体接入.md)和[检查与诊断](docs/测试与诊断/定向验证.md)。

## Agent Skill

安装包内附[中文 Skill](skills/automation-knowledge-system/SKILL.md)，供 Agent 进行知识检索、来源核对和已审核知识包的管理。以下命令先显示内置路径，再导出到支持项目级技能的宿主目录。

```powershell
automation-knowledge skill
automation-knowledge skill --output .agents/skills
```

可以把 `.agents/skills` 换成宿主使用的父目录。导出会创建 `automation-knowledge-system` 子目录，遇到同名但内容不同的文件时停止。安装 Python 包本身不会更改宿主配置。

## 多版本扩展与后续计划

可以先整理某个版本的机制和回归方法，等客户端接口可用后再补充自动化验证。不同版本共用的知识显式列出适用范围，有差异的部分单独维护。欢迎按游戏、版本或工具链分别贡献。

[新增知识](docs/扩展开发/知识贡献.md) · [横向扩展路线](docs/扩展开发/横向扩展路线.md) · [同步技术知识](docs/项目维护/知识发布.md)

## 参与开发

从一条可复核的知识或纠错开始。Agent 请先读[开发约定](AGENTS.md)，按[贡献指南](CONTRIBUTING.md)提交来源、适用范围和定向检查结果。涉及敏感资料请使用[安全报告渠道](SECURITY.md)。

## 开源许可

本项目自有代码采用 [AGPL-3.0-only](LICENSE) 许可证。第三方依赖及相关材料遵循各自的许可协议，详见[第三方声明](THIRD_PARTY_NOTICES.md)。

本仓库不分发游戏客户端、宿主程序、游戏资源、模型权重或个人运行数据。
