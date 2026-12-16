from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from automation_knowledge_system.package_distribution import load_index, unpack, update_from_index


def test_content_release_reuses_unmodified_assets(tmp_path, monkeypatch):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    from content_release import build

    commit = "a" * 40
    first = tmp_path / "first"
    index = build("knowledge-2026.12.16.1", commit, first)
    assert len(index["assets"]) == 4
    for item in index["assets"]:
        zip_path = first / item["name"]
        assert sha256(zip_path.read_bytes()).hexdigest() == item["sha256"]
        with ZipFile(zip_path) as archive:
            assert {"manifest.yaml", "LICENSE", "THIRD_PARTY_NOTICES.md"} <= set(archive.namelist())
    second = tmp_path / "second"
    assert build("knowledge-2026.12.16.2", commit, second, previous=index)["assets"] == index["assets"]
    assert not list(second.glob("*.zip"))

    class Client:
        def update_packages(self, entries):
            assert len(entries) == 1
            item = entries[0]
            assert item["id"] == "driver.core"
            assert (staging / item["path"] / "manifest.yaml").is_file()
            return {"generation": 2}

    staging = tmp_path / "staging"
    assert update_from_index(Client(), str(second / "content-manifest.json"), staging,
                             package_ids=["driver.core"], asset_dir=first, offline=True) == {"generation": 2}
    assert list(staging.iterdir()) == []
    target = first / next(item["name"] for item in index["assets"] if item["id"] == "driver.core")
    target.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="integrity"):
        update_from_index(Client(), str(second / "content-manifest.json"), staging,
                          package_ids=["driver.core"], asset_dir=first, offline=True)
    index["assets"][0]["url"] = "https://example.org/wrong.zip"
    altered = tmp_path / "altered.json"
    altered.write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(ValueError, match="untrusted"):
        load_index(str(altered))


@pytest.mark.parametrize("member", ["../escape", "manifest.yaml:stream", "nul.txt", "sub/../escape", "AUX"])
def test_archive_rejects_unsafe_members(tmp_path, member):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("manifest.yaml", "package: {}")
        archive.writestr(member, "bad")
    with pytest.raises(ValueError, match="Unsafe"):
        unpack(data.getvalue(), tmp_path / "output")
