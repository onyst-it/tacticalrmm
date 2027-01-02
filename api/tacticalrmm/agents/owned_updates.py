"""Select a digest-pinned ONYST agent update from the configured policy."""

import base64
import hashlib
import json
import re
import subprocess
import tempfile
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from packaging.version import InvalidVersion, Version

RELEASE_ROOT = "https://rmm.onyst.it/downloads/agent-releases"
LOCAL_RELEASE_ROOT = "https://rmm.onyst.it:18443/downloads/agent-releases"
RELEASE_VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:[.](?:0|[1-9][0-9]*)){3}")
RECOVERY_MIN_VERSION = Version("2.12.0.9")
SUPPORTED = {
    "windows": frozenset({"amd64", "386"}),
    "linux": frozenset({"amd64", "arm64", "386", "arm"}),
    "darwin": frozenset({"amd64", "arm64"}),
}
CATALOG_REPO = "onyst-it/rmmagent"
CATALOG_API = "https://api.github.com/repos/" + CATALOG_REPO
CATALOG_DOWNLOAD = "https://github.com/" + CATALOG_REPO + "/releases/download"
CATALOG_SIGNER = "10899f766180e684b9a932990a1bb957e572b5f0a890d72a907a35f5a8ad9e3e"
CATALOG_PLATFORMS = ("windows-amd64.exe", "linux-amd64")
CATALOG_PACKAGE = re.compile(
    r"windows-(?:amd64|386)\.exe|linux-(?:amd64|386|arm64|arm)|darwin-(?:amd64|arm64)"
)
CATALOG_DIGEST = re.compile("[a-f0-9]{64}")
CATALOG_COMMIT = re.compile("[a-f0-9]{40}")


def catalog_require(condition, reason):
    if not condition:
        raise ValueError(reason)


def merge_verified_catalog(base, saved):
    """Merge internally verified pins without replacing an immutable digest."""
    result = {}
    for catalog in (base, saved):
        catalog_require(
            isinstance(catalog, dict) and len(catalog) <= 1000, "Invalid catalog"
        )
        for version, pins in catalog.items():
            catalog_require(
                isinstance(version, str)
                and len(version) <= 23
                and RELEASE_VERSION.fullmatch(version)
                and max(map(int, version.split("."))) <= 65535,
                "Invalid catalog version",
            )
            catalog_require(
                isinstance(pins, dict) and 0 < len(pins) <= 8,
                "Invalid catalog packages",
            )
            target = result.setdefault(version, {})
            for platform, digest in pins.items():
                catalog_require(
                    isinstance(platform, str)
                    and CATALOG_PACKAGE.fullmatch(platform)
                    and isinstance(digest, str)
                    and CATALOG_DIGEST.fullmatch(digest),
                    "Invalid catalog digest",
                )
                catalog_require(
                    platform not in target or target[platform] == digest,
                    "An approved runtime digest changed",
                )
                target[platform] = digest
    return result


class CatalogRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, url):
        # GitHub metadata never redirects. Versioned receipt and runtime
        # downloads may move only to GitHub's dedicated release asset host.
        before, after = urlsplit(req.full_url), urlsplit(url)
        catalog_require(
            (
                req.full_url.startswith(CATALOG_DOWNLOAD + "/")
                or before.hostname == "release-assets.githubusercontent.com"
            )
            and after.scheme == "https"
            and after.hostname == "release-assets.githubusercontent.com"
            and after.port in (None, 443)
            and not after.username
            and not after.password,
            "Unexpected catalog redirect",
        )
        return super().redirect_request(req, fp, code, msg, headers, url)


