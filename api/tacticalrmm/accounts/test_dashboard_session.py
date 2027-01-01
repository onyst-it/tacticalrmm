from datetime import timedelta

import pytest
from django.utils import timezone
from knox.models import AuthToken
from rest_framework.test import APIClient

from accounts.models import User

pytestmark = pytest.mark.django_db
URL = "/accounts/session/"


@pytest.fixture
def session():
    user = User.objects.create(username="synthetic-dashboard")
    record, token = AuthToken.objects.create(user=user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Token " + token)
    return client, user, record


def test_probe_neither_extends_deadline_nor_returns_user_data(session):
    client, user, record = session
    record.expiry = timezone.now() + timedelta(minutes=5)
    record.save()
    expiry = record.expiry
    res = client.get(URL)
    assert res.status_code == 200
    assert set(res.data) == {"authenticated", "expires_in"}
    assert res.data["authenticated"] and 0 < res.data["expires_in"] <= 300
    assert "no-store" in res["Cache-Control"]
    record.refresh_from_db()
    assert record.expiry == expiry
    record.delete()
    denied = client.get(URL)
    assert denied.status_code == 401 and "no-store" in denied["Cache-Control"]


def test_probe_requires_live_dashboard_session(session):
    client, user, record = session
    assert APIClient().get(URL).status_code == 401
    record.expiry = timezone.now() - timedelta(seconds=10)
    record.save()
    assert client.get(URL).status_code == 401


@pytest.mark.parametrize("flag", ["block_dashboard_login", "is_installer_user"])
def test_probe_denies_non_dashboard_users(session, flag):
    client, user, record = session
    setattr(user, flag, True)
    user.save()
    assert client.get(URL).status_code == 403
