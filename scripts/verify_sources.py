"""Validate bundled sources offline. Explicitly supplied Git roots enable historical verification."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from package_builder import ROOT, read
from automation_knowledge_system.engine.assets import AssetLoader


def verify(roots, repositories, strict=False):
    loader = AssetLoader(ROOT / "contracts/schemas/v1.schema.json")
    checked, unavailable, descriptive = set(), set(), set()
    for root in roots:
        manifests = sorted(root.rglob("manifest.yaml"))
        if not manifests:
            raise ValueError(f"Missing manifest in {root}")
        for path in manifests:
            package = loader.load(path.parent)
            origin = package.manifest.get("source")
            for unit in package.units:
                refs = unit["governance"]["source_refs"]
                if origin and not unit["asset_path"].startswith("units/community/"):
                    if not any(all(r.get(k) == v for k, v in origin.items()) for r in refs):
                        raise ValueError(f"Unit disagrees with package origin: {unit['id']}")
                for ref in refs:
                    check(ref, path.parent, repositories, checked, unavailable, descriptive)
    for source in json.loads((ROOT / "docs/dnf/S9A5.json").read_bytes())["sources"]:
        ref = {k: source[k] for k in ("repository", "commit", "path", "content_hash") if k in source}
        if "commit" in ref:
            loader.validate("SourceRef", ref)
            check(ref, ROOT, repositories, checked, unavailable, descriptive)
    print(f"Verified {len(checked)} digests. Git references not rechecked: {len(unavailable)}. "
          f"Descriptive references: {len(descriptive)}.")
    if strict and unavailable:
        raise ValueError("Supply each referenced Git repository for strict verification")


def check(ref, package, repositories, checked, unavailable, descriptive):
    kind = ref.get("type")
    path, digest = ref.get("path"), ref.get("content_hash")
    if "commit" in ref:
        repo, sha = ref["repository"], ref["commit"]
        key = repo, sha, path, digest
        if key in checked:
            return
        root = repositories.get(repo)
        if not root:
            unavailable.add(key)
            return
        git = ["git", "-C", str(root)]
        subprocess.run([*git, "merge-base", "--is-ancestor", sha, "HEAD"], check=True)
        data = subprocess.check_output([*git, "cat-file", "blob", f"{sha}:{path}"])
    elif kind in ("file", "package"):
        base = package if kind == "package" else ROOT
        key = base, path, digest
        data = read(base, path)
    else:
        descriptive.add(json.dumps(ref, sort_keys=True))
        return
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"Missing or incorrect source hash: {path}")
    checked.add(key)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--driver", type=Path)
    cli.add_argument("--framework", type=Path)
    cli.add_argument("--knowledge", type=Path)
    cli.add_argument("--package", type=Path, action="append", default=[])
    cli.add_argument("--strict", action="store_true")
    args = cli.parse_args()
    verify([ROOT / "packages", *args.package], {"automation-knowledge-system": args.knowledge,
           "game-client-driver": args.driver, "game-automation-framework": args.framework}, args.strict)
