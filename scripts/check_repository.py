"""Offline source hygiene checks. Never print a matched secret."""
import argparse
import json
import re
import sys
import tomllib
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
BANNED = set(".exe .dll .pdb .zip .7z .log .jsonl .dmp .pvf .npk .pem .pfx .key .p12 .sqlite .sqlite3 .db .bak .pcap .bin .pyc .whl .tar .gz".split())
SECRET = re.compile(r"(?i)-----BEGIN (?:[A-Z0-9 ]+)?PRIVATE KEY-----|\b(?:gh[pousr]_|github_pat_|sk-)[\w-]{20,}|://[^\s/:]+:[^@\s/]+@")
PATH = re.compile(r"(?i)(?<![\w])[a-z]:[\\/]+[\w.]|/(?:home|Users)/[^/\s]+/|(?:chatgpt|codex)://threads/|chatgpt\.com/c/")
MAIL = re.compile(r"[\w.+-]{1,70}@[\w.-]+\.[a-zA-Z]{2,12}\b")
RETIRED = re.compile(r"(?i)s(?:4a(?:12|21)|5a9|8a7e|5a3)\b|\bv45\b|v5[0]")
SKIP = {".git", "target", ".venv", "__pycache__", "build", "dist", ".pytest_cache"}
issues = []


def fail(name, why):
    issues.append(f"{name}: {why}")


def examine(name, text):
    path = Path(name)
    parts = {part.lower() for part in path.parts}
    if (path.suffix.lower() in BANNED or path.name.lower().startswith(".env")
            or path.name.lower() in {"machine.json", "session.json", "runtime.toml", "principals.json"}
            or name.endswith(".local.toml") or parts & {"logs", "credentials", "captures", ".ssh"}):
        fail(name, "本机文件或未登记材料")
    if "\0" in text:
        fail(name, "二进制数据")
    if name != "LICENSE":
        if re.search(r"(?<![\d.])(?:10\.\d+|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2}(?![\d.])", text):
            fail(name, "请复核内网地址")
        for rule, why in [(PATH, "本机路径或会话链接"), (SECRET, "疑似凭据"), (RETIRED, "已移除版本")]:
            if rule.search(name + "\n" + text):
                fail(name, why)
        if any(not re.search(r"(?i)@(example\.(?:com|org|net)|[^@]+\.invalid)$", m[0]) for m in MAIL.finditer(text)):
            fail(name, "请复核邮箱")
    if name.endswith((".json", ".toml", ".lock")) and not name.endswith("requirements.lock"):
        try:
            if name.endswith(".json"):
                doc = json.loads(text)
                if "/examples/" in name and isinstance(doc, dict):
                    for step in doc.get("steps", []):
                        if isinstance(step, dict) and "include" in step and not (ROOT / path.parent / step["include"]).is_file():
                            fail(name, "场景引用不存在")
            else:
                tomllib.loads(text)
        except ValueError as exc:
            fail(name, "无法解析配置 " + str(getattr(exc, "lineno", "")))
    if name.endswith((".md", ".py", ".rs", ".js", ".html", ".json", ".yaml", ".yml")):
        if (re.search(r"(?i)\b\d+(?:\.\d+){3}-x(?:86|64)\b", text)
                and not name.endswith("/client_builds.json") and not name.startswith("packages/games/dnf/units/S9A5/")):
            fail(name, "具体构建仅用于兼容性配置")
    if name.endswith((".yaml", ".yml")):
        import yaml
        try:
            yaml.safe_load(text)
        except yaml.YAMLError:
            fail(name, "无法解析 YAML")
    if name.endswith(".md"):
        if re.search(r"(?i)(?<![a-z0-9])v[1-9]\d+\b|\b\d+(?:\.\d+){3}-x(?:86|64)\b", name + "\n" + text):
            fail(name, "文档请使用游戏版本标识，具体构建仅用于兼容性配置")
        body = re.sub(r"```.*?```|`[^`\n]*`", "", text, flags=re.S)
        for target in re.findall(r"\[[^\]\n]*\]\(([^)\n]+)\)", body):
            if target.startswith(("http://", "https://")):
                continue
            url, _, fragment = unquote(target).partition("#")
            dest = (ROOT / path.parent / url).resolve() if url else ROOT / path
            if not dest.is_relative_to(ROOT) or not dest.exists():
                fail(name, "失效或越界的文档链接 " + url)
            elif fragment and dest.suffix == ".md":
                headers = re.findall(r"^#+\s+(.+)$", dest.read_text(encoding="utf-8"), re.M)
                if fragment.lower() not in {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headers}:
                    fail(name, "失效的标题锚点 " + fragment)


