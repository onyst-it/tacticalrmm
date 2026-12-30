import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform == "linux":
    import activate


@unittest.skipUnless(sys.platform == "linux", "Linux site")
class Automatic(unittest.TestCase):
    def test_confirm_rejects_stale_or_incomplete(self):
        pair = {"backend": {"commit": "a"}, "dashboard": {"commit": "b"}}
        good = [(item, b"") for item in pair.values()]
        with patch("pull.candidate", side_effect=good):
            activate.confirm(pair, Path("."))
        for bad in (None, ({"commit": "c"}, b"")):
            with patch("pull.candidate", side_effect=[good[0], bad]), self.assertRaises(
                ValueError
            ):
                activate.confirm(pair, Path("."))

    def test_noop_and_drift_close_before_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "live.json").write_text('{"files":{}}')
            profile = dict(
                api=tmp,
                web=tmp,
                evidence=tmp,
                vault="x",
                host=activate.os.uname().nodename,
            )
            with patch("stage.inputs", return_value=({}, {})), patch(
                "promote.trusted", side_effect=lambda p: p
            ), patch("promote.manifest", return_value={}) as manifest, patch(
                "promote.plan", return_value=({}, {})
            ) as plan, patch(
                "activate.confirm"
            ) as confirm:
                self.assertEqual(activate.decide(profile, root, "pair"), "unchanged")
                confirm.assert_not_called()
                plan.return_value = ({"index": b"new"}, {})
                self.assertEqual(activate.decide(profile, root, "pair"), "apply")
                confirm.assert_called_once()
                (root / "pair").mkdir()
                with self.assertRaisesRegex(ValueError, "attempted"):
                    activate.decide(profile, root, "pair")
                manifest.return_value = {"modified": "file"}
                with self.assertRaisesRegex(ValueError, "drift"):
                    activate.decide(profile, root, "pair")
