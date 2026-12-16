"""Import, activate and roll back both technical packages without a running server."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from package_builder import PACKAGES, ROOT
from automation_knowledge_system.engine import KnowledgeEngine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--driver-package", type=Path)
    parser.add_argument("--framework-package", type=Path)
    args = parser.parse_args()
    packages = ROOT / "packages"
    with TemporaryDirectory() as scratch:
        engine = KnowledgeEngine(Path(scratch) / "index.sqlite3", packages)
        initial = engine.rebuild([packages / PACKAGES[key][0] for key in ("dnf", "signal-garden")])["generation"]
        for key, source in [("driver", args.driver_package), ("framework", args.framework_package)]:
            folder, identity = PACKAGES[key]
            item = engine.import_package(source or packages / folder)["manifest"]["package"]
            if item["id"] != identity:
                raise ValueError(f"Expected {identity}")
            engine.activate_package(identity, item["version"])
        if {p["id"] for p in engine.list_packages()} != {item[1] for item in PACKAGES.values()}:
            raise ValueError("Incomplete package set")
        engine.get("driver.protocol.agent_api", scope={"protocol_version": "1.2.0"})
        engine.get("framework.runtime.lifecycle", scope={"domains": ["framework"]})
        engine.rollback(initial)
        if (engine.status()["active_generation"] != initial or
                {p["id"] for p in engine.list_packages()} != {"game.dnf", "game.signal_garden"}):
            raise ValueError("Unexpected rollback result")
        print("Technical packages activated and queried. Original generation restored.")


if __name__ == "__main__":
    main()
