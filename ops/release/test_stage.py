import json
import tempfile
import unittest
from pathlib import Path
from time import time
from unittest.mock import patch

import pull
import stage
from test_pull import archive


class Offline(unittest.TestCase):
    @unittest.skipUnless(hasattr(stage.os, "O_NOFOLLOW"), "requires Linux file flags")
    def test_replay_and_substitution(self):
        with tempfile.TemporaryDirectory() as path, patch.object(
            pull, "validate", return_value="test"
        ):
            root = Path(path)
            data = archive({"file": b"example", "private/.gitkeep": b""})
            pair = {
                name: dict(
                    commit="a" * 40, run=7, sha256=pull.digest(data), build="test"
                )
                for name in pull.COMPONENTS
            }
            for kind in pull.COMPONENTS:
                (root / (kind + ".zip")).write_bytes(data)
            token = pull.fingerprint(pair)

            def receipt(age):
                (root / "ready.json").write_text(
                    json.dumps(
                        dict(
                            components=pair,
                            checked=int(time()) - age,
                            fingerprint=token,
                        )
                    )
                )

            receipt(1801)
            with self.assertRaisesRegex(ValueError, "stale"):
                stage.stage(root, root, token)
            receipt(1)
            with self.assertRaisesRegex(ValueError, "approval"):
                stage.stage(root, root, "0" * 64)
            stage.stage(root, root, token)
            self.assertFalse((root / token / "backend/private").exists())
            self.assertEqual((root / token / "dashboard/file").read_bytes(), b"example")
            with self.assertRaisesRegex(ValueError, "already staged"):
                stage.stage(root, root, token)
            (root / "dashboard.zip").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "unexpected digest"):
                stage.stage(root, root, token)
