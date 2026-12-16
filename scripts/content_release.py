"""Build verified Knowledge content archives and a complete release index."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from package_builder import ROOT, SCHEMA, snapshot
from automation_knowledge_system.engine import KnowledgeEngine
from automation_knowledge_system.package_distribution import (
    COMMIT, CONTENT_TAG, content_order, load_index, release_url, validate_index,
)


def archive_bytes(files):
    from io import BytesIO

    target = BytesIO()
    with ZipFile(target, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in sorted(files.items()):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    return target.getvalue()


def build(tag, commit, out, *, previous=None):
    if not CONTENT_TAG.fullmatch(tag) or not COMMIT.fullmatch(commit):
        raise ValueError("Expected a content tag and full commit SHA")
    revision = content_order(tag)
    if previous is not None:
        validate_index(previous)
        if revision <= content_order(previous["tag"]):
            raise ValueError("New content tag must succeed the previous published batch")
    before = {item["id"]: item for item in previous["assets"]} if previous else {}
    licenses = {name: (ROOT / name).read_bytes() for name in ("LICENSE", "THIRD_PARTY_NOTICES.md")}
    assets = []
    archives = {}
    roots = [manifest.parent for manifest in sorted((ROOT / "packages").rglob("manifest.yaml"))]
    with TemporaryDirectory(prefix="knowledge-release-") as temporary:
        engine = KnowledgeEngine(Path(temporary) / "check.sqlite3", ROOT / "packages")
        engine.rebuild()
    for root in roots:
        package = SCHEMA.load(root)
        key, version = (package.manifest["package"][field] for field in ("id", "version"))
        prior = before.pop(key, None)
        if prior and package.digest == prior["digest"]:
            assets.append(prior)
            continue
        if prior:
            from packaging.version import Version
            if Version(version) <= Version(prior["version"]):
                raise ValueError(f"Changed content must increase its version: {key}")
        name = f"{key}-{version}.zip"
        files = snapshot(root)
        allowed = {".md", ".yaml", ".json"}
        if any(Path(filename).suffix not in allowed for filename in files):
            raise ValueError(f"Unapproved file in package archive: {key}")
        if set(files) & licenses.keys():
            raise ValueError(f"Package files conflict with root license names: {key}")
        binary = archive_bytes(files | licenses)
        archives[name] = binary
        assets.append(dict(id=key, version=version, tag=tag, name=name, url=release_url("content", tag, name),
                           digest=package.digest, size=len(binary), sha256=sha256(binary).hexdigest()))
    if before:
        raise ValueError(f"Previously published packages are missing from the current snapshot: {sorted(before)}")
    result = validate_index(dict(schema_version="1.0", component="content", version=tag[10:], tag=tag,
                                 commit=commit, provides={"knowledge_schema": "1.0"},
                                 assets=sorted(assets, key=lambda item: item["id"])))
    out.mkdir(parents=True, exist_ok=False)
    for name, binary in archives.items():
        (out / name).write_bytes(binary)
    index = out / "content-manifest.json"
    index.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    checksums = archives | {index.name: index.read_bytes()}
    (out / "SHA256SUMS").write_text("".join(f"{sha256(data).hexdigest()}  {name}\n"
                                           for name, data in sorted(checksums.items())), encoding="ascii", newline="\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--previous", help="public index URL or local previous index")
    parser.add_argument("--tagged", action="store_true", help="require tag to resolve to checked out commit")
    args = parser.parse_args()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, cwd=ROOT).strip()
    if args.tagged:
        tagged = subprocess.check_output(["git", "rev-parse", f"refs/tags/{args.tag}^{{commit}}"],
                                         text=True, cwd=ROOT).strip()
        dirty = subprocess.check_output(["git", "status", "--porcelain"], text=True, cwd=ROOT)
        if tagged != commit or dirty:
            parser.error("release requires a clean checkout at the content tag")
    try:
        previous = load_index(args.previous) if args.previous else None
        build(args.tag, commit, args.out, previous=previous)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
