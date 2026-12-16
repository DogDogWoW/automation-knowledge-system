"""Read only explicitly registered inputs. Public documents are untrusted."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener, Request
from urllib.error import HTTPError

from .. import BUILDS
from ..extraction import VERSIONS

SITES = {"dnf.qq.com", "www.18183.com", "www.chinaz.com", "gl.ali213.net", "news.17173.com", "www.sohu.com"}
MAX_BYTES = 2_000_000


def discover(docs, roots, *, web=False):
    for version in VERSIONS:
        profile = json.loads((docs / f"{version}.json").read_bytes())
        if profile["version"] != version or profile["region"] != "CN":
            raise ValueError("Invalid version or region")
        for ref in profile["sources"]:
            base = dict(id=version + "/" + ref["id"], version=version, build=BUILDS[version],
                        period=profile["baseline"], applies=ref.get("applies", BUILDS[version]))
            if ref.get("commit") and ref.get("repository") in roots:
                yield dict(base, kind="git", root=roots[ref["repository"]], path=ref["path"],
                           repository=ref["repository"], revision=ref["commit"])
            elif web and ref.get("url") and allowed(ref["url"]) and ref["region"] == "CN":
                yield dict(base, kind="public", url=ref["url"], published=ref.get("published"))


def allowed(url):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc in SITES and not parsed.query and not parsed.fragment


class Article(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url, self.ignore, self.text, self.links = url, 0, [], set()

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer"):
            self.ignore += 1
        if not self.ignore and tag == "a":
            link = urljoin(self.url, dict(attrs).get("href") or "")
            if allowed(link) and link != self.url and re.search(r"20(?:18|23|24)[-/]?\d", link):
                self.links.add(link)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer"):
            self.ignore = max(0, self.ignore - 1)
        if tag in ("p", "br", "h1", "h2", "li"):
            self.text.append("\n")

    def handle_data(self, data):
        if not self.ignore:
            self.text.append(data)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def public(source, cursor):
    url = source["url"]
    if not allowed(url):
        raise ValueError("Unregistered public origin")
    headers = {"If-None-Match": cursor["etag"]} if cursor.get("etag") else {}
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(Request(url, headers=headers), timeout=8) as response:
            raw = response.read(MAX_BYTES + 1)
            charset = response.headers.get_content_charset()
            etag = response.headers.get("ETag")
    except HTTPError as exc:
        if exc.code == 304 and headers:
            return None, cursor
        raise
    if len(raw) > MAX_BYTES:
        raise ValueError("Oversized document")
    parser = Article(url)
    parser.feed(raw.decode(charset or ("gb18030" if b"gb" in raw[:1000].lower() else "utf8"), errors="replace"))
    lines = [s.strip() for s in "".join(parser.text).splitlines()
             if re.search("地下城|勇士|任务|装备|背包|物品|副本|勋章|攻坚|冒险团|苏醒之森|盖波加", s)]
    if not lines:
        raise ValueError("No readable domain text")
    return "\n".join(lines), dict(etag=etag, links=sorted(parser.links)[:15])


def read(source, cursor):
    kind = source["kind"]
    if kind == "public":
        return public(source, cursor)
    if kind == "git":
        commit = source["revision"]
        path = source["path"]
        if not re.fullmatch("[0-9a-f]{40}", commit) or ".." in Path(path).parts or ":" in path:
            raise ValueError("Expected pinned Git source")
        git = ["git", "-C", str(source["root"])]
        obj = subprocess.check_output([*git, "rev-parse", f"{commit}:{path}"], stderr=subprocess.DEVNULL).decode().strip()
        if obj == cursor.get("blob"):
            return None, dict(blob=obj, revision=commit)
        if int(subprocess.check_output([*git, "cat-file", "-s", obj])) > MAX_BYTES:
            raise ValueError("Oversized source")
        raw = subprocess.check_output([*git, "cat-file", "blob", obj]).decode("utf-8-sig")
        if path.endswith((".cs", ".py", ".rs")):
            raw = "\n".join(line.strip() if re.search(r"\b(?:fn|def|class|void)\s+\w+", line)
                            else "" for line in raw.splitlines())
        return raw, dict(blob=obj, revision=commit)
    if kind not in ("markdown", "receipt"):
        raise ValueError("Unsupported document type")
    path = Path(source["path"])
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Oversized source")
    text = path.read_text(encoding="utf-8-sig")
    if kind == "markdown":
        if source.get("format") == "dnf-topics":
            from hashlib import sha256
            sha = sha256(text.encode()).hexdigest()
            return (None if cursor.get("sha256") == sha else text), dict(sha256=sha)
        return text, {}
    row = json.loads(text)
    if (row.get("game_version"), row.get("build")) != (source["version"], source["build"]):
        raise ValueError("Receipt scope mismatch")
    if not re.fullmatch(r"[a-z0-9_.]{1,96}", row["goal"]) or row["status"] not in ("passed", "failed", "blocked", "unknown"):
        raise ValueError("Invalid receipt")
    facts = {k: v for k, v in row.get("assertions", {}).items()
             if k in ("client_readback", "server_readback", "persisted", "reselected") and type(v) is bool}
    sequence = row.get("sequence")
    if sequence is not None and (type(sequence) is not int or sequence < 0):
        raise ValueError("Invalid receipt cursor")
    if cursor.get("cursor") is not None and (sequence is None or sequence < cursor["cursor"]):
        raise ValueError("Stale receipt")
    return json.dumps(dict(goal=row["goal"], status=row["status"], assertions=facts)), {"cursor": sequence}
