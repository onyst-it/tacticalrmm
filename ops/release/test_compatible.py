import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import compatible
from test_pull import archive

if sys.platform == "linux":
    import promote

FIELD = b"""from django.db import migrations, models
class Migration(migrations.Migration):
    dependencies = [("demo", "0001_initial")]
    operations = [migrations.AddField(
        model_name="thing", name="label", field=models.CharField(max_length=50, null=True)
    )]
"""
FILE = "demo/migrations/0002_label.py"


class Policy(unittest.TestCase):
    def test_expansion_chain(self):
        files = {FILE: FIELD}
        files["demo/migrations/0003_other.py"] = FIELD.replace(
            b'"label"', b'"other"'
        ).replace(b"0001_initial", b"0002_label")
        self.assertEqual(
            compatible.classify(files),
            ("demo", "0001_initial", [("thing", "label"), ("thing", "other")]),
        )

    def test_reject_unsafe_changes(self):
        for payload in (
            FIELD.replace(b"null=True", b"null=False"),
            FIELD.replace(b"null=True", b"null=True, unique=True"),
            FIELD.replace(b"null=True", b"null=True, default='x'"),
            FIELD.replace(b"AddField", b"RemoveField"),
            FIELD.replace(b"AddField", b"RunPython"),
            FIELD.replace(b"CharField", b"ForeignKey"),
            FIELD.replace(b"0001_initial", b"0000_initial"),
            FIELD.replace(b'"demo"', b'"other"'),
            FIELD.replace(b"class", b"@hook\nclass"),
            FIELD.replace(b"50", b"fn()"),
            FIELD + b"\nrun()\n",
            b"# coding: unicode_escape\n" + FIELD,
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                compatible.classify({FILE: payload})
        for files in (
            {"../" + FILE: FIELD},
            {next(iter(compatible.OVERVIEW)): FIELD},
            {key: FIELD for key in compatible.OVERVIEW},
        ):
            with self.assertRaises(ValueError):
                compatible.classify(files)


@unittest.skipUnless(sys.platform == "linux", "Linux host integration")
class Promotion(unittest.TestCase):
    def simulate(self, fault):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            api, web, evidence = root / "api", root / "web", root / "evidence"
            for path in (api / "tacticalrmm", (api / FILE).parent, web, evidence):
                path.mkdir(parents=True, mode=0o700)
            initial = {
                "demo/migrations/__init__.py": b"",
                "demo/migrations/0001_initial.py": b"# existing",
                "app.py": b"x=1",
            }
            for file, content in initial.items():
                (api / file).write_bytes(content)
            (api / "tacticalrmm/local_settings.py").write_bytes(b"SITE = 1")
            (api / "requirements.txt").write_bytes(b"")
            (web / "index.html").write_bytes(b"old")
            (web / "env-config.js").write_bytes(b"private")
            key = "a" * 64
            work = evidence / key
            baseline = promote.manifest(api, web)
            profile = dict(
                api=api,
                web=web,
                evidence=evidence,
                host=os.uname().nodename,
                vault="key",
            )
            pair = {
                k: dict(run=2, build="1.2.3.4", sha256=k)
                for k in ("backend", "dashboard")
            }
            packages = {
                "backend": archive({**initial, FILE: FIELD, "app.py": b"x=2"}),
                "dashboard": archive({"index.html": b"new"}),
            }
            (evidence / "live.json").write_text(
                json.dumps(dict(files=baseline, runs={k: 1 for k in pair}))
            )
            actions = []

            def hook(argv, **kwargs):
                if argv[0] in ("systemd-run", "systemctl"):
                    return
                action = argv[1]
                actions.append(action)
                if action in ("backup", "migrate"):
                    self.assertEqual((api / "app.py").read_bytes(), b"x=1")
                    self.assertFalse((api / FILE).exists())
                    data = (work / "expansion.json").read_bytes()
                    self.assertEqual(json.loads(data), {FILE: FIELD.decode()})
                    digest = promote.pull.digest(data)
                    if action == "backup":
                        (work / "restore.ok").touch()
                        (work / "schema-rehearsed").write_text(
                            "schema-ok rehearse "
                            + (digest if fault != action else "wrong")
                        )
                    else:
                        self.assertTrue((work / "armed").is_file())
                        (work / "schema-applied").write_text(
                            "schema-ok apply "
                            + (digest if fault != action else "wrong")
                        )
                if action == "verify":
                    self.assertEqual((api / FILE).read_bytes(), FIELD)
                    self.assertEqual((web / "index.html").read_bytes(), b"new")
                    if fault == action:
                        raise ValueError("health check failed")

            with (
                patch.object(promote.stage, "inputs", return_value=(pair, packages)),
                patch.object(promote, "trusted", side_effect=lambda p: p),
                patch.object(promote.subprocess, "run", side_effect=hook),
                patch.object(promote.os, "fchown"),
                patch.object(promote, "CHECK", side_effect=self.check),
            ):

                def apply():
                    promote.transition(profile, key, "apply", int(time.time()) + 900)

                if not fault:
                    apply()
                    self.assertTrue((work / "accepted").is_file())
                    self.assertEqual(
                        actions[-4:], ["pause", "migrate", "resume", "verify"]
                    )
                    self.assertEqual(
                        json.loads((evidence / "live.json").read_text())["files"],
                        promote.manifest(api, web),
                    )
                else:
                    with self.assertRaises(ValueError):
                        apply()
                    self.assertEqual(promote.manifest(api, web), baseline)
                    self.assertFalse((work / "accepted").exists())
                    if fault == "backup":
                        self.assertNotIn("pause", actions)
                    else:
                        self.assertTrue((work / "restored").is_file())
                        self.assertEqual(actions[-1], "recover")

    @staticmethod
    def check(ok, message):
        if message != "private directory required":
            promote.pull.require(ok, message)

    def test_receipts_and_recovery(self):
        for fault in ("backup", "migrate", "verify", None):
            with self.subTest(fault=fault):
                self.simulate(fault)
