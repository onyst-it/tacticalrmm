"""Pinned host helper for a recoverable warm Celery container pause."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
IDENTITY = re.compile(r"[a-f0-9]{64}")
NODE = re.compile(r"[A-Za-z0-9_.@-]{1,255}")
STATE = "drain-state.json"
FORMAT = (
    "{{ $unsafe := false }}{{ range .Config.Env }}"
    '{{ if eq . "REMAP_SIGTERM=SIGQUIT" }}{{ $unsafe = true }}{{ end }}{{ end }}'
    '{"id":{{json .Id}},"running":{{json .State.Running}},'
    '"status":{{json .State.Status}},"paused":{{json .State.Paused}},'
    '"signal":{{json (index .Config "StopSignal")}},"hostname":{{json .Config.Hostname}},'
    '"unsafe_remap":{{$unsafe}}}'
)


class DrainError(ValueError):
    pass


class Pending(DrainError):
    pass


def require(ok, message):
    if not ok:
        raise DrainError(message)


def protected_work(value):
    path = Path(value)
    require(
        path.is_absolute() and path.resolve(strict=True) == path, "Unsafe work path"
    )
    info = path.lstat()
    require(
        stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o077,
        "Private root-owned work directory required",
    )
    return path


def read_state(work):
    path = work / STATE
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == 0
            and info.st_nlink == 1
            and not info.st_mode & 0o077
            and 0 < info.st_size <= 16384,
            "Unsafe drain state",
        )
        try:
            return json.loads(stream.read(16385))
        except (UnicodeError, ValueError) as exc:
            raise DrainError("Invalid drain state") from exc


def save_state(work, state):
    fd, name = tempfile.mkstemp(prefix=".drain-", dir=work)
    try:
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(state, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, work / STATE)
        directory = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def command(args, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Pending("Pause or resume remains pending; no worker was force-stopped")
    try:
        result = subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=remaining
        )
    except subprocess.TimeoutExpired as exc:
        # This ends only the Docker CLI. The daemon keeps the requested warm
        # stop in progress; --time=-1 never escalates to killing the container.
        raise Pending(
            "Warm stop or restart remains pending; saved state retained"
        ) from exc
    require(result.returncode == 0, "Container command failed; saved state retained")
    require(len(result.stdout) <= 65536, "Container response exceeds limit")
    return result.stdout


def inspect(name, deadline):
    try:
        value = json.loads(command(["inspect", "--format", FORMAT, name], deadline))
    except ValueError as exc:
        if isinstance(exc, DrainError):
            raise
        raise DrainError("Invalid container metadata") from exc
    require(
        isinstance(value, dict)
        and isinstance(value.get("id"), str)
        and IDENTITY.fullmatch(value["id"])
        and type(value.get("running")) is bool
        and value.get("status") in ("running", "exited", "created")
        and value.get("paused") is False
        and value.get("signal") in ("", "SIGTERM", "TERM", "15", None)
        and value.get("unsafe_remap") is False,
        "Container must support an ordinary TERM warm stop",
    )
    return value


def validate_state(state, beat, worker):
    require(
        isinstance(state, dict)
        and state.get("version") == 1
        and state.get("phase")
        in ("prepared", "stopping", "paused", "resuming", "resumed")
        and isinstance(state.get("worker_node"), str)
        and NODE.fullmatch(state["worker_node"])
        and isinstance(state.get("containers"), dict)
        and set(state["containers"]) == {"beat", "worker"},
        "Invalid drain state",
    )
    for role, name in (("beat", beat), ("worker", worker)):
        item = state["containers"].get(role)
        require(
            isinstance(item, dict)
            and item.get("name") == name
            and isinstance(item.get("id"), str)
            and IDENTITY.fullmatch(item["id"])
            and all(
                type(item.get(key)) is bool
                for key in ("was_running", "stop_requested", "restart_requested")
            ),
            "Drain identity does not match the requested containers",
        )


def same_container(item, deadline):
    current = inspect(item["name"], deadline)
    require(current["id"] == item["id"], "Container was replaced during the pause")
    return current


def pause(work, beat, worker, timeout=80, worker_node=None):
    deadline = time.monotonic() + timeout
    work = protected_work(work)
    require(read_state(work) is None, "A drain state already exists; resume it first")
    found = {
        role: inspect(name, deadline)
        for role, name in (("beat", beat), ("worker", worker))
    }
    node = worker_node or "celery@" + str(found["worker"].get("hostname", ""))
    require(NODE.fullmatch(node), "Invalid worker identity")
    state = dict(
        version=1,
        phase="prepared",
        worker_node=node,
        containers={
            role: dict(
                name=name,
                id=found[role]["id"],
                was_running=found[role]["running"],
                stop_requested=False,
                restart_requested=False,
            )
            for role, name in (("beat", beat), ("worker", worker))
        },
    )
    save_state(work, state)
    for role in ("beat", "worker"):
        item = state["containers"][role]
        if item["was_running"]:
            state["phase"] = "stopping"
            item["stop_requested"] = True
            save_state(work, state)
            command(["stop", "--time=-1", item["id"]], deadline)
            require(
                not same_container(item, deadline)["running"], "Warm stop is incomplete"
            )
    for item in state["containers"].values():
        require(
            not same_container(item, deadline)["running"],
            "Container state changed before pause completed",
        )
    state["phase"] = "paused"
    save_state(work, state)
    return state


def wait_stopped(item, deadline):
    while same_container(item, deadline)["running"]:
        if time.monotonic() + 1 >= deadline:
            raise Pending("Warm stop is still pending; container was not force-stopped")
        time.sleep(1)


def worker_ready(item, node, deadline):
    while True:
        require(same_container(item, deadline)["running"], "Worker is not running")
        try:
            value = json.loads(
                command(
                    [
                        "exec",
                        item["id"],
                        "celery",
                        "-A",
                        "tacticalrmm",
                        "inspect",
                        "active_queues",
                        "--destination",
                        node,
                        "--timeout=2",
                        "--json",
                    ],
                    deadline,
                )
            )
            queues = value.get(node) if isinstance(value, dict) else None
            if (
                isinstance(queues, list)
                and queues
                and all(
                    isinstance(q, dict) and isinstance(q.get("name"), str) and q["name"]
                    for q in queues
                )
            ):
                return
        except (DrainError, ValueError):
            pass
        if time.monotonic() + 1 >= deadline:
            raise Pending("Worker readiness is pending; saved state retained")
        time.sleep(1)


def resume(work, beat, worker, timeout=80, worker_node=None, *, _deadline=None):
    deadline = _deadline if _deadline is not None else time.monotonic() + timeout
    work = protected_work(work)
    state = read_state(work)
    if state is None:
        return None  # No state means pause made no container changes.
    validate_state(state, beat, worker)
    if worker_node is not None:
        require(worker_node == state["worker_node"], "Worker identity changed")
    for item in state["containers"].values():
        same_container(item, deadline)
    for role in ("worker", "beat"):
        item = state["containers"][role]
        if not item["was_running"]:
            continue
        if item["stop_requested"] and not item["restart_requested"]:
            # The saved flag records intent. A prior client may have died
            # before the daemon received it, so safely repeat the warm stop.
            if same_container(item, deadline)["running"]:
                command(["stop", "--time=-1", item["id"]], deadline)
            wait_stopped(item, deadline)
            item["restart_requested"] = True
            state["phase"] = "resuming"
            save_state(work, state)
        if not same_container(item, deadline)["running"]:
            command(["start", item["id"]], deadline)
        if role == "worker":
            worker_ready(item, state["worker_node"], deadline)
        require(same_container(item, deadline)["running"], "Container did not resume")
    for item in state["containers"].values():
        require(
            same_container(item, deadline)["running"] == item["was_running"],
            "Container state changed before resume completed",
        )
    state["phase"] = "resumed"
    save_state(work, state)
    return state


def recover(work, beat, worker, timeout=150, worker_node=None):
    """Reload restored source even when normal activation already resumed jobs."""
    deadline = time.monotonic() + timeout
    work = protected_work(work)
    state = read_state(work)
    if state is None:
        return None  # A failed pause made no container changes.
    validate_state(state, beat, worker)
    if worker_node is not None:
        require(worker_node == state["worker_node"], "Worker identity changed")
    recovery = state.get("recovery")
    if recovery is None:
        recovery = {"phase": "stopping", "before": deepcopy(state)}
        state["recovery"] = recovery
        state["phase"] = "stopping"
        for item in state["containers"].values():
            item["stop_requested"] = item["was_running"]
            item["restart_requested"] = False
        # Preserve the previous attempt and every new stop intent before effects.
        save_state(work, state)
    require(
        isinstance(recovery, dict)
        and recovery.get("phase") in ("stopping", "resuming", "complete")
        and isinstance(recovery.get("before"), dict)
        and "recovery" not in recovery["before"],
        "Invalid recovery state",
    )
    before = recovery["before"]
    validate_state(before, beat, worker)
    require(before["worker_node"] == state["worker_node"], "Recovery worker changed")
    require(
        (recovery["phase"] == "stopping" and state["phase"] == "stopping")
        or (
            recovery["phase"] == "resuming"
            and state["phase"] in ("paused", "resuming", "resumed")
        )
        or (recovery["phase"] == "complete" and state["phase"] == "resumed"),
        "Invalid recovery phase",
    )
    for role in ("beat", "worker"):
        item = state["containers"][role]
        require(
            all(
                item[key] == before["containers"][role][key]
                for key in ("name", "id", "was_running")
            ),
            "Recovery container identity changed",
        )
        require(
            item["stop_requested"] == item["was_running"]
            and (item["was_running"] or not item["restart_requested"])
            and (
                recovery["phase"] != "complete"
                or item["restart_requested"] == item["was_running"]
            ),
            "Invalid recovery restart intent",
        )
        current = same_container(item, deadline)
        require(
            item["was_running"] or not current["running"],
            "Originally stopped container changed state",
        )
    if recovery["phase"] == "complete":
        for item in state["containers"].values():
            require(
                same_container(item, deadline)["running"] == item["was_running"],
                "Completed recovery running state changed",
            )
        item = state["containers"]["worker"]
        if item["was_running"]:
            worker_ready(item, state["worker_node"], deadline)
        return state
    if recovery["phase"] == "stopping":
        for role in ("beat", "worker"):
            item = state["containers"][role]
            if item["was_running"]:
                require(
                    item["stop_requested"] and not item["restart_requested"],
                    "Invalid recovery stop intent",
                )
                if same_container(item, deadline)["running"]:
                    command(["stop", "--time=-1", item["id"]], deadline)
                wait_stopped(item, deadline)
        state["phase"] = "paused"
        recovery["phase"] = "resuming"
        save_state(work, state)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Pending("Recovery remains pending; no worker was force-stopped")
    # Use resume's fresh persisted state. It may already contain successful
    # restart intents from an interrupted recovery, which must not be discarded.
    state = resume(work, beat, worker, remaining, worker_node, _deadline=deadline)
    state["recovery"]["phase"] = "complete"
    save_state(work, state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pause", "resume", "recover"))
    parser.add_argument("work")
    parser.add_argument("beat")
    parser.add_argument("worker")
    parser.add_argument("--timeout", type=int)
    parser.add_argument("--worker-node")
    args = parser.parse_args()
    timeout = (
        args.timeout
        if args.timeout is not None
        else (150 if args.action == "recover" else 80)
    )
    require(os.getuid() == 0, "Root required")
    require(
        NAME.fullmatch(args.beat)
        and NAME.fullmatch(args.worker)
        and args.beat != args.worker,
        "Expected two distinct container names",
    )
    require(1 <= timeout <= (90 if args.action == "pause" else 170), "Invalid timeout")
    action = {"pause": pause, "resume": resume, "recover": recover}[args.action]
    action(args.work, args.beat, args.worker, timeout, args.worker_node)
    print("Celery containers", "paused" if args.action == "pause" else "resumed")


if __name__ == "__main__":
    try:
        main()
    except Pending as exc:
        print(str(exc))
        raise SystemExit(75) from None
    except (DrainError, OSError, ValueError):
        print("Celery drain stopped; inspect the retained phase before retrying")
        raise SystemExit(1) from None