def sources():
    import os
    import subprocess
    if (ROOT / ".git").exists():
        # Also inspect tracked files that now match ignore rules.
        data = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"])
        yield from (ROOT / p for p in data.decode().split("\0") if p)
        return
    for base, folders, files in os.walk(ROOT):
        folders[:] = [n for n in folders if n not in SKIP]
        for f in folders + files:
            p = Path(base) / f
            if p.is_file() or p.is_symlink():
                yield p


def architecture():
    import ast
    src = ROOT / "src" / "automation_knowledge_system"
    if not src.is_dir():
        fail("src", "缺少入口包")
    for path in src.rglob("*.py"):
        rel = path.relative_to(src).as_posix()
        code = path.read_text(encoding="utf-8")
        tree = ast.parse(code, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names = [(node.module or "") + "." + n.name for n in node.names]
            elif isinstance(node, ast.Import):
                names = [n.name for n in node.names]
            else:
                continue
            for name in names:
                if any(s in name.split(".") for s in ("game_automation_framework", "game_client_driver")):
                    fail(rel, "知识服务不得直接依赖客户端或框架内部实现")
                if rel.startswith("engine/") and any(s in name.split(".") for s in ("api", "cli", "ui", "mcp_server")):
                    fail(rel, "知识引擎不得依赖展示或服务入口")
    import yaml
    owners = {"driver.core": "driver/core", "framework.core": "framework/core",
              "game.dnf": "games/dnf", "game.signal_garden": "games/signal-garden"}
    for identity, directory in owners.items():
        manifest = ROOT / "packages" / directory / "manifest.yaml"
        if not manifest.is_file() or yaml.safe_load(manifest.read_bytes())["package"]["id"] != identity:
            fail(directory, "内置知识包位置与身份不一致")
    for p in (ROOT / "packages").rglob("*"):
        if p.is_file() and p.suffix not in {".md", ".yaml", ".json"}:
            fail(str(p.relative_to(ROOT)), "知识包只能包含声明的文本资产")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--architecture", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        for name, text in [("x.py", "v" + "50"), ("x.md", "V" + "99"), ("x.md", "99.1." + "2.3-x64"),
                           ("x.pfx", ""), ("x.md", "Z" + ":/sample/config"), ("x.py", "sk-" + "x"*24),
                           ("x.txt", "s8" + "a7e"), ("x.md", "[lost]" + "(missing-document.md)"),
                           ("a.md", "example" + "@" + "mail.test"), ("machine.json", "{}"), ("a.txt", "\0")]:
            examine(name, text)
            if not issues:
                sys.exit("未拦截反例 " + name)
            issues.clear()
        print("11 项模拟违规均已拦截")
        return
    if args.architecture:
        architecture()
    else:
        for name in ("README.md", "AGENTS.md", "LICENSE", "CONTRIBUTING.md", "SECURITY.md", "THIRD_PARTY_NOTICES.md"):
            if not (ROOT / name).is_file():
                fail(name, "缺少交付文件")
        count = 0
        for p in sources():
            name = p.relative_to(ROOT).as_posix()
            count += 1
            if not p.is_file() or p.is_symlink() or p.resolve() != p or getattr(p.lstat(), "st_file_attributes", 0) & 1024:
                fail(name, "链接或非常规文件")
                continue
            try:
                examine(name, p.read_text(encoding="utf-8-sig"))
            except UnicodeError:
                fail(name, "非 UTF-8")
        print(f"检查 {count} 个文件")
    if issues:
        sys.exit("\n".join(issues))
    print("检查通过")


if __name__ == "__main__":
    main()
