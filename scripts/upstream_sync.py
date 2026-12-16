"""Validate public technical release assets and refresh Knowledge snapshots."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from packaging.version import Version

from package_builder import ROOT, SCHEMA
from release_tags import releases
from verify_sources import verify
from automation_knowledge_system.package_distribution import (
    COMMIT, GITHUB, MAX_ASSET, MAX_INDEX, REPOSITORIES, SHA256,
    TOKEN, checked_json, read_url, release_url, unpack, verified_data,
)


def asset_info(component, tag):
    url = release_url(component, tag, f"{component}-manifest.json")
    raw = read_url(url, MAX_INDEX)
    data = checked_json(raw)
    if (not isinstance(data, dict) or data.get("component") != component or data.get("schema_version") != "1.0"
            or data.get("tag") != tag or data.get("version") != tag.removeprefix("v")
            or not isinstance(data.get("commit"), str) or not COMMIT.fullmatch(data["commit"])
            or not isinstance(data.get("assets"), list)):
        raise ValueError(f"Unexpected release manifest: {component} {tag}")
    assets = [asset for asset in data["assets"] if isinstance(asset, dict) and asset.get("id") == "knowledge"]
    if len(assets) != 1:
        raise ValueError(f"Expected a single Knowledge export: {component} {tag}")
    asset = assets[0]
    name = asset.get("name")
    if (not isinstance(name, str) or not TOKEN.fullmatch(name) or not name.endswith(".zip")
            or asset.get("url") != release_url(component, tag, name)
            or not isinstance(asset.get("sha256"), str) or not SHA256.fullmatch(asset["sha256"])
            or type(asset.get("size")) is not int or not 0 < asset["size"] <= MAX_ASSET):
        raise ValueError(f"Unexpected Knowledge export: {component} {tag}")
    return data, asset, raw


def attest(path, repo, tag):
    subprocess.run(["gh", "attestation", "verify", str(path), "--repo", f"DogDogWoW/{repo}",
                    "--signer-workflow", f"DogDogWoW/{repo}/.github/workflows/release.yml",
                    "--source-ref", f"refs/tags/{tag}"], check=True)


def checkout(repo, destination, tag, commit):
    subprocess.run(["git", "clone", "--quiet", "--no-checkout", f"{GITHUB}/{repo}.git", str(destination)], check=True)
    git = ["git", "-C", str(destination)]
    pointed = subprocess.check_output([*git, "rev-parse", f"refs/tags/{tag}^{{commit}}"], text=True).strip()
    if commit != pointed:
        raise ValueError(f"Public tag does not match release manifest: {repo} {tag}")
    subprocess.run([*git, "checkout", "--quiet", "--detach", commit], check=True)


def refresh_domain_refs(repositories):
    # Only move a domain citation when the cited file bytes are identical.
    # Keep historical citations for changed content until an independent reviewer updates them.
    path = ROOT / "docs/dnf/S9A5.json"
    data = json.loads(path.read_bytes())
    changed = False
    for ref in data["sources"]:
        if ref.get("repository") not in repositories or "commit" not in ref:
            continue
        git = ["git", "-C", str(repositories[ref["repository"]])]
        commit = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
        if commit == ref["commit"]:
            continue
        blob = subprocess.run([*git, "cat-file", "blob", f"{commit}:{ref['path']}"], capture_output=True)
        if blob.returncode == 0 and sha256(blob.stdout).hexdigest() == ref["content_hash"]:
            ref["commit"] = commit
            changed = True
        else:
            print(f"Review the historical domain citation {ref['repository']}:{ref['path']}")
    if changed:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def sync(stage):
    exports, repositories = {}, {"automation-knowledge-system": ROOT}
    for component, package_id in (("driver", "driver.core"), ("framework", "framework.core")):
        tags = [tag for tag in releases(component) if re.fullmatch(r"v\d+\.\d+\.\d+", tag)]
        if not tags:
            print(f"{component} has no published release yet. Synchronization will retry after publication.")
            return
        tag = max(tags, key=lambda item: Version(item[1:]))
        data, asset, raw_manifest = asset_info(component, tag)
        repo = REPOSITORIES[component]
        manifest_file = stage / f"{component}-manifest.json"
        manifest_file.write_bytes(raw_manifest)
        attest(manifest_file, repo, tag)
        binary = verified_data(asset, None)
        archive_file = stage / asset["name"]
        archive_file.write_bytes(binary)
        attest(archive_file, repo, tag)
        folder = stage / component
        unpack(binary, folder)
        bundle = SCHEMA.load(folder)
        origin = bundle.manifest.get("source", {})
        if (bundle.manifest["package"]["id"] != package_id or origin.get("repository") != repo
                or origin.get("commit") != data["commit"]):
            raise ValueError(f"Technical package provenance does not match release: {component} {tag}")
        exports[component] = folder
        repositories[repo] = stage / repo
        checkout(repo, repositories[repo], tag, data["commit"])
    refresh_domain_refs(repositories)
    argv = [sys.executable, str(ROOT / "scripts/build_domains.py"),
            "--driver-package", str(exports["driver"]), "--framework-package", str(exports["framework"])]
    subprocess.run([*argv, "--preview"], cwd=ROOT, check=True)
    subprocess.run(argv, cwd=ROOT, check=True)
    verify([ROOT / "packages"], repositories, strict=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    with TemporaryDirectory(prefix="knowledge-upstream-") as temporary:
        sync(Path(temporary))


if __name__ == "__main__":
    main()
