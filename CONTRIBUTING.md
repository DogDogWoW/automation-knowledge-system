# 贡献指南

欢迎提交单条知识、已有知识纠错、接口适配或可复现的测试。自有贡献按 [AGPL-3.0-only](LICENSE) 提供，外部材料需说明来源、授权和分发范围。

从 master 建立分支。Agent 先阅读[开发约定](AGENTS.md)。知识改动按[编写规范](docs/扩展开发/知识贡献.md)选择模板，执行 `python scripts/build_domains.py --preview`，核对 ID、版本、关系及状态，然后提交源文件和[PR 说明](.github/pull_request_template.md)。

维护者独立核对结论、适用范围及依据，按[发布流程](docs/项目维护/知识发布.md)生成包。涉及接口的改动需说明兼容性、调用方与迁移步骤。合并前运行[定向验证](docs/测试与诊断/定向验证.md)，区分模拟、实机与未覆盖范围。
