import base64
import copy
import hashlib
import io
import json
import shutil
import subprocess
from pathlib import Path
from urllib.request import Request

import pytest
from django.test import override_settings

from agents import owned_updates as updates
from core.models import AgentUpdatePolicy

OLD, NEW = "2.12.0.16", "2.12.0.17"
SHA, INPUT_DIGEST = "1" * 40, "9" * 64
WINDOWS, LINUX = b"signed Windows fixture", b"signed Linux fixture"
PINS = {
    "windows-amd64.exe": hashlib.sha256(WINDOWS).hexdigest(),
    "linux-amd64": hashlib.sha256(LINUX).hexdigest(),
}
EXISTING = {OLD: {"windows-amd64.exe": "a" * 64, "linux-amd64": "b" * 64}}


@pytest.fixture(scope="module")
def signed_catalog_receipt(tmp_path_factory):
    # Only a disposable fixture identity is created. No deployment keys are used.
    assert shutil.which("openssl"), "Catalog verification requires OpenSSL"
    root = tmp_path_factory.mktemp("catalog-signer")

    def command(*args, data=None):
        return subprocess.check_output(
            ["openssl", *args], cwd=root, input=data, stderr=subprocess.DEVNULL
        )

    command(
        "req",
        "-new",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-x509",
        "-days",
        "1",
        "-subj",
        "/CN=catalog-fixture",
        "-keyout",
        "fixture.key",
        "-out",
        "fixture.pem",
    )
    content = (
        f"{SHA} {NEW} 77 {INPUT_DIGEST}\n"
        + "".join(
            f"{PINS[suffix]}  tacticalagent-v{NEW}-{suffix}\n"
            for suffix in updates.CATALOG_PLATFORMS
        )
    ).encode()
    proof = command(
        "cms",
        "-sign",
        "-binary",
        "-nodetach",
        "-nosmimecap",
        "-outform",
        "DER",
        "-signer",
        "fixture.pem",
        "-inkey",
        "fixture.key",
        data=content,
    )
    der = command("x509", "-in", "fixture.pem", "-outform", "DER")
    return proof, content, hashlib.sha256(der).hexdigest()


def release(version, pins):
    return {
        "tag_name": "v" + version,
        "target_commitish": SHA,
        "draft": False,
        "prerelease": False,
        "published_at": "2027-01-02T11:27:00Z",
        "assets": [
            {
                "name": f"tacticalagent-v{version}-{suffix}",
                "browser_download_url": (
                    f"{updates.CATALOG_DOWNLOAD}/v{version}/tacticalagent-v{version}-{suffix}"
                ),
                "state": "uploaded",
                "digest": "sha256:" + digest,
                "size": len(WINDOWS if suffix.startswith("windows") else LINUX),
            }
            for suffix, digest in pins.items()
        ],
    }


def network_fixture(monkeypatch, signed_catalog_receipt):
    proof, _, pin = signed_catalog_receipt
    ledger = {NEW: {"commit": SHA, "artifacts": PINS}}
    current = release(NEW, PINS)
    current["assets"].append(
        {
            "name": "release-proof.p7m",
            "browser_download_url": f"{updates.CATALOG_DOWNLOAD}/v{NEW}/release-proof.p7m",
            "state": "uploaded",
            "digest": "sha256:" + hashlib.sha256(proof).hexdigest(),
            "size": len(proof),
        }
    )
    urls = {
        updates.CATALOG_API
        + "/contents/releases/approved.json?ref=master": {
            "encoding": "base64",
            "content": base64.b64encode(json.dumps(ledger).encode()).decode(),
        },
        updates.CATALOG_API
        + "/releases?per_page=100&page=1": [
            current,
            release(OLD, EXISTING[OLD]),
        ],
        updates.CATALOG_API
        + "/git/ref/tags/v"
        + NEW: {"object": {"type": "commit", "sha": SHA}},
        f"{updates.CATALOG_DOWNLOAD}/v{NEW}/release-proof.p7m": proof,
        f"{updates.CATALOG_DOWNLOAD}/v{NEW}/tacticalagent-v{NEW}-windows-amd64.exe": WINDOWS,
        f"{updates.CATALOG_DOWNLOAD}/v{NEW}/tacticalagent-v{NEW}-linux-amd64": LINUX,
    }
    seen = []

    class Opener:
        def open(self, request, timeout):
            assert timeout == 10
            seen.append(request.full_url)
            value = urls[request.full_url]
            return io.BytesIO(
                value if isinstance(value, bytes) else json.dumps(value).encode()
            )

    monkeypatch.setattr(updates, "CATALOG_SIGNER", pin)
    monkeypatch.setattr(updates, "build_opener", lambda *_: Opener())
    return urls, seen


