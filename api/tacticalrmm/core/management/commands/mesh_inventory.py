from uuid import uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from agents.models import Agent
from clients.models import Client
from core.mesh_inventory import (
    GROUP_ID,
    MARKER,
    InventoryConflict,
    MeshInventoryAPI,
    MeshInventoryUnavailable,
    canonical_node,
    duplicate_report,
    node_matches_hostname,
    reconcile_inventory,
)
from core.models import MeshInventoryGroup, MeshInventoryNode
from tacticalrmm.utils import redis_lock


class Command(BaseCommand):
    help = "Reconcile or bind verified TacticalRMM and MeshCentral inventory IDs."

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument("--sync", action="store_true")
        action.add_argument("--bind-client", nargs=2, metavar=("CLIENT_PK", "GROUP_ID"))
        action.add_argument("--bind-agent", nargs=2, metavar=("AGENT_PK", "NODE_ID"))

    def handle(self, *args, **options):
        if not getattr(settings, "MESH_INVENTORY_SYNC", False):
            raise CommandError("Enable MESH_INVENTORY_SYNC before binding inventory.")
        with redis_lock("trmm-mesh-inventory", uuid4().hex) as locked:
            if not locked:
                raise CommandError("An inventory reconciliation is in progress.")
            try:
                self.run_operation(options)
            except (InventoryConflict, MeshInventoryUnavailable) as error:
                raise CommandError(str(error)) from None

    def run_operation(self, options):
        api = MeshInventoryAPI()
        if options["sync"]:
            self.stdout.write(str(reconcile_inventory(api=api)))
        elif options["bind_client"]:
            self.bind_client(api, *options["bind_client"])
        else:
            self.bind_agent(api, *options["bind_agent"])

    @transaction.atomic
    def bind_client(self, api, client_pk, group_id):
        if not client_pk.isascii() or not client_pk.isdecimal():
            raise CommandError("Expected a numeric TRMM client ID.")
        client = Client.objects.select_for_update().filter(pk=client_pk).first()
        groups = api.groups()
        match = groups.get(group_id) or {}
        if (
            client is None
            or not GROUP_ID.fullmatch(group_id)
            or match.get("mtype") != 2
            or str(match.get("name", "")).casefold() != client.name.casefold()
            or (
                str(match.get("desc", "")).startswith(MARKER)
                and match.get("desc") != f"{MARKER}{client.pk}"
            )
        ):
            raise CommandError("The group is not a matching MeshCentral agent group.")
        existing = MeshInventoryGroup.objects.filter(client=client).first()
        if existing and existing.mesh_group_id == group_id:
            self.stdout.write("MeshCentral group is already bound.")
            return
        if (
            existing
            or MeshInventoryGroup.objects.filter(mesh_group_id=group_id).exists()
        ):
            raise CommandError("The client or MeshCentral group already has a binding.")
        MeshInventoryGroup.objects.create(client=client, mesh_group_id=group_id)
        self.stdout.write("Verified MeshCentral group binding saved.")

    @transaction.atomic
    def bind_agent(self, api, agent_pk, raw_node_id):
        if not agent_pk.isascii() or not agent_pk.isdecimal():
            raise CommandError("Expected a numeric TRMM agent ID.")
        agent = Agent.objects.select_for_update().filter(pk=agent_pk).first()
        node_id = canonical_node(raw_node_id)
        node = api.nodes().get(node_id)
        if not agent or not node or not node_matches_hostname(node, agent.hostname):
            raise CommandError("The MeshCentral node does not match this TRMM agent.")
        current = canonical_node(agent.mesh_node_id)
        if (current and current != node_id) or duplicate_report(agent.pk, node_id):
            raise CommandError("A conflicting TRMM node report needs review.")
        existing = MeshInventoryNode.objects.filter(agent=agent).first()
        if existing and existing.mesh_node_id == node_id:
            self.stdout.write("MeshCentral node is already bound.")
            return
        if existing or MeshInventoryNode.objects.filter(mesh_node_id=node_id).exists():
            raise CommandError("The agent or MeshCentral node already has a binding.")
        MeshInventoryNode.objects.create(agent=agent, mesh_node_id=node_id)
        Agent.objects.filter(pk=agent.pk).update(
            mesh_node_id=node_id.removeprefix("node//")
        )
        self.stdout.write("Verified MeshCentral node binding saved.")
