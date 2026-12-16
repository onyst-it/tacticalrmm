from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from apiv3.views import CheckIn


class TestAgentStartup(SimpleTestCase):
    def test_startup_checks_windows_updates_without_bootstrapping_chocolatey(self):
        agent = SimpleNamespace(choco_installed=False, nats_cmd=AsyncMock())
        request = APIRequestFactory().post("/api/v3/checkin/")
        force_authenticate(request, user=SimpleNamespace(is_authenticated=True))

        with patch("apiv3.views.get_object_or_404", return_value=agent):
            response = CheckIn.as_view()(request)

        self.assertEqual(response.status_code, 200)
        agent.nats_cmd.assert_awaited_once_with({"func": "getwinupdates"}, wait=False)
