from unittest.mock import Mock

import pytest

from agents.models import Agent
from clients.models import Client, Site
from core.mesh_inventory import InventoryConflict, reconcile_agent, reconcile_group
from core.models import MeshInventoryGroup, MeshInventoryNode

pytestmark = pytest.mark.django_db


def group_id(char):
    return "mesh//" + char * 64


def node_id(char):
    return "node//" + char * 64


def test_new_empty_client_gets_group_and_rename_uses_same_group():
    client = Client.objects.create(name="First")
    groups = {}
    api = Mock()
    api.mutate.return_value = {"meshid": group_id("a")}

    assert reconcile_group(client.pk, groups, api) == group_id("a")
    api.mutate.assert_called_once_with(
        "createmesh",
        meshname="First",
        meshtype=2,
        desc=f"Linked to TacticalRMM client ID {client.pk}",
    )
    Client.objects.filter(pk=client.pk).update(name="Renamed")
    api.reset_mock()
    assert reconcile_group(client.pk, groups, api) == group_id("a")
    api.mutate.assert_called_once_with(
        "editmesh", meshid=group_id("a"), meshname="Renamed"
    )


def test_verified_node_follows_agent_to_another_client_and_moves_only_once():
    first = Client.objects.create(name="First")
    second = Client.objects.create(name="Second")
    source_site = Site.objects.create(client=first, name="Main")
    target_site = Site.objects.create(client=second, name="Main")
    a = Agent.objects.create(
        hostname="laptop",
        agent_id="rmm-id",
        site=source_site,
        mesh_node_id="x" * 64,
    )
    MeshInventoryGroup.objects.create(client=first, mesh_group_id=group_id("a"))
    MeshInventoryGroup.objects.create(client=second, mesh_group_id=group_id("b"))
    MeshInventoryNode.objects.create(agent=a, mesh_node_id=node_id("x"))
    groups = {group_id("a"): {"mtype": 2}, group_id("b"): {"mtype": 2}}
    nodes = {
        node_id("x"): {"meshid": group_id("a"), "name": "laptop"},
        node_id("y"): {"meshid": group_id("a"), "name": "recovery-only"},
    }

    Agent.objects.filter(pk=a.pk).update(site=target_site)
    api = Mock()
    assert reconcile_agent(a.pk, api, groups, nodes) == "linked"
    api.mutate.assert_called_once_with(
        "changeDeviceMesh", nodeids=[node_id("x")], meshid=group_id("b")
    )
    assert nodes[node_id("y")]["meshid"] == group_id("a")
    api.reset_mock()
    assert reconcile_agent(a.pk, api, groups, nodes) == "linked"
    api.mutate.assert_not_called()


def test_unknown_node_cannot_claim_another_clients_device():
    first = Client.objects.create(name="First")
    target_site = Site.objects.create(client=first, name="Main")
    a = Agent.objects.create(
        hostname="laptop",
        agent_id="rmm-id",
        site=target_site,
        mesh_node_id="x" * 64,
    )
    MeshInventoryGroup.objects.create(client=first, mesh_group_id=group_id("a"))
    groups = {group_id("a"): {"mtype": 2}, group_id("b"): {"mtype": 2}}
    nodes = {node_id("x"): {"meshid": group_id("b"), "name": "laptop"}}
    api = Mock()
    with pytest.raises(InventoryConflict, match="ownership"):
        reconcile_agent(a.pk, api, groups, nodes)
    api.mutate.assert_not_called()


def test_client_event_is_dispatched_after_commit(
    settings, django_capture_on_commit_callbacks, monkeypatch
):
    from core.tasks import sync_mesh_inventory_task

    settings.MESH_INVENTORY_SYNC = True
    publish = Mock()
    monkeypatch.setattr(sync_mesh_inventory_task, "apply_async", publish)
    with django_capture_on_commit_callbacks(execute=True):
        client = Client.objects.create(name="First")
        publish.assert_not_called()
    publish.assert_called_once_with(kwargs={"client_id": client.pk}, retry=False)
