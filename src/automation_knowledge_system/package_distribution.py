"""Read immutable content assets and stage them for the authenticated package API."""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
from zipfile import BadZipFile, ZipFile


GITHUB = "https://github.com/DogDogWoW"
REPOSITORIES = {
    "content": "automation-knowledge-system",
    "driver": "game-client-driver",
    "framework": "game-automation-framework",
}
PACKAGE_ID = re.compile(r"[a-z][a-z0-9_.-]{0,79}")
TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,159}")
SHA256 = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
CONTENT_TAG = re.compile(r"knowledge-\d{4}\.\d{2}\.\d{2}\.[1-9]\d*")
MAX_ASSET = 128 * 1024 * 1024
MAX_INDEX = 1024 * 1024


def release_url(component, tag, name):
    return f"{GITHUB}/{REPOSITORIES[component]}/releases/download/{quote(tag, safe='')}/{quote(name, safe='')}"


def release_target(url):
    target = urlsplit(url)
    if (target.scheme != "https" or target.hostname not in {
            "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
        } or target.username or target.password or target.port not in {None, 443}):
        raise ValueError("Unexpected release download host")


class ReleaseRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        release_target(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_url(url, limit):
    release_target(url)
    with build_opener(ReleaseRedirects()).open(url, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Release download exceeds size limit")
    return data


def checked_json(raw):
    def unique(items):
        value = dict(items)
        if len(value) != len(items):
            raise ValueError("Duplicate key in release JSON")
        return value
    return json.loads(raw, object_pairs_hook=unique)


def content_order(tag):
    if not isinstance(tag, str) or not CONTENT_TAG.fullmatch(tag):
        raise ValueError("Invalid Knowledge content tag")
    year, month, day, serial = map(int, tag.removeprefix("knowledge-").split("."))
    return date(year, month, day), serial


def validate_index(data):
    if not isinstance(data, dict) or data.get("schema_version") != "1.0" or data.get("component") != "content":
        raise ValueError("Expected a Knowledge content index with schema 1.0")
    tag = data.get("tag")
    if (not isinstance(tag, str) or not CONTENT_TAG.fullmatch(tag) or data.get("version") != tag[10:]
            or not isinstance(data.get("commit"), str) or not COMMIT.fullmatch(data["commit"])
            or data.get("provides") != {"knowledge_schema": "1.0"}):
        raise ValueError("Invalid Knowledge content index metadata")
    revision = content_order(tag)
    assets = data.get("assets")
    if not isinstance(assets, list) or not 1 <= len(assets) <= 128:
        raise ValueError("Expected 1 to 128 content assets")
    unique_ids = set()
    for asset in assets:
        if not isinstance(asset, dict):
            raise ValueError("Expected a content asset object")
        for field, pattern in (
            ("id", PACKAGE_ID), ("version", TOKEN), ("sha256", SHA256), ("digest", SHA256),
        ):
            if not isinstance(asset.get(field), str) or not pattern.fullmatch(asset[field]):
                raise ValueError(f"Invalid content asset {field}")
        key = asset["id"]
        name = f"{key}-{asset['version']}.zip"
        origin = asset.get("tag")
        if (key in unique_ids or asset.get("name") != name or not isinstance(origin, str)
                or content_order(origin) > revision
                or asset.get("url") != release_url("content", origin, name)
                or type(asset.get("size")) is not int or not 0 < asset["size"] <= MAX_ASSET):
            raise ValueError("Invalid, duplicate, or untrusted content asset")
        unique_ids.add(key)
    return data


def load_index(source, *, offline=False):
    prefix = f"{GITHUB}/{REPOSITORIES['content']}/releases/download/"
    if source.startswith("https://"):
        tag, _, filename = source.removeprefix(prefix).partition("/")
        if offline or not source.startswith(prefix) or not CONTENT_TAG.fullmatch(tag) or filename != "content-manifest.json":
            raise ValueError("Expected a local index or a tagged official Knowledge content index")
        data = validate_index(checked_json(read_url(source, MAX_INDEX)))
        if data["tag"] != tag:
            raise ValueError("Content index tag does not match URL")
        return data
    with Path(source).open("rb") as handle:
        raw = handle.read(MAX_INDEX + 1)
    if len(raw) > MAX_INDEX:
        raise ValueError("Content index exceeds size limit")
    return validate_index(checked_json(raw))


def verified_data(asset, local_directory, *, offline=False):
    local = Path(local_directory) / asset["name"] if local_directory else None
    if local is not None and local.is_file():
        with local.open("rb") as stream:
            data = stream.read(asset["size"] + 1)
    elif offline:
        raise ValueError(f"Offline asset is missing: {asset['name']}")
    else:
        data = read_url(asset["url"], asset["size"])
    if len(data) != asset["size"] or sha256(data).hexdigest() != asset["sha256"]:
        raise ValueError(f"Asset integrity check failed: {asset['name']}")
    return data


def unpack(data, destination):
    from io import BytesIO

    try:
        with ZipFile(BytesIO(data)) as archive:
            files = archive.infolist()
            if (len(files) > 4096 or sum(item.file_size for item in files) > MAX_ASSET
                    or not files):
                raise ValueError("Package archive exceeds expanded size or file-count limit")
            seen = set()
            for item in files:
                name = item.filename
                path = PurePosixPath(name)
                if (len(name) > 240 or name.startswith("/") or "\\" in name
                        or any(part in {".", "..", ""} or part.endswith((".", " "))
                               or any(char in '<>:"|?*' or ord(char) < 32 for char in part)
                               or PureWindowsPath(part).is_reserved()
                               for part in name.rstrip("/").split("/"))
                        or stat.S_IFMT(item.external_attr >> 16) not in {
                            0, stat.S_IFREG if not item.is_dir() else stat.S_IFDIR
                        }):
                    raise ValueError("Unsafe archive member")
                if path.as_posix().casefold() in seen:
                    raise ValueError("Duplicate archive member")
                seen.add(path.as_posix().casefold())
            if "manifest.yaml" not in archive.namelist():
                raise ValueError("Package archive is missing its root manifest")
            archive.extractall(destination)
    except (BadZipFile, RuntimeError) as exc:
        raise ValueError("Invalid package archive") from exc


def update_from_index(client, source, staging, *, package_ids=(), asset_dir=None, offline=False):
    data = load_index(source, offline=offline)
    available = {asset["id"]: asset for asset in data["assets"]}
    selected = list(dict.fromkeys(package_ids)) or sorted(available)
    if missing := set(selected) - available.keys():
        raise ValueError(f"Unknown package IDs: {', '.join(sorted(missing))}")
    staging.mkdir(parents=True, exist_ok=True)
    local_directory = asset_dir or (Path(source).parent if not source.startswith("https://") else None)
    with TemporaryDirectory(prefix="content-", dir=staging) as temporary:
        batch = Path(temporary)
        entries = []
        for key in selected:
            asset = available[key]
            target = batch / key
            unpack(verified_data(asset, local_directory, offline=offline), target)
            relative = target.relative_to(staging).as_posix()
            entries.append({"id": key, "version": asset["version"], "path": relative, "digest": asset["digest"]})
        return client.update_packages(entries)
