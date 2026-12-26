"""Pull tested candidates into a bounded, unprivileged cache. Never execute them."""

import hashlib
import io
import json
import os
import re
import stat
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from time import time

COMPONENTS = {
    "backend": ("tacticalrmm", "ci-tests.yml"),
    "dashboard": ("tacticalrmm-web", "frontend-linting.yml"),
}
MAX_BYTES = 64 * 1024 * 1024
ALLOWED = {"api.github.com", "github.com", "release-assets.githubusercontent.com"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def trusted(url):
    parts = urllib.parse.urlsplit(url)
    require(parts.scheme == "https" and parts.netloc in ALLOWED, "unexpected URL")
    return url


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, trusted(newurl))


def fetch(url, limit=2 * 1024 * 1024):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}), Redirects())
    req = urllib.request.Request(
        trusted(url), headers={"User-Agent": "ONYST-candidate-reader"}
    )
    with op.open(req, timeout=25) as stream:
        body = stream.read(limit + 1)
    require(len(body) <= limit, "size limit")
    return body


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def validate(kind, data):
    require(kind in COMPONENTS and 0 < len(data) <= MAX_BYTES, "archive size")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        items = z.infolist()
        require(0 < len(items) <= 6000, "archive member count")
        require(sum(e.file_size for e in items) <= 160 * 1024 * 1024, "expanded size")
        seen = set()
        for e in items:
            name = e.filename.rstrip("/")
            mode = stat.S_IFMT(e.external_attr >> 16)
            require(
                mode in (0, stat.S_IFDIR if e.is_dir() else stat.S_IFREG),
                "special entry",
            )
            require(
                e.orig_filename == e.filename and name not in seen, "duplicate name"
            )
            seen.add(name)
            parts = name.split("/")
            require(all(p not in ("", ".", "..") for p in parts), "unsafe path")
            require(
                "\\" not in name and ":" not in name and name.isprintable(),
                "invalid path",
            )
            require(
                not any(p in (".git", "node_modules", "__pycache__") for p in parts),
                "non-runtime file",
            )
            require(
                parts[-1]
                not in ("env-config.js", "local_settings.py", ".env", "app.ini")
                and not name.endswith((".pem", ".key", ".p12", ".pyc")),
                "private file",
            )
            if "private" in parts:
                require(
                    e.is_dir() or (parts[-1] == ".gitkeep" and not e.file_size),
                    "private directory",
                )
        require(z.testzip() is None, "bad ZIP checksum")
        if kind == "backend":
            require(
                {
                    "manage.py",
                    "agents/overview_vault.py",
                    "agents/rotation.py",
                    "accounts/views.py",
                    "apiv3/asset_fields.py",
                }
                <= seen,
                "incomplete API",
            )
            text = z.read("tacticalrmm/settings.py").decode()
            version = re.search(r'^TRMM_VERSION = "(\d+\.\d+\.\d+)"', text, re.M)
            revision = re.search(r"^ONYST_TRMM_REVISION = (\d+)$", text, re.M)
            require(version and revision, "missing API version")
            return version[1] + "." + revision[1]
        html = z.read("index.html").decode()
        folder = re.search(r"/(onyst-editor-[a-f0-9]{16})/editor.css", html)
        require(folder and "/env-config.js" in html, "dashboard runtime links")
        for asset in [
            "editor.js",
            "editor.css",
            "js.worker.js",
            "html.worker.js",
            "css.worker.js",
            "json.worker.js",
            "editor.worker.js",
        ]:
            require(
                z.getinfo(folder[1] + "/" + asset).file_size > 0, "empty Monaco file"
            )
        entries = re.findall(r'src="/([a-f0-9]+\.js)"', html)
        require(len(entries) == 1 and entries[0] in seen, "dashboard entry")
        return entries[0]


def candidate(kind, directory):
    name, workflow = COMPONENTS[kind]
    repo = "onyst-it/" + name
    api = "https://api.github.com/repos/" + repo

    def get(path):
        return json.loads(fetch(api + path))

    sha = get("/commits/master")["sha"]
    require(re.fullmatch("[a-f0-9]{40}", sha), "invalid commit")
    result = get(
        "/actions/workflows/" + workflow + "/runs?branch=master&event=push&per_page=1"
    )
    run = result["workflow_runs"][0]
    require(
        run["path"] == ".github/workflows/" + workflow
        and run["event"] == "push"
        and run["head_branch"] == "master"
        and run["head_sha"] == sha
        and run["repository"]["full_name"] == repo,
        "workflow mismatch",
    )
    if run["status"] != "completed":
        return None
    require(run["conclusion"] == "success", "master checks failed")
    tag = "onyst-candidate-" + sha
    release = get("/releases/tags/" + tag)
    require(
        release["tag_name"] == tag
        and release["prerelease"]
        and not release["draft"]
        and release["target_commitish"] == sha,
        "release does not match master",
    )
    (asset,) = release["assets"]
    filename = kind + ".zip"
    url = "https://github.com/" + repo + "/releases/download/" + tag + "/" + filename
    require(
        asset["name"] == filename
        and asset["browser_download_url"] == url
        and asset["state"] == "uploaded"
        and 0 < asset["size"] <= MAX_BYTES
        and re.fullmatch(r"sha256:[a-f0-9]{64}", asset["digest"]),
        "asset mismatch",
    )
    expected = asset["digest"].split(":")[1]
    dest = directory / filename
    data = b""
    if (
        dest.is_file()
        and not dest.is_symlink()
        and dest.stat().st_size == asset["size"]
    ):
        data = dest.read_bytes()
    if digest(data) != expected:
        data = fetch(url, asset["size"])
    require(len(data) == asset["size"] and digest(data) == expected, "digest mismatch")
    version = validate(kind, data)
    return dict(commit=sha, run=run["id"], sha256=expected, build=version), data


def fingerprint(pair):
    return digest(json.dumps(pair, sort_keys=True, separators=(",", ":")).encode())


def pull(root):
    root = Path(root)
    receipt = root / "ready.json"
    receipt.unlink(missing_ok=True)
    pair = {}
    for part in COMPONENTS:
        result = candidate(part, root)
        if not result:
            print(part, "waiting for CI")
            return
        info, data = result
        pair[part] = info
        path = root / (part + ".zip")
        if (
            not path.is_file()
            or path.is_symlink()
            or digest(path.read_bytes()) != info["sha256"]
        ):
            atomic(path, data)
        print(part, info["commit"], info["build"], "verified")
    record = dict(components=pair, fingerprint=fingerprint(pair), checked=int(time()))
    atomic(receipt, json.dumps(record, sort_keys=True, indent=2).encode())
    print("Verified pair", record["fingerprint"], "pending release approval")


if __name__ == "__main__":
    try:
        pull(os.environ["STATE_DIRECTORY"])
    except Exception as exc:
        # A redirect may contain a temporary signed URL. Do not log it.
        reason = str(exc) if type(exc) is ValueError and len(str(exc)) <= 60 else ""
        print(
            "Release check failed:",
            type(exc).__name__,
            getattr(exc, "code", ""),
            reason,
        )
        raise SystemExit(1) from None
