"""Validate this repository's ICM map offline. Requires Git and Python 3.10+."""

import argparse
from datetime import date
from pathlib import Path
import re
import subprocess
import sys

MAP = Path(__file__).resolve().parents[1]
ROOT = MAP.parent
CITATION = re.compile(r"\[([^\]\n]+):(\d+)\]\(([^)\n]+)#L(\d+)\)")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def run(*args):
    command = subprocess.run(
        args, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace"
    )
    if command.returncode:
        print(command.stdout, command.stderr, file=sys.stderr)
        raise ValueError("check failed: " + " ".join(str(a) for a in args[1:4]))
    return command.stdout.strip()


def git(*args):
    return run("git", "--no-optional-locks", "--no-lazy-fetch", *args)


def validate(reindex):
    groups = sorted(p for p in (MAP / "objects").iterdir() if p.is_dir())
    require(groups, "no object clusters")
    folders = groups + [MAP / "processes"]
    targets = [p.relative_to(MAP).as_posix() for p in folders]
    if reindex:
        run(sys.executable, "-IB", "map/_tools/index.py", *targets)
    run(sys.executable, "-IB", "map/_tools/index.py", "--check", *targets)
    print(run(sys.executable, "-IB", "map/_tools/links.py"))

    impact = MAP / "effects/CONTEXT.md"
    routes = impact.read_text(encoding="utf-8")
    for folder in [ROOT, MAP, MAP / "objects", impact.parent, *folders]:
        body = (folder / "CONTEXT.md").read_text(encoding="utf-8")
        for section in ("Inputs", "Process", "Outputs", "Check"):
            require(body.count("\n## " + section + "\n") == 1,
                    f"{folder.name} needs a {section} section")

    references = {}
    counts = {"object": 0, "process": 0}
    for folder in folders:
        kind = "process" if folder == MAP / "processes" else "object"
        cards = sorted(p for p in folder.glob("*.md")
                       if p.name not in {"CONTEXT.md", "_index.md"})
        require(cards, "empty shelf: " + folder.name)
        for card in cards:
            text = card.read_text(encoding="utf-8")
            rel = card.relative_to(MAP).as_posix()
            require(f"](../{rel})" in routes, f"{rel} missing from impact routes")
            require(text.startswith("---\n") and "\n---\n" in text[4:], f"{rel} header")
            header, body = text[4:].split("\n---\n", 1)
            meta = dict(line.split(": ", 1) for line in header.splitlines())
            require(meta.get("type") == kind, f"{rel} type")
            require(meta.get("status") == "verified", f"{rel} needs source review")
            require(meta.get("universe") in {"live", "leftover", "ghost"}, f"{rel} universe")
            date.fromisoformat(meta["verified_on"])
            rev = meta["revision"]
            require(re.fullmatch("[0-9a-f]{40}", rev), f"{rel} source revision")
            for marker in ("## Why this shape", "## If you change this", "**Hits**",
                           "**Does not hit**", "## Surfaces", "## See"):
                require(marker in body, f"{rel} missing {marker}")
            cited = set()
            for label, line, path, anchor in CITATION.findall(body):
                target = (card.parent / path).resolve()
                require(target.is_relative_to(ROOT) and target.is_file()
                        and target.relative_to(ROOT).as_posix() == label
                        and not target.is_relative_to(MAP), f"{rel} citation {label}")
                lines = target.read_text(encoding="utf-8-sig").splitlines()
                require(line == anchor and 0 < int(line) <= len(lines)
                        and lines[int(line) - 1].strip(), f"{rel} line {label}:{line}")
                cited.add(label)
            require(cited, f"{rel} missing source")
            if kind == "object":
                require(meta.get("cluster") == folder.name and meta.get("entity") in cited,
                        f"{rel} cluster or owner")
            else:
                for key in ("consumes", "produces"):
                    paths = meta[key].removeprefix("[").removesuffix("]").split(", ")
                    for path in paths:
                        obj = (card.parent / path).resolve()
                        require(obj.parent in groups and obj.is_file()
                                and f"]({path})" in body, f"{rel} {key} {path}")
                steps = re.findall(r"^\d+\. (.+)$", body, re.M)
                require(steps and all(CITATION.search(s) for s in steps), f"{rel} steps")
            counts[kind] += 1
            references.setdefault(rev, set()).update(cited)

    for rev, cited in references.items():
        tracked = set(git("ls-tree", "-r", "--name-only", rev).splitlines())
        require(cited <= tracked, f"source missing at {rev}: {sorted(cited - tracked)}")
        changed = git("diff", "--no-ext-diff", "--no-textconv", "--name-only",
                      "--no-renames", rev, "--", *sorted(cited))
        require(not changed, "review changed source: " + ", ".join(changed.splitlines()))
    summary = (f"{counts['object']} objects, {counts['process']} processes, "
               f"{len(set.union(*references.values()))} cited files")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reindex", action="store_true", help="refresh generated indexes first")
    args = parser.parse_args()
    (MAP / "check.md").write_text("fail: validation incomplete.\n", encoding="utf-8")
    try:
        report = "pass\n\n" + validate(args.reindex)
    except (KeyError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        report = "fail: map validation failed. Review the command output."
    (MAP / "check.md").write_text(
        report + "\n\nMap structure and source references only. Application tests, "
        "release approval and deployment are separate.\n", encoding="utf-8", newline="\n"
    )
    print(ROOT.name, report)
    return 0 if report.startswith("pass\n") else 1


if __name__ == "__main__":
    sys.exit(main())
