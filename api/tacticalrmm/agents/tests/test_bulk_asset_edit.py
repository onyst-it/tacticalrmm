from unittest.mock import patch

import pytest
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Role, User
from agents.bulk_edit import BulkAssetEdit
from agents.models import Agent
from clients.models import Client, Site
from core.models import CoreSettings

pytestmark = pytest.mark.django_db


@pytest.fixture
def assets():
    client = Client.objects.create(name="Source client")
    source = Site.objects.create(client=client, name="Source site")
    target = Site.objects.create(
        client=Client.objects.create(name="Destination client"), name="Destination site"
    )
    private = Site.objects.create(
        client=Client.objects.create(name="Private client"), name="Private site"
    )
    first = Agent.objects.create(
        agent_id="test-bulk-asset-one", site=source, overdue_email_alert=True
    )
    second = Agent.objects.create(agent_id="test-bulk-asset-two", site=source)
    hidden = Agent.objects.create(agent_id="test-bulk-asset-hidden", site=private)
    role = Role.objects.create(name="Asset operator", can_edit_agent=True)
    role.can_view_clients.add(client)
    role.can_view_sites.add(target)
    user = User.objects.create(username="bulk-asset-operator", role=role)
    return user, first, second, hidden, target


def bulk_edit(user, **payload):
    request = APIRequestFactory().patch(
        "/agents/assets/bulk-edit/", payload, format="json"
    )
    force_authenticate(request, user=user)
    return BulkAssetEdit.as_view()(request)


def test_move_updates_exact_selection_and_enqueues_mesh_sync(
    assets, django_capture_on_commit_callbacks
):
    user, first, second, hidden, target = assets
    CoreSettings.objects.create()
    with patch("agents.bulk_edit.sync_mesh_perms_task.delay") as sync:
        with django_capture_on_commit_callbacks(execute=True):
            response = bulk_edit(
                user, agent_ids=[first.agent_id, first.agent_id], site=target.pk
            )
        sync.assert_called_once_with()

    assert response.data == {"updated": 1}
    first.refresh_from_db()
    second.refresh_from_db()
    hidden.refresh_from_db()
    assert first.site_id == target.pk
    assert first.overdue_email_alert
    assert second.site_id != target.pk
    assert hidden.site_id != target.pk


def test_hidden_selection_or_destination_rejects_entire_change(assets):
    user, first, _, hidden, target = assets
    assert (
        bulk_edit(
            user, agent_ids=[first.agent_id, hidden.agent_id], site=target.pk
        ).status_code
        == 403
    )
    assert (
        bulk_edit(user, agent_ids=[first.agent_id], site=hidden.site_id).status_code
        == 403
    )
    first.refresh_from_db()
    assert first.site_id not in (target.pk, hidden.site_id)


def test_alert_changes_preserve_omitted_fields_and_require_edit_permission(assets):
    user, first, second, _, _ = assets
    response = bulk_edit(
        user, agent_ids=[first.agent_id, second.agent_id], overdue_text_alert=True
    )
    assert response.data == {"updated": 2}
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.overdue_text_alert and second.overdue_text_alert
    assert first.overdue_email_alert

    user.role.can_edit_agent = False
    user.role.save(update_fields=["can_edit_agent"])
    assert (
        bulk_edit(
            user, agent_ids=[first.agent_id], overdue_email_alert=False
        ).status_code
        == 403
    )
