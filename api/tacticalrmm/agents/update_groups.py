"""Stable group resolution shared by the dashboard, manual updates and Celery."""

import re
import time

from packaging.version import Version

from agents.owned_updates import (
    LOCAL_RELEASE_ROOT,
    RECOVERY_MIN_VERSION,
    RELEASE_ROOT,
    RELEASE_VERSION,
    SUPPORTED,
)

GITHUB = "https://github.com/onyst-it/rmmagent/releases"
GITHUB_MIN = Version("2.12.0.13")
BRIDGE = "2.12.0.12"
DEFAULT = dict(
    id="all",
    name="All endpoints",
    priority=3,
    scope="all",
    members=[],
    target="latest",
    rollback=False,
)
SCOPE = {"endpoints": 0, "clients": 1, "all": 2}


def priority(group):
    return group["priority"], SCOPE[group["scope"]], group["id"]


def validate_groups(groups, clients, endpoints, catalog):
    if not isinstance(groups, list) or not 1 <= len(groups) <= 250:
        raise ValueError("Keep the All endpoints group and up to 249 custom groups.")
    used, names, ids = set(), set(), set()
    for g in groups:
        if not isinstance(g, dict) or set(g) != set(DEFAULT):
            raise ValueError("Invalid group fields.")
        key, name, level, scope, members, target, rollback = (g[k] for k in DEFAULT)
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"all|[0-9a-f]{32}", key)
            or key in ids
        ):
            raise ValueError("Invalid group ID.")
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 72
            or name.strip().casefold() in names
        ):
            raise ValueError("Enter a unique group name up to 72 characters.")
        if (
            type(level) is not int
            or level not in (1, 2, 3)
            or scope not in ("clients", "endpoints", "all")
        ):
            raise ValueError("Choose priority 1, 2 or 3 and a valid scope.")
        if (
            type(rollback) is not bool
            or not isinstance(target, str)
            or (target != "latest" and target not in catalog)
        ):
            raise ValueError("Choose an available GitHub release.")
        if rollback and target == "latest":
            raise ValueError("Automatic tracking cannot authorize a rollback.")
        if not isinstance(members, list) or len(members) > 20000:
            raise ValueError("Invalid group membership.")
        if key == "all" and (scope != "all" or level != 3 or name != DEFAULT["name"]):
            raise ValueError("The default group must cover every endpoint at P3.")
        if scope == "all":
            if members or (level, scope) in used:
                raise ValueError("Only one fleet group is allowed at each priority.")
            used.add((level, scope))
        else:
            if not members:
                raise ValueError("Select one or more members.")
            for pk in members:
                if type(pk) is not int or pk not in (
                    endpoints if scope == "endpoints" else clients
                ):
                    raise ValueError(
                        "A selected member no longer exists. Refresh the list."
                    )
                marker = level, scope, pk
                if marker in used:
                    raise ValueError(
                        "This member already has a group at the same priority. Edit that group or use another priority."
                    )
                used.add(marker)
        ids.add(key)
        names.add(name.strip().casefold())
    if "all" not in ids:
        raise ValueError("All endpoints is required.")
    return sorted(groups, key=priority)


def winner(agent, groups):
    return min(
        (
            g
            for g in groups
            if g["scope"] == "all"
            or (agent.pk if g["scope"] == "endpoints" else agent.site.client_id)
            in g["members"]
        ),
        key=priority,
    )


def releases(policy):
    return sorted(
        (v for v in policy["catalog"] if RELEASE_VERSION.fullmatch(v)),
        key=Version,
        reverse=True,
    )


def resolve(agent, policy):
    """Return the winning rule, desired version, explanation and next signed payload."""
    group = winner(agent, policy["groups"])
    target = group["target"]
    catalog = policy["catalog"]
    plat, arch, current = agent.plat, agent.goarch, agent.version
    suffix = f"{plat}-{arch}" + (".exe" if plat == "windows" else "")
    if target == "latest":
        target = next((v for v in releases(policy) if suffix in catalog[v]), None)

    def result(status, payload=None):
        return dict(group=group["id"], target=target, status=status, payload=payload)

    if (
        not target
        or target not in catalog
        or suffix not in catalog[target]
        or arch not in SUPPORTED.get(plat, ())
    ):
        return result("No compatible release")
    if not isinstance(current, str) or not RELEASE_VERSION.fullmatch(current):
        return result("Unknown version")
    installed, desired = Version(current), Version(target)
    if installed == desired:
        return result("Current")
    down = installed > desired
    if down and not group["rollback"]:
        return result("Held above pin")
    if down and (installed < GITHUB_MIN or desired < Version(BRIDGE)):
        return result("Rollback unsupported")
    bridge = installed < RECOVERY_MIN_VERSION
    version = BRIDGE if bridge else target
    if bridge and (
        plat != "windows"
        or current not in policy.get("legacy_windows_versions", [])
        or desired < Version(BRIDGE)
    ):
        return result("Manual upgrade required")
    name = f"tacticalagent-v{version}-{suffix}"
    digest = catalog.get(version, {}).get(suffix)
    if bridge:
        name = name.replace(".exe", "-ota.exe")
        digest = policy.get("sha256", {}).get(name)
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        return result("Missing release pin")
    if installed >= GITHUB_MIN:
        url = f"{GITHUB}/download/v{version}/{name}"
    else:
        root = (
            LOCAL_RELEASE_ROOT
            if agent.agent_id in policy.get("local_agent_ids", [])
            else RELEASE_ROOT
        )
        url = f"{root}/{version}/{name}"
    payload = dict(url=url, version=version, inno=name, sha256=digest)
    if down:
        payload.update(
            {
                "rollback": "approved",
                "from": current,
                "expires": str(int(time.time()) + 300),
                "device": agent.agent_id,
            }
        )
    return result(
        (
            "Rollback"
            if down
            else "Bridge first" if bridge and target != version else "Upgrade"
        ),
        payload,
    )