def catalog_fetch(url, limit, *, digest=None, size=None):
    """Read bounded HTTPS metadata, or hash a runtime without saving/executing it."""
    catalog_require(
        isinstance(url, str)
        and (
            url.startswith(CATALOG_API + "/") or url.startswith(CATALOG_DOWNLOAD + "/")
        ),
        "Unexpected catalog URL",
    )
    request = Request(
        url,
        headers={
            "User-Agent": "ONYST-release-verifier",
            "Accept": "application/vnd.github+json",
        },
    )
    data, count = [], 0
    hashed = hashlib.sha256()
    # Keep TLS verification and the deployment's configured HTTPS proxy.
    with build_opener(CatalogRedirect()).open(request, timeout=10) as response:
        while chunk := response.read(64 * 1024):
            count += len(chunk)
            catalog_require(count <= limit, "Catalog response exceeded its size limit")
            if digest is None:
                data.append(chunk)
            else:
                hashed.update(chunk)
    if digest is not None:
        catalog_require(
            count == size and hashed.hexdigest() == digest,
            "Runtime download does not match its signed digest",
        )
        return None
    return b"".join(data)


def catalog_json(path):
    return json.loads(catalog_fetch(CATALOG_API + "/" + path, 8 * 1024**2))


def verify_catalog_receipt(proof):
    """Verify a public CMS receipt using the same signer pin as publication."""
    catalog_require(
        isinstance(proof, bytes) and 0 < len(proof) <= 16384, "Invalid receipt"
    )
    with tempfile.TemporaryDirectory(prefix="trmm-catalog-") as tmp:
        cert = Path(tmp) / "signer.pem"

        def openssl(*args, data=None):
            return subprocess.check_output(
                ["openssl", *args],
                input=data,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )

        # -noverify still verifies the CMS signature. Extract its actual signer,
        # pin that certificate, then repeat verification against only that trust.
        content = openssl(
            "cms",
            "-verify",
            "-binary",
            "-inform",
            "DER",
            "-noverify",
            "-signer",
            str(cert),
            data=proof,
        )
        catalog_require(
            cert.read_bytes().count(b"BEGIN CERTIFICATE") == 1,
            "Unexpected receipt signers",
        )
        der = openssl("x509", "-in", str(cert), "-outform", "DER")
        catalog_require(
            hashlib.sha256(der).hexdigest() == CATALOG_SIGNER,
            "Untrusted catalog signer",
        )
        openssl("x509", "-in", str(cert), "-checkend", "0", "-noout")
        verified = openssl(
            "cms",
            "-verify",
            "-binary",
            "-inform",
            "DER",
            "-purpose",
            "any",
            "-nointern",
            "-certfile",
            str(cert),
            "-CAfile",
            str(cert),
            "-no-CApath",
            "-no-CAstore",
            data=proof,
        )
        catalog_require(verified == content, "Receipt content changed")
        return verified


def parse_catalog_receipt(data, version):
    lines = data.decode("ascii").splitlines()
    catalog_require(len(lines) == 3, "Invalid catalog receipt layout")
    binding = lines[0].split(" ")
    catalog_require(
        len(binding) == 4
        and CATALOG_COMMIT.fullmatch(binding[0])
        and binding[1] == version
        and re.fullmatch("[1-9][0-9]{0,19}", binding[2])
        and CATALOG_DIGEST.fullmatch(binding[3]),
        "Invalid catalog build binding",
    )
    pins = {}
    for suffix, line in zip(CATALOG_PLATFORMS, lines[1:]):
        fields = line.split("  ")
        catalog_require(
            len(fields) == 2
            and CATALOG_DIGEST.fullmatch(fields[0])
            and fields[1] == f"tacticalagent-v{version}-{suffix}",
            "Invalid signed package binding",
        )
        pins[suffix] = fields[0]
    return binding[0], int(binding[2]), binding[3], pins


def catalog_assets(release, version, pins):
    assets = release.get("assets")
    catalog_require(isinstance(assets, list), "Invalid release assets")
    result = {}
    for suffix, digest in pins.items():
        name = f"tacticalagent-v{version}-{suffix}"
        matching = [asset for asset in assets if asset.get("name") == name]
        catalog_require(len(matching) == 1, "Missing or duplicate runtime asset")
        asset = matching[0]
        catalog_require(
            asset.get("state") == "uploaded"
            and asset.get("browser_download_url")
            == f"{CATALOG_DOWNLOAD}/v{version}/{name}"
            and asset.get("digest") == "sha256:" + digest
            and type(asset.get("size")) is int
            and 0 < asset["size"] <= 64 * 1024**2,
            "Release asset differs from its approved digest",
        )
        result[suffix] = asset
    return result


