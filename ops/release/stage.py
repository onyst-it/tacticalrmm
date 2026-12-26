"""Offline application release intake. Never trust filenames or run package hooks."""

import io
import json
import os
import re
import stat
import sys
import tempfile
import zipfile
from pathlib import Path
from time import time

import pull


def read(path, limit):
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as file:
        meta = os.fstat(file.fileno())
        pull.require(
            stat.S_ISREG(meta.st_mode) and meta.st_size <= limit, "invalid cached file"
        )
        data = file.read(limit + 1)
        pull.require(len(data) == meta.st_size, "file changed")
        return data


def inputs(cache, expected):
    receipt = json.loads(read(cache / "ready.json", 4096))
    pair = receipt["components"]
    pull.require(
        re.fullmatch("[0-9a-f]{64}", expected)
        and expected == receipt["fingerprint"] == pull.fingerprint(pair),
        "approval mismatch",
    )
    pull.require(0 <= time() - receipt["checked"] < 1800, "stale receipt")
    pull.require(set(pair) == set(pull.COMPONENTS), "incomplete release")
    packages = {}
    for kind, info in pair.items():
        pull.require(
            re.fullmatch("[a-f0-9]{40}", info["commit"]) and type(info["run"]) is int,
            "commit metadata",
        )
        data = read(cache / (kind + ".zip"), pull.MAX_BYTES)
        pull.require(pull.digest(data) == info["sha256"], "unexpected digest")
        pull.require(pull.validate(kind, data) == info["build"], "unexpected version")
        packages[kind] = data
    return pair, packages


def stage(cache, root, expected):
    os.umask(0o077)
    pair, packages = inputs(cache, expected)
    target = root / expected
    pull.require(not target.exists() and not target.is_symlink(), "already staged")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        base = Path(tmp) / "release"
        for kind, data in packages.items():
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for member in archive.infolist():
                    if member.is_dir() or "private" in member.filename.split("/"):
                        continue
                    dest = base / kind / member.filename
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with dest.open("xb") as out:
                        out.write(archive.read(member))
        pull.atomic(
            base / "components.json",
            json.dumps(pair, sort_keys=True, indent=2).encode(),
        )
        base.rename(target)
    print("Prepared isolated release", expected)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(
            "usage: stage.py CACHE EXISTING_PRIVATE_DESTINATION EXPECTED_PAIR_FINGERPRINT"
        )
    stage(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
