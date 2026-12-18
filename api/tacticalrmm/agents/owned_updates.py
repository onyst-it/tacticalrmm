"""Select a digest-pinned ONYST agent update from the configured policy."""

import json
import re
from contextlib import suppress
from pathlib import Path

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