def fetch_catalog_receipt(release, version):
    """Fetch the bounded CMS proof from this exact stable GitHub release."""
    assets = release.get("assets")
    catalog_require(isinstance(assets, list), "Invalid release assets")
    matching = [
        asset
        for asset in assets
        if isinstance(asset, dict) and asset.get("name") == "release-proof.p7m"
    ]
    catalog_require(len(matching) == 1, "Missing or duplicate signing receipt")
    asset = matching[0]
    url = f"{CATALOG_DOWNLOAD}/v{version}/release-proof.p7m"
    digest = asset.get("digest")
    catalog_require(
        asset.get("state") == "uploaded"
        and asset.get("browser_download_url") == url
        and type(asset.get("size")) is int
        and 0 < asset["size"] <= 16384
        and isinstance(digest, str)
        and digest.startswith("sha256:")
        and CATALOG_DIGEST.fullmatch(digest[7:]),
        "Invalid signing receipt asset",
    )
    proof = catalog_fetch(url, 16384)
    catalog_require(
        len(proof) == asset["size"] and hashlib.sha256(proof).hexdigest() == digest[7:],
        "Signing receipt differs from its release asset digest",
    )
    return proof


def verify_catalog_tag(sha, version):
    tag = catalog_json("git/ref/tags/v" + version).get("object", {})
    if tag.get("type") == "tag" and CATALOG_COMMIT.fullmatch(tag.get("sha", "")):
        tag = catalog_json("git/tags/" + tag["sha"]).get("object", {})
    catalog_require(
        tag.get("type") == "commit" and tag.get("sha") == sha, "Tag binding"
    )


def verified_github_catalog(existing_catalog):
    """Return verified pins. No host files, signing keys, or runtime execution."""
    existing = merge_verified_catalog(existing_catalog, {})
    ledger = catalog_json("contents/releases/approved.json?ref=master")
    # GitHub's contents endpoint uses base64 unless a raw media type is requested.
    if isinstance(ledger, dict) and ledger.get("encoding") == "base64":
        encoded = "".join(ledger["content"].split())
        ledger = json.loads(base64.b64decode(encoded, validate=True))
    catalog_require(isinstance(ledger, dict) and len(ledger) <= 1000, "Invalid ledger")
    found, result = set(), {}
    for page in range(1, 11):
        releases = catalog_json(f"releases?per_page=100&page={page}")
        catalog_require(isinstance(releases, list), "Invalid release list")
        for release in releases:
            catalog_require(isinstance(release, dict), "Invalid release metadata")
            tag = release.get("tag_name", "")
            version = tag[1:] if isinstance(tag, str) and tag.startswith("v") else ""
            if (
                len(version) > 23
                or not RELEASE_VERSION.fullmatch(version)
                or max(map(int, version.split("."))) > 65535
                or release.get("draft") is not False
                or release.get("prerelease") is not False
                or not release.get("published_at")
            ):
                continue
            catalog_require(version not in found, "Duplicate release version")
            found.add(version)
            if version in existing:
                catalog_assets(release, version, existing[version])
                result[version] = dict(existing[version])
                continue
            approved = ledger.get(version)
            catalog_require(
                approved is not None, "Stable release awaits publisher approval"
            )
            proof = fetch_catalog_receipt(release, version)
            sha, _run_id, _artifact_digest, pins = parse_catalog_receipt(
                verify_catalog_receipt(proof), version
            )
            catalog_require(
                isinstance(approved, dict)
                and approved.get("commit") == sha
                and approved.get("artifacts") == pins
                and release.get("target_commitish") == sha,
                "Release, publisher ledger and signed receipt disagree",
            )
            # The signed receipt durably attests the completed build. Unsigned
            # CI artifacts expire after seven days and are not runtime trust.
            verify_catalog_tag(sha, version)
            for suffix, asset in catalog_assets(release, version, pins).items():
                catalog_fetch(
                    asset["browser_download_url"],
                    64 * 1024**2,
                    digest=pins[suffix],
                    size=asset["size"],
                )
            result[version] = pins
        if len(releases) < 100:
            break
    else:
        raise ValueError("Release list exceeded its page limit")
    catalog_require(not (set(existing) - found), "An approved release disappeared")
    catalog_require(result, "No verified releases")
    return merge_verified_catalog(existing, result)