def test_import_verifies_signed_public_release_without_host_access(
    monkeypatch, signed_catalog_receipt
):
    _, seen = network_fixture(monkeypatch, signed_catalog_receipt)
    original = copy.deepcopy(EXISTING)
    assert updates.verified_github_catalog(EXISTING) == {**EXISTING, NEW: PINS}
    assert EXISTING == original
    assert not any("/actions/" in url for url in seen)
    assert not any(f"/v{OLD}/" in url for url in seen)
    assert any(url.endswith("-windows-amd64.exe") for url in seen)
    assert any(url.endswith("-linux-amd64") for url in seen)
    assert f"{updates.CATALOG_DOWNLOAD}/v{NEW}/release-proof.p7m" in seen
    assert not any(url.startswith(updates.RELEASE_ROOT + "/") for url in seen)


@pytest.mark.parametrize(
    "fault",
    ["missing", "duplicate", "url", "state", "size", "digest", "bytes"],
)
def test_receipt_requires_the_exact_intact_github_asset(
    monkeypatch, signed_catalog_receipt, fault
):
    urls, seen = network_fixture(monkeypatch, signed_catalog_receipt)
    current = urls[updates.CATALOG_API + "/releases?per_page=100&page=1"][0]
    asset = current["assets"][-1]
    if fault == "missing":
        current["assets"].pop()
    elif fault == "duplicate":
        current["assets"].append(copy.deepcopy(asset))
    elif fault == "url":
        asset["browser_download_url"] = (
            f"{updates.RELEASE_ROOT}/{NEW}/release-proof.p7m"
        )
    elif fault == "state":
        asset["state"] = "new"
    elif fault == "size":
        asset["size"] = 16385
    elif fault == "digest":
        asset["digest"] = "sha256:" + "0" * 64
    else:
        url = f"{updates.CATALOG_DOWNLOAD}/v{NEW}/release-proof.p7m"
        proof = urls[url]
        urls[url] = bytes([proof[0] ^ 1]) + proof[1:]
    original = copy.deepcopy(EXISTING)
    with pytest.raises(ValueError):
        updates.verified_github_catalog(EXISTING)
    assert EXISTING == original
    assert not any(url.startswith(updates.RELEASE_ROOT + "/") for url in seen)


def test_existing_trusted_releases_need_no_new_receipt_asset(
    monkeypatch, signed_catalog_receipt
):
    urls, seen = network_fixture(monkeypatch, signed_catalog_receipt)
    current = urls[updates.CATALOG_API + "/releases?per_page=100&page=1"][0]
    current["assets"].pop()
    trusted = {**EXISTING, NEW: PINS}
    assert updates.verified_github_catalog(trusted) == trusted
    assert not any(url.endswith("release-proof.p7m") for url in seen)


@pytest.mark.parametrize(
    "fault",
    ["ledger", "tag", "target", "asset-digest", "asset-url", "asset-size", "binary"],
)
def test_bad_release_never_returns_new_pins(monkeypatch, signed_catalog_receipt, fault):
    urls, _ = network_fixture(monkeypatch, signed_catalog_receipt)
    listings = urls[updates.CATALOG_API + "/releases?per_page=100&page=1"]
    if fault == "ledger":
        urls[updates.CATALOG_API + "/contents/releases/approved.json?ref=master"] = {
            NEW: {"commit": "2" * 40, "artifacts": PINS}
        }
    elif fault == "tag":
        urls[updates.CATALOG_API + "/git/ref/tags/v" + NEW]["object"]["sha"] = "2" * 40
    elif fault == "target":
        listings[0]["target_commitish"] = "master"
    elif fault == "asset-digest":
        listings[0]["assets"][0]["digest"] = "sha256:" + "0" * 64
    elif fault == "asset-url":
        listings[0]["assets"][0][
            "browser_download_url"
        ] = "https://example.invalid/runtime.exe"
    elif fault == "asset-size":
        listings[0]["assets"][0]["size"] = 65 * 1024**2
    else:
        url = (
            f"{updates.CATALOG_DOWNLOAD}/v{NEW}/tacticalagent-v{NEW}-windows-amd64.exe"
        )
        urls[url] = bytes([WINDOWS[0] ^ 1]) + WINDOWS[1:]
    original = copy.deepcopy(EXISTING)
    with pytest.raises(ValueError):
        updates.verified_github_catalog(EXISTING)
    assert EXISTING == original


