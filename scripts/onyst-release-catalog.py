"""Refresh the private catalog from GitHub. Run on the signing host, never in the API."""

from contextlib import suppress
from fcntl import flock, LOCK_EX
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

BASE = Path("/opt/tacticalrmm")
ROOT = BASE / "downloads/agent-releases"
CERT = BASE / "credentials/code-signing/tacticalrmm-csc.pem"
POLICY = BASE / "shared/api/tacticalrmm/private/onyst-agent-update-policy.json"
API = "https://api.github.com/repos/onyst-it/rmmagent/releases"
DOWNLOAD = "https://github.com/onyst-it/rmmagent/releases/download"
VERSION = re.compile(r"v((?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){3})")
PACKAGE = re.compile(
    r"windows-(?:amd64|386)\.exe|linux-(?:amd64|arm64|386|arm)|darwin-(?:amd64|arm64)"
)


def signed_hashes(directory):
    path = directory / "release-sha256.txt"
    if not path.is_file():
        return {}
    subprocess.run(
        [
            "openssl",
            "cms",
            "-verify",
            "-binary",
            "-inform",
            "DER",
            "-purpose",
            "any",
            "-nointern",
            "-certfile",
            str(CERT),
            "-CAfile",
            str(CERT),
            "-no-CApath",
            "-no-CAstore",
            "-in",
            str(path) + ".p7s",
            "-content",
            str(path),
            "-out",
            "/dev/null",
        ],
        check=True,
    )
    return {
        name: digest
        for digest, name in (row.split() for row in path.read_text().splitlines())
    }


def catalog(policy):
    result = {}
    for page in range(1, 11):
        req = Request(
            f"{API}?per_page=100&page={page}",
            headers={"User-Agent": "ONYST-release-verifier"},
        )
        with urlopen(req, timeout=15) as response:
            if response.url != req.full_url:
                raise ValueError("Unexpected redirect")
            releases = json.loads(response.read(8_388_608))
        if not isinstance(releases, list):
            raise ValueError("Invalid GitHub release list")
        for release in releases:
            match = VERSION.fullmatch(release["tag_name"])
            if (
                not match
                or release["draft"]
                or release["prerelease"]
                or not release["published_at"]
            ):
                continue
            version = match[1]
            directory = ROOT / version
            if not directory.is_dir() or directory.is_symlink():
                continue
            # This first release predates the joint manifest. Only the existing
            # production runtime pins are accepted for this specific bridge.
            pins = (
                policy["sha256"] if version == "2.12.0.12" else signed_hashes(directory)
            )
            prefix = f"tacticalagent-v{version}-"
            for asset in release["assets"]:
                name = asset["name"]
                platform = name.removeprefix(prefix)
                if not name.startswith(prefix) or not PACKAGE.fullmatch(platform):
                    continue
                digest = pins.get(name)
                if not digest:
                    continue
                path = directory / name
                if (
                    asset["state"] != "uploaded"
                    or asset["browser_download_url"] != f"{DOWNLOAD}/v{version}/{name}"
                    or asset.get("digest") != "sha256:" + digest
                    or path.is_symlink()
                    or path.stat().st_size != asset["size"]
                    or not 0 < asset["size"] < 134217728
                    or sha256(path.read_bytes()).hexdigest() != digest
                ):
                    raise ValueError("Release verification failed for " + name)
                result.setdefault(version, {})[platform] = digest
        if len(releases) < 100:
            break
    if not result:
        raise ValueError("No approved releases")
    return result


def main():
    before = POLICY.read_bytes()
    policy = json.loads(before)
    approved = catalog(policy)
    if set(policy.get("catalog", {})) - set(approved):
        raise ValueError("A published release disappeared. Review before removal.")
    policy["catalog"] = approved
    print(
        "Verified GitHub releases", sorted((v, sorted(a)) for v, a in approved.items())
    )
    if len(sys.argv) == 2 and sys.argv[1] == "--check":
        return
    if len(sys.argv) != 2 or sys.argv[1] != "--sync":
        raise ValueError("Specify --check or --sync")
    if policy == json.loads(before):
        return
    st = POLICY.stat()
    fd, tmp = tempfile.mkstemp(dir=POLICY.parent)
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(policy, out, sort_keys=True)
            out.flush()
            os.fchown(out.fileno(), st.st_uid, st.st_gid)
            os.fchmod(out.fileno(), st.st_mode & 0o777)
            os.fsync(out.fileno())
        if POLICY.read_bytes() != before:
            raise ValueError("Policy changed concurrently")
        os.replace(tmp, POLICY)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(tmp)


if __name__ == "__main__":
    with open("/run/onyst-release-catalog.lock", "a") as lock:
        flock(lock, LOCK_EX)
        main()