def owned_release():
    policy_file = getattr(settings, "ONYST_AGENT_UPDATE_POLICY_FILE", None)
    if policy_file is None:
        return None
    try:
        release = json.loads(Path(policy_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"pause_auto": True}
    if isinstance(release, dict) and "catalog" in release:
        from core.models import AgentUpdatePolicy
        from agents.update_groups import DEFAULT, releases

        if not isinstance(release["catalog"], dict) or not releases(release):
            return {"pause_auto": True}
        state = AgentUpdatePolicy.objects.filter(pk=1).first()
        cached = state.catalog_sync if state else None
        try:
            release["catalog"] = merge_verified_catalog(
                release["catalog"],
                cached.get("verified_catalog", {}) if isinstance(cached, dict) else {},
            )
        except ValueError:
            return {"pause_auto": True}
        release["groups"] = (state.groups if state else []) or [DEFAULT]
        release["revision"] = state.revision if state else 0
        release["version"] = releases(release)[0]
    return release if isinstance(release, dict) else {"pause_auto": True}


def owned_update_payload(agent_id, platform, arch, current, release=None):
    if release is None:
        release = owned_release()
    if not isinstance(release, dict):
        return None
    approved_ids = release.get("pilot_agent_ids")
    if not isinstance(approved_ids, list) or agent_id not in approved_ids:
        return None
    version = release.get("version")
    if not isinstance(version, str) or not RELEASE_VERSION.fullmatch(version):
        return None
    if not isinstance(current, str) or not RELEASE_VERSION.fullmatch(current):
        return None
    try:
        installed = Version(current)
        if installed >= Version(version):
            return None
    except (InvalidVersion, TypeError):
        return None
    if arch not in SUPPORTED.get(platform, ()):
        return None

    suffix = ".exe" if platform == "windows" else ""
    if installed < RECOVERY_MIN_VERSION:
        # Legacy Windows agents execute an installer. Recovery-capable agents
        # verify and swap the runtime themselves. Never substitute one for the other.
        allowed = release.get("legacy_windows_versions")
        if (
            platform != "windows"
            or not isinstance(allowed, list)
            or current not in allowed
        ):
            return None
        suffix = "-ota.exe"
    filename = f"tacticalagent-v{version}-{platform}-{arch}{suffix}"
    digests = release.get("sha256")
    digest = digests.get(filename) if isinstance(digests, dict) else None
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        return None
    local_ids = release.get("local_agent_ids")
    base = (
        LOCAL_RELEASE_ROOT
        if isinstance(local_ids, list) and agent_id in local_ids
        else RELEASE_ROOT
    )
    return {
        "url": f"{base}/{version}/{filename}",
        "version": version,
        "inno": filename,
        "sha256": digest,
    }


def eligible_update_ids(agents, release):
    if release is not None and "catalog" in release:
        from agents.update_groups import resolve

        return [a.agent_id for a in agents if resolve(a, release)["payload"]]
    if release is not None:
        approved_ids = release.get("pilot_agent_ids")
        if not isinstance(approved_ids, list):
            return []
        return [
            agent.agent_id
            for agent in agents
            if owned_update_payload(
                agent.agent_id, agent.plat, agent.goarch, agent.version, release
            )
        ]

    target = Version(settings.LATEST_AGENT_VER)
    eligible = []
    for agent in agents:
        with suppress(InvalidVersion, TypeError):
            if Version(agent.version) < target:
                eligible.append(agent.agent_id)
    return eligible
