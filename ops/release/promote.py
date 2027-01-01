"""Promote a verified application pair with site-owned hooks and bounded rollback."""

import argparse
import ast
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import compatible
import pull
import stage

CACHE = Path("/var/lib/onyst-trmm-pull")
PROFILE = Path("/etc/onyst/trmm-release.json")
LIB = Path(__file__).resolve().parent
CHECK = pull.require


def trusted(path):
    s = path.lstat()
    CHECK(
        s.st_uid == 0 and not s.st_mode & 0o022 and stat.S_ISREG(s.st_mode),
        "untrusted profile",
    )
    return path


def swap(dest, data, ownership=None, *, create=False):
    CHECK(
        dest.parent.resolve() == dest.parent and not dest.is_symlink(),
        "unsafe destination",
    )
    if ownership is None:
        old = dest.stat()
        ownership = old.st_uid, old.st_gid, stat.S_IMODE(old.st_mode)
    fd, name = tempfile.mkstemp(dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fchown(fd, *ownership[:2])
            os.fchmod(fd, ownership[2])
            os.fsync(fd)
        if create:
            os.link(name, dest)
        else:
            os.replace(name, dest)
    finally:
        Path(name).unlink(missing_ok=True)


def files(archive):
    return {
        entry.filename: archive.read(entry)
        for entry in archive.infolist()
        if not entry.is_dir() and "private" not in entry.filename.split("/")
    }


def runtime(name):
    parts = name.split("/")
    return not (
        set(parts) & {"test_data", "tests", "static", "private"}
        or parts[-1].startswith(("test_", "."))
        or parts[-1]
        in ("tests.py", "pytest.ini", "requirements-dev.txt", "requirements-test.txt")
    )


def plan(api, web, packages, key):
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(packages["backend"])) as z:
        backend = files(z)
    with zipfile.ZipFile(io.BytesIO(packages["dashboard"])) as z:
        dashboard = files(z)
    CHECK(
        not (set(dashboard) & {"env-config.js", "config.js"}),
        "runtime config collision",
    )
    CHECK((web / "env-config.js").is_file(), "missing runtime configuration")
    changes = {}
    expansions = {}
    for rel, data in backend.items():
        if not runtime(rel):
            continue
        path = api / rel
        if compatible.PATH.fullmatch(rel) and not path.exists():
            CHECK(
                not path.is_symlink()
                and path.resolve() == path
                and (path.parent / "__init__.py").is_file(),
                "unsafe migration path",
            )
            expansions[rel] = changes[path] = data
            continue
        CHECK(
            path.is_file() and path.resolve() == path,
            "new or linked API path requires review",
        )
        old = path.read_bytes()
        if old == data:
            continue
        CHECK(
            rel.endswith(".py") and "migrations" not in path.parts,
            "dependency or schema change",
        )
        compile(data, rel, "exec")
        changes[path] = data
    if expansions:
        compatible.classify(expansions)
    for path in api.rglob("*.py"):
        rel = str(path.relative_to(api))
        CHECK(
            not runtime(rel)
            or rel in backend
            or rel == "tacticalrmm/local_settings.py",
            "unmanaged API code",
        )
    local = api / "tacticalrmm/local_settings.py"
    CHECK(local.resolve() == local and local.is_file(), "missing private settings")
    source = local.read_bytes()
    name = "ONYST_OVERVIEW_KEY_FILE"
    values = [
        n.value
        for n in ast.parse(source).body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)
    ]
    if values:
        CHECK(
            len(values) == 1 and ast.literal_eval(values[0]) == key,
            "check vault configuration",
        )
    else:
        changes[local] = source + ("\n" + name + " = " + repr(key) + "\n").encode()
    static = {}
    for rel, data in dashboard.items():
        path = web / rel
        CHECK(
            path.resolve() == path and not path.is_symlink(), "linked web destination"
        )
        if rel == "index.html":
            if path.read_bytes() != data:
                changes[path] = data
        elif path.exists():
            CHECK(
                path.is_file() and path.read_bytes() == data,
                "static asset would overwrite an existing file",
            )
        else:
            static[path] = data
    return changes, static


