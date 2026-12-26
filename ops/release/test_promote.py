import tempfile
import unittest
from pathlib import Path
import sys

if sys.platform == "linux":
    import promote

from test_pull import archive


@unittest.skipUnless(sys.platform == "linux", "Linux host integration")
class Plan(unittest.TestCase):
    def test_private_settings_collision_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            api = root / "api"
            (api / "tacticalrmm").mkdir(parents=True)
            (api / "tacticalrmm/local_settings.py").write_text("SITE = True")
            (api / "app.py").write_text("print(1)")
            (api / "migrations").mkdir()
            (api / "migrations/one.py").write_text("v=1")
            web = root / "web"
            web.mkdir()
            (web / "index.html").write_text("old")
            (web / "env-config.js").write_text("private")
            files = {"app.py": "print(2)", "migrations/one.py": "v=1"}
            packages = {
                "backend": archive(files),
                "dashboard": archive({"index.html": "new", "asset.js": "a"}),
            }
            changes, static = promote.plan(api, web, packages, "/synthetic")
            self.assertEqual(len(changes), 3)
            self.assertEqual(len(static), 1)
            self.assertEqual((web / "index.html").read_text(), "old")
            self.assertEqual((web / "env-config.js").read_text(), "private")
            (web / "asset.js").write_text("b")
            with self.assertRaisesRegex(ValueError, "static asset"):
                promote.plan(api, web, packages, "/synthetic")
            files["migrations/one.py"] = "v=2"
            packages["backend"] = archive(files)
            with self.assertRaisesRegex(ValueError, "schema"):
                promote.plan(api, web, packages, "/synthetic")
