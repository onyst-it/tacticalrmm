from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from packaging.version import Version

from agents.models import Agent
from agents.owned_updates import owned_update_payload
from core.tasks import resolve_pending_actions
from tacticalrmm.constants import AGENT_STATUS_OFFLINE, AGENT_STATUS_ONLINE


class TestOwnedReleaseVersioning(SimpleTestCase):
    def test_numeric_order_and_equivalent_upstream_versions(self):
        self.assertLess(Version("2.12.0.1"), Version("2.12.0.2"))
        self.assertLess(Version("2.12.0.9"), Version("2.12.0.10"))
        self.assertLess(Version("2.12.0.3"), Version("2.12.1.0"))
        self.assertLess(Version("1.6.1.4"), Version("1.6.2.0"))
        self.assertEqual(Version("2.12.1"), Version("2.12.1.0"))

    def test_policy_preserves_pins_and_platform_filenames_on_consolidation(self):
        digest = "a" * 64
        for target in ("2.12.0.10", "2.12.1.0"):
            for platform, arch, suffix in (
                ("windows", "amd64", ".exe"),
                ("linux", "amd64", ""),
                ("darwin", "arm64", ""),
            ):
                with self.subTest(target=target, platform=platform):
                    name = f"tacticalagent-v{target}-{platform}-{arch}{suffix}"
                    release = {
                        "version": target,
                        "pilot_agent_ids": ["pilot"],
                        "sha256": {name: digest},
                    }
                    result = owned_update_payload(
                        "pilot", platform, arch, "2.12.0.9", release
                    )
                    self.assertEqual(result["version"], target)
                    self.assertEqual(result["inno"], name)
                    self.assertEqual(result["sha256"], digest)
                    self.assertTrue(result["url"].endswith(f"/{target}/{name}"))
                    self.assertIsNone(
                        owned_update_payload("other", platform, arch, "2.12.0.9", release)
                    )
                    self.assertIsNone(
                        owned_update_payload("pilot", platform, arch, "2.12.0.8", release)
                    )
                    equivalent = "2.12.1" if target.endswith(".0") else target
                    self.assertIsNone(
                        owned_update_payload("pilot", platform, arch, equivalent, release)
                    )
                    self.assertIsNone(
                        owned_update_payload("pilot", platform, arch, "2.13.0", release)
                    )
                    release["sha256"] = {}
                    self.assertIsNone(
                        owned_update_payload("pilot", platform, arch, "2.12.0.9", release)
                    )

    @override_settings(LATEST_AGENT_VER="2.12.1.0", ONYST_AGENT_UPDATE_POLICY_FILE=None)
    def test_update_dispatch_skips_already_current_and_newer(self):
        with patch("agents.models.Agent.nats_cmd") as send:
            for installed in ("2.12.1", "2.12.1.0", "2.12.1.1"):
                agent = Agent(goarch="amd64", version=installed)
                self.assertEqual(agent.do_update(), "already current")
            send.assert_not_called()

    @override_settings(LATEST_AGENT_VER="2.12.0")
    def test_pending_actions_compare_the_recorded_target(self):
        def pending(pk, current, target, status=AGENT_STATUS_ONLINE):
            return SimpleNamespace(
                id=pk,
                details={"version": target},
                agent=SimpleNamespace(status=status, version=current),
            )

        with patch("core.tasks.PendingAction") as actions:
            queryset = actions.objects.select_related.return_value.defer.return_value
            queryset.filter.return_value = [
                pending(1, "2.12.1", "2.12.1.0"),
                pending(2, "2.12.1.1", "2.12.1.0"),
                pending(3, "2.12.0.7", "2.12.1.0"),
                pending(4, "2.12.1.0", "2.12.1.0", AGENT_STATUS_OFFLINE),
                pending(5, "unknown", "2.12.1.0"),
            ]
            resolve_pending_actions()
            actions.objects.filter.assert_called_once_with(pk__in=[1, 2])
            actions.objects.filter.return_value.update.assert_called_once_with(
                status="completed"
            )
