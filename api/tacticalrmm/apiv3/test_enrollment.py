import hashlib
import json
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from rest_framework.test import APIRequestFactory

from accounts.models import User
from agents.models import Agent
from apiv3 import enrollment
from apiv3.views import Installer, NewAgent
from clients.models import Client, Site
from tacticalrmm.test import TacticalTestCase


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class TestEnrollment(TacticalTestCase):
    def setUp(self):
        self.setup_coresettings()
        self.factory = APIRequestFactory()
        self.user = User.objects.create_user(
            username="test-installer",
            is_installer_user=True,
            block_dashboard_login=True,
        )
        Client.objects.bulk_create([Client(pk=2, name=enrollment.INTAKE_CLIENT)])
        Site.objects.bulk_create([Site(pk=2, client_id=2, name=enrollment.INTAKE_SITE)])
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pin = Path(temp.name) / "intake.sha256"
        self.policy = Path(temp.name) / "intake.json"
        self.trmm = "onyst_trmm_" + secrets.token_hex(32)
        self.legacy = "onyst_syncro_" + secrets.token_hex(32)
        self.pin.write_text(digest(self.trmm), encoding="ascii")
        self.policy.write_text(
            json.dumps(
                {
                    "site_id": 2,
                    "credential_sha256": digest(self.legacy),
                    "targets": {"existing": "server"},
                }
            )
        )
        config = patch.multiple(
            enrollment, AUTO_VERIFIER=self.pin, POLICY_FILE=self.policy
        )
        config.start()
        self.addCleanup(config.stop)
        for target in (
            "reload_nats",
            "sync_mesh_perms_task.delay",
            "cache_agents_alert_template.delay",
        ):
            mock = patch("apiv3.views." + target)
            mock.start()
            self.addCleanup(mock.stop)

    def installer(self, token, version=False):
        headers = {"HTTP_AUTHORIZATION": "Token " + token}
        url = "/api/v3/installer/"
        if version:
            req = self.factory.post(
                url, {"version": settings.LATEST_AGENT_VER}, format="json", **headers
            )
        else:
            req = self.factory.get(url, **headers)
        return Installer.as_view()(req).status_code

    def register(self, token, **changes):
        payload = {
            "agent_id": secrets.token_hex(24),
            "site": 2,
            "hostname": "DESKTOP",
            "monitoring_type": "workstation",
            "plat": "windows",
            "goarch": "amd64",
            "mesh_node_id": "",
            "description": "",
        }
        payload.update(changes)
        req = self.factory.post(
            "/api/v3/newagent/",
            payload,
            format="json",
            HTTP_AUTHORIZATION="Token " + token,
        )
        req._client_ip = "127.0.0.1"
        return NewAgent.as_view()(req).status_code

    def test_reusable_token_registers_both_roles_and_rejects_duplicate(self):
        self.assertEqual(self.installer(self.trmm), 200)
        self.assertEqual(self.installer(self.trmm, version=True), 200)
        self.assertEqual(self.register(self.trmm), 200)
        self.assertEqual(
            self.register(self.trmm, hostname="SERVER", monitoring_type="server"), 200
        )
        self.assertEqual(self.register(self.trmm, hostname="desktop"), 409)
        self.assertEqual(Agent.objects.filter(site_id=2).count(), 2)

    def test_distinct_verifiers_and_immediate_revocation(self):
        for key in (
            self.trmm.replace("_trmm_", "_syncro_"),
            self.legacy.replace("_syncro_", "_trmm_"),
            self.trmm[:-1],
            self.trmm + "0",
        ):
            self.assertEqual(self.installer(key), 401)
        self.pin.unlink()
        self.assertEqual(self.installer(self.trmm), 401)
        self.assertEqual(self.installer(self.legacy), 200)
        self.pin.write_text(digest(self.trmm))
        self.policy.unlink()
        self.assertEqual(self.installer(self.legacy), 401)
        self.assertEqual(self.installer(self.trmm), 200)

    def test_original_credential_still_checks_hostname_and_role(self):
        self.assertEqual(self.register(self.legacy), 403)
        self.assertEqual(self.register(self.legacy, hostname="EXISTING"), 403)
        self.assertEqual(
            self.register(self.legacy, hostname="EXISTING", monitoring_type="server"),
            200,
        )

    def test_wrong_scope_never_creates_an_agent(self):
        for changes in (
            dict(site=1),
            dict(plat="linux"),
            dict(plat="darwin"),
            dict(goarch="386"),
            dict(goarch="arm64"),
            dict(mesh_node_id="foreign"),
            dict(hostname="  "),
            dict(monitoring_type="other"),
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.register(self.trmm, **changes), 403)
        self.assertFalse(Agent.objects.exists())

    def test_renamed_site_or_privileged_installer_fails_closed(self):
        Site.objects.filter(pk=2).update(name="Other")
        self.assertEqual(self.installer(self.trmm), 401)
        Site.objects.filter(pk=2).update(name=enrollment.INTAKE_SITE)
        User.objects.filter(pk=self.user.pk).update(is_superuser=True)
        self.assertEqual(self.installer(self.trmm), 401)

    def test_standard_token_falls_through(self):
        request = self.factory.get("/", HTTP_AUTHORIZATION="Token unrelated")
        self.assertIsNone(enrollment.EnrollmentAuthentication().authenticate(request))
