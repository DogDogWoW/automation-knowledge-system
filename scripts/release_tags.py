"""Find published GitHub release tags for Knowledge automation."""
import json
import subprocess

from automation_knowledge_system.package_distribution import CONTENT_TAG, REPOSITORIES, content_order


def releases(component):
    endpoint = f"repos/DogDogWoW/{REPOSITORIES[component]}/releases?per_page=100"
    raw = subprocess.check_output(["gh", "api", "--paginate", "--slurp", endpoint], encoding="utf-8")
    return [release["tag_name"] for page in json.loads(raw) for release in page
            if not (release["draft"] or release["prerelease"])]


def previous_content():
    candidates = [tag for tag in releases("content") if CONTENT_TAG.fullmatch(tag)]
    return max(candidates, key=content_order, default="")


if __name__ == "__main__":
    print(previous_content())