def manifest(api, web):
    paths = [p for p in api.rglob("*.py") if runtime(str(p.relative_to(api)))]
    paths += [api / "requirements.txt", web / "index.html", web / "env-config.js"]
    return {str(path): pull.digest(path.read_bytes()) for path in paths}


def transition(profile, expected, mode, deadline):
    api, web, root = [
        Path(profile[k]).resolve(strict=True) for k in ("api", "web", "evidence")
    ]
    CHECK(os.uname().nodename == profile["host"], "host mismatch")
    CHECK(
        root.stat().st_uid == 0 and not root.stat().st_mode & 0o077,
        "private directory required",
    )
    base = root / "live.json"
    hook = trusted(LIB / "site")
    work = root / expected
    baseline = json.loads(trusted(base).read_text())

    def run(action, timeout=180):
        subprocess.run(
            [str(hook), action, str(work)],
            check=True,
            timeout=timeout,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
        )

    def recover():
        CHECK(
            (work / "armed").is_file() and not (work / "accepted").exists(), "not armed"
        )
        original = json.loads((work / "before.json").read_text())
        for item in original:
            dest = Path(item["path"])
            if item["slot"] is None:
                CHECK(
                    dest.resolve() == dest
                    and not dest.is_symlink()
                    and compatible.PATH.fullmatch(str(dest.relative_to(api)))
                    and (
                        not dest.exists()
                        or pull.digest(dest.read_bytes()) == item["after"]
                    ),
                    "migration drift",
                )
                continue
            saved = (work / item["slot"]).read_bytes()
            CHECK(
                pull.digest(dest.read_bytes()) in (item["after"], pull.digest(saved)),
                "external change",
            )
        for item in original:
            if item["slot"] is None:
                # Never contract the database or overwrite post-release writes.
                Path(item["path"]).unlink(missing_ok=True)
            else:
                swap(Path(item["path"]), (work / item["slot"]).read_bytes())
        run("recover")
        pull.atomic(base, (work / "baseline.json").read_bytes())
        (work / "armed").rename(work / "restored")

    if mode == "rollback":
        if (work / "armed").is_file() and not (work / "accepted").exists():
            recover()
        return
    pair, packages = stage.inputs(CACHE, expected)
    CHECK(manifest(api, web) == baseline["files"], "unreviewed live changes")
    for part, info in pair.items():
        CHECK(info["run"] >= baseline["runs"][part], "superseded build")
    CHECK(pair["backend"]["build"].count(".") == 3, "version")
    for name in pair:
        if pair[name]["run"] == baseline["runs"][name]:
            CHECK(
                pair[name]["sha256"] == baseline.get("digests", {}).get(name),
                "replaced release",
            )
    changes, static = plan(api, web, packages, profile["vault"])
    additions = {
        dest: data
        for dest, data in changes.items()
        if dest.is_relative_to(api)
        and compatible.PATH.fullmatch(str(dest.relative_to(api)))
    }
    if additions:
        trusted(LIB / "compatible.py")
        schema = json.dumps(
            {
                str(dest.relative_to(api)): data.decode("utf8")
                for dest, data in additions.items()
            },
            sort_keys=True,
        ).encode()
        digest = pull.digest(schema)
        CHECK(all(not dest.exists() for dest in additions), "migration collision")
    print("Runtime replacements", len(changes), "new static files", len(static))
    for path in changes:
        print(
            str(path.relative_to(api))
            if path.is_relative_to(api)
            else "dashboard index"
        )
    run("check")
    if mode == "review":
        return
    CHECK(time.time() + 420 <= deadline <= time.time() + 1800, "invalid window")
    CHECK(not work.exists() and bool(changes), "duplicate or unchanged release")
    work.mkdir(mode=0o700)
    pull.atomic(work / "components.json", json.dumps(pair).encode())
    pull.atomic(work / "baseline.json", base.read_bytes())
    originals = []
    for dest, data in changes.items():
        slot = None
        if dest not in additions:
            slot = "old-" + str(len(originals))
            pull.atomic(work / slot, dest.read_bytes())
        originals.append(dict(path=str(dest), slot=slot, after=pull.digest(data)))
    pull.atomic(work / "before.json", json.dumps(originals).encode())
    if additions:
        pull.atomic(work / "expansion.json", schema)
    run("backup")
    if additions:
        CHECK(
            (work / "restore.ok").is_file()
            and (work / "schema-rehearsed").read_text().strip()
            == "schema-ok rehearse " + digest
            and (work / "expansion.json").read_bytes() == schema,
            "schema rehearsal missing",
        )
    CHECK(
        time.time() + 300 <= deadline and manifest(api, web) == baseline["files"],
        "state changed",
    )
    run("check")
    unit = "onyst-trmm-rollback-" + expected[:16]
    subprocess.run(
        [
            "systemd-run",
            "--quiet",
            "--unit=" + unit,
            "--on-active=4min",
            "--timer-property=AccuracySec=1s",
            "/usr/bin/python3",
            "-E",
            "-s",
            "-B",
            str(LIB / "promote.py"),
            "rollback",
            expected,
        ],
        check=True,
    )
    pull.atomic(work / "armed", b"pending")
    try:
        for path, data in static.items():
            if not path.parent.exists():
                CHECK(path.parent.parent == web, "unexpected nested web directory")
                path.parent.mkdir()
                path.parent.chmod(0o755)
            CHECK(not path.exists(), "static collision")
            swap(path, data, (0, 0, 0o644))
        index = web / "index.html"
        if any(path != index for path in changes):
            run("pause", 100)
            if additions:
                CHECK(time.time() + 210 <= deadline, "insufficient activation time")
                run("migrate", 45)
                CHECK(
                    (work / "schema-applied").read_text().strip()
                    == "schema-ok apply " + digest,
                    "schema receipt mismatch",
                )
                for path, data in additions.items():
                    parent = path.parent.stat()
                    swap(path, data, (parent.st_uid, parent.st_gid, 0o644), create=True)
            for path, data in changes.items():
                if path != index and path not in additions:
                    swap(path, data)
            run("resume", 70)
        if index in changes:
            swap(index, changes[index])
        run("verify", 80)
        CHECK(
            time.time() < deadline
            and all(p.read_bytes() == data for p, data in changes.items()),
            "unverified activation",
        )
        current = dict(
            files=manifest(api, web),
            digests={k: v["sha256"] for k, v in pair.items()},
            runs={k: v["run"] for k, v in pair.items()},
        )
        pull.atomic(base, json.dumps(current, sort_keys=True).encode())
        (work / "armed").rename(work / "accepted")
    except BaseException:
        recover()
        raise
    subprocess.run(["systemctl", "stop", unit + ".timer"], check=False)
    print("Activated", expected)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["review", "apply", "rollback"])
    parser.add_argument("fingerprint")
    parser.add_argument("--until", type=int, default=0)
    args = parser.parse_args()
    CHECK(
        os.getuid() == 0 and re.fullmatch("[a-f0-9]{64}", args.fingerprint),
        "root and exact fingerprint required",
    )
    os.umask(0o077)
    with open("/run/onyst-trmm-release.lock", "a") as lock:
        fcntl.flock(
            lock, fcntl.LOCK_EX | (0 if args.action == "rollback" else fcntl.LOCK_NB)
        )
        transition(
            json.loads(trusted(PROFILE).read_text()),
            args.fingerprint,
            args.action,
            args.until,
        )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("Activation stopped", type(exc).__name__, file=sys.stderr)
        raise SystemExit(1) from None
