"""Site-installed activator. A successful master push grants application approval."""

import fcntl
import json
import os
import sys
import time
from pathlib import Path

import promote
import pull
import stage

CONTROLLER = Path("/run/onyst-workloads/controller.lock")
PAUSE = Path("/etc/onyst/hold-trmm-apps")


def confirm(pair, cache):
    # The DynamicUser receipt alone cannot authorize a privileged deployment.
    # Re-resolve GitHub's exact heads, push workflows, release URLs and digests.
    for kind, record in pair.items():
        candidate = pull.candidate(kind, cache)
        pull.require(
            candidate and candidate[0] == record, "master changed or CI pending"
        )


def decide(profile, cache, fingerprint):
    pair, packages = stage.inputs(cache, fingerprint)
    api, web, root = [
        Path(profile[k]).resolve(strict=True) for k in ("api", "web", "evidence")
    ]
    pull.require(os.uname().nodename == profile["host"], "host mismatch")
    baseline = json.loads(promote.trusted(root / "live.json").read_text())
    pull.require(promote.manifest(api, web) == baseline["files"], "production drift")
    changes, static = promote.plan(api, web, packages, profile["vault"])
    if not changes and not static:
        return "unchanged"
    pull.require(bool(changes), "orphaned static files")
    pull.require(
        not (root / fingerprint).exists(),
        "already attempted, inspect recovery evidence",
    )
    confirm(pair, cache)
    return "apply"


def main():
    os.umask(0o077)
    pull.require(os.getuid() == 0, "root required")
    if PAUSE.exists():
        print("Automatic application activation paused by site")
        return
    cache = promote.CACHE
    if not (cache / "ready.json").exists():
        print("Waiting for a complete master pair")
        return
    fingerprint = json.loads(stage.read(cache / "ready.json", 4096))["fingerprint"]
    profile = json.loads(promote.trusted(promote.PROFILE).read_text())
    with CONTROLLER.open("a") as controller, open(
        "/run/onyst-trmm-release.lock", "a"
    ) as lock:
        for fd in (controller, lock):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Controller busy, retry on next pull")
                return
        result = decide(profile, cache, fingerprint)
        print(result, fingerprint, flush=True)
        if result == "apply" and not PAUSE.exists():
            promote.transition(profile, fingerprint, "apply", int(time.time()) + 900)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        reason = str(exc) if type(exc) is ValueError and len(str(exc)) <= 90 else ""
        print("Master activation stopped", type(exc).__name__, reason, file=sys.stderr)
        raise SystemExit(1) from None
