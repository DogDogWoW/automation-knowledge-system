"""Check the published world anchors against the configured offline PVF indexes."""
import argparse
from pathlib import Path

from automation_knowledge_system.pvf import BUILDS, connect
from automation_knowledge_system.pvf.inspection import check_world


def verify(directory):
    errors = {}
    for version, build in BUILDS.items():
        with connect(directory / (version + ".sqlite3"), version, build) as db:
            report = check_world(db)
        print(version, report["templates"], "templates and", report["npc"], "NPC directory entries")
        if report["errors"]:
            errors[version] = report["errors"]
    if errors:
        raise ValueError(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    verify(parser.parse_args().directory)