def test_cms_requires_pinned_signer_and_untampered_content(
    monkeypatch, signed_catalog_receipt
):
    proof, content, pin = signed_catalog_receipt
    monkeypatch.setattr(updates, "CATALOG_SIGNER", pin)
    assert updates.verify_catalog_receipt(proof) == content
    monkeypatch.setattr(updates, "CATALOG_SIGNER", "0" * 64)
    with pytest.raises(ValueError, match="Untrusted"):
        updates.verify_catalog_receipt(proof)
    monkeypatch.setattr(updates, "CATALOG_SIGNER", pin)
    changed = proof.replace(PINS["windows-amd64.exe"].encode(), b"0" * 64, 1)
    assert changed != proof
    with pytest.raises(subprocess.CalledProcessError):
        updates.verify_catalog_receipt(changed)


def test_http_limits_and_redirect_allowlist(monkeypatch):
    class Opener:
        def open(self, *_args, **_kwargs):
            return io.BytesIO(b"x" * 20)

    monkeypatch.setattr(updates, "build_opener", lambda *_: Opener())
    with pytest.raises(ValueError, match="size limit"):
        updates.catalog_fetch(updates.CATALOG_API + "/releases", 10)
    with pytest.raises(ValueError, match="Unexpected catalog URL"):
        updates.catalog_fetch("http://api.github.com/anything", 10)
    with pytest.raises(ValueError, match="Unexpected catalog URL"):
        updates.catalog_fetch(f"{updates.RELEASE_ROOT}/{NEW}/release-proof.p7m", 16384)
    handler = updates.CatalogRedirect()
    source = Request(updates.CATALOG_DOWNLOAD + "/v1.2.3.4/agent.exe")
    allowed = "https://release-assets.githubusercontent.com/download?signature=fixture"
    assert (
        handler.redirect_request(source, None, 302, "", {}, allowed).full_url == allowed
    )
    for destination in (
        "http://release-assets.githubusercontent.com/download",
        "https://release-assets.githubusercontent.com.evil.invalid/download",
        "https://user@release-assets.githubusercontent.com/download",
        "https://example.invalid/download",
    ):
        with pytest.raises(ValueError):
            handler.redirect_request(source, None, 302, "", {}, destination)
    with pytest.raises(ValueError):
        handler.redirect_request(
            Request(updates.CATALOG_API + "/releases"), None, 302, "", {}, allowed
        )


def test_missing_cached_release_and_duplicate_versions_fail(
    monkeypatch, signed_catalog_receipt
):
    urls, _ = network_fixture(monkeypatch, signed_catalog_receipt)
    key = updates.CATALOG_API + "/releases?per_page=100&page=1"
    urls[key] = urls[key][:1]
    with pytest.raises(ValueError, match="disappeared"):
        updates.verified_github_catalog(EXISTING)
    urls[key].append(copy.deepcopy(urls[key][0]))
    with pytest.raises(ValueError, match="Duplicate"):
        updates.verified_github_catalog({})


def test_catalog_merge_preserves_immutable_pins():
    assert updates.merge_verified_catalog(EXISTING, {NEW: PINS}) == {
        **EXISTING,
        NEW: PINS,
    }
    bad = {OLD: {"windows-amd64.exe": "c" * 64}}
    with pytest.raises(ValueError, match="changed"):
        updates.merge_verified_catalog(EXISTING, bad)
    for bad in (
        {"bad": PINS},
        {NEW: {"other": "c" * 64}},
        {NEW: {"linux-amd64": "bad"}},
    ):
        with pytest.raises(ValueError):
            updates.merge_verified_catalog({}, bad)


@pytest.mark.django_db
def test_owned_release_uses_last_verified_cache_during_failed_retry(tmp_path):
    policy = Path(tmp_path) / "policy.json"
    policy.write_text(json.dumps({"catalog": EXISTING, "pause_auto": False}))
    row = AgentUpdatePolicy.objects.create(
        pk=1,
        catalog_sync={"state": "failed", "verified_catalog": {NEW: PINS}},
    )
    with override_settings(ONYST_AGENT_UPDATE_POLICY_FILE=policy):
        current = updates.owned_release()
        assert current["catalog"] == {**EXISTING, NEW: PINS}
        assert current["version"] == NEW
        assert current["pause_auto"] is False
        row.catalog_sync["verified_catalog"] = {OLD: {"windows-amd64.exe": "c" * 64}}
        row.save(update_fields=["catalog_sync"])
        assert updates.owned_release() == {"pause_auto": True}
