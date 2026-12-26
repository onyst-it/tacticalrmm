import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import pull


def archive(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


class Releases(unittest.TestCase):
    def test_untrusted_sources(self):
        for url in (
            "http://api.github.com/a",
            "https://github.com.invalid/",
            "https://github.com@127.0.0.1/path",
        ):
            with self.assertRaises(ValueError):
                pull.trusted(url)

    def test_reject_unsafe_archive(self):
        for entry in [
            "../outside",
            "/tmp",
            r"foo\..\bar",
            "dev/local_settings.py",
            "private/secret",
            "env-config.js",
        ]:
            with self.assertRaisesRegex(ValueError, "path|private"):
                pull.validate("backend", archive({entry: b"a"}))

    def test_no_stale_receipt_on_partial_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            pull, "candidate", return_value=None
        ):
            path = Path(tmp) / "ready.json"
            path.write_bytes(b"stale")
            pull.pull(tmp)
            self.assertFalse(path.exists())

    def test_workflow_binding(self):
        sha = "f" * 40
        body = archive(
            {
                "manage.py": "",
                "agents/overview_vault.py": "",
                "agents/rotation.py": "",
                "accounts/views.py": "",
                "apiv3/asset_fields.py": "",
                "tacticalrmm/settings.py": 'TRMM_VERSION = "1.2.3"\nONYST_TRMM_REVISION = 4\n',
            }
        )
        run = dict(
            id=1,
            path=".github/workflows/ci-tests.yml",
            event="push",
            head_branch="master",
            head_sha=sha,
            repository={"full_name": "onyst-it/tacticalrmm"},
            status="completed",
            conclusion="success",
        )
        tag = "onyst-candidate-" + sha
        asset = dict(
            name="backend.zip",
            size=len(body),
            state="uploaded",
            digest="sha256:" + pull.digest(body),
            browser_download_url="https://github.com/onyst-it/tacticalrmm/releases/download/"
            + tag
            + "/backend.zip",
        )
        release = dict(
            tag_name=tag,
            target_commitish=sha,
            prerelease=True,
            draft=False,
            assets=[asset],
        )

        def call():
            return [
                json.dumps(v).encode()
                for v in ({"sha": sha}, {"workflow_runs": [run]}, release)
            ] + [body]

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(pull, "fetch", side_effect=call()):
                info, _ = pull.candidate("backend", Path(tmp))
                self.assertEqual(info["build"], "1.2.3.4")
            for obj, field, value in [
                (run, "head_sha", "1" * 40),
                (run, "conclusion", "failure"),
                (run, "event", "pull_request"),
                (release, "target_commitish", "master"),
                (asset, "digest", "sha256:" + "0" * 64),
            ]:
                with patch.dict(obj, {field: value}), patch.object(
                    pull, "fetch", side_effect=call()
                ), self.assertRaises(ValueError):
                    pull.candidate("backend", Path(tmp))


if __name__ == "__main__":
    unittest.main()
