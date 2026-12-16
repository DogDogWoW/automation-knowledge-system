"""Ship the shared contract and the reviewed text packages with the wheel."""
from pathlib import Path
from shutil import copyfile

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithAssets(build_py):
    def run(self):
        super().run()
        target = Path(self.build_lib) / "automation_knowledge_system"
        copyfile(Path("contracts/schemas/v1.schema.json"), target / "v1.schema.json")
        for source in [*Path("packages").rglob("*"), *Path("docs/dnf").glob("*.json"),
                       Path("skills/automation-knowledge-system/SKILL.md")]:
            if source.is_file() and source.suffix in {".md", ".yaml", ".json"}:
                dest = target / "_bundled" / source
                dest.parent.mkdir(parents=True, exist_ok=True)
                copyfile(source, dest)


setup(cmdclass={"build_py": BuildWithAssets})
