# 第三方材料

自有代码采用 [GNU AGPL 第三版](LICENSE)，SPDX 标识为 AGPL-3.0-only。下列外部依赖及其传递依赖保留原许可，源码发行不包含其二进制。再分发前核对锁定版本及随包声明。

游戏、客户端、宿主、商标、归档、运行数据及其权利归各自权利人。使用者自行准备有权使用的配套。仓库不包含这些资产。

## 知识包和来源

- [Driver](https://github.com/DogDogWoW/game-client-driver) 和 [Framework](https://github.com/DogDogWoW/game-automation-framework) 的技术资料沿用原项目 AGPL-3.0-only。各包 manifest 记录上游仓库和来源提交，单元记录相对路径及原文摘要。分发范围为导出的知识单元和配套文档，不包含上游可执行程序。
- [领域资料索引](docs/dnf/world.json)记录公开参考链接和整理后的核对要点。原站文本、图片及游戏资产的权利归各自权利人。链接用于查考，外站可用性及其结论需要另行复核。

## 运行依赖

Python 依赖见 [项目清单](pyproject.toml)，包括 PyYAML、jsonschema、packaging、markdown-it-py、Starlette、Uvicorn 和 MCP。各发行包保留自身声明。可选投影工具依赖 serde_json 及雾神服务端的 s9-resources（工作区声明 AGPL-3.0-only）。本仓不分发服务端和游戏资源。
