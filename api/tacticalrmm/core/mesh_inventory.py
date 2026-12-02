import asyncio
import base64
import json
import re
import unicodedata
from collections import Counter
from uuid import uuid4

import websockets
from django.conf import settings
from django.db import transaction
from django.db.models import Q

from agents.models import Agent
from clients.models import Client
from core.models import MeshInventoryGroup, MeshInventoryNode
from core.utils import get_mesh_ws_url

GROUP_ID = re.compile(r"mesh//[A-Za-z0-9@$]{64}")
SHORT_NODE_ID = re.compile(r"[A-Za-z0-9@$]{64}")
MARKER = "Linked to TacticalRMM client ID "


class InventoryConflict(Exception):
    """The inventory cannot be updated safely."""


class MeshInventoryUnavailable(Exception):
    """MeshCentral did not acknowledge an inventory operation."""


def canonical_node(value):
    if not isinstance(value, str):
        return None
    value = value.removeprefix("node//")
    if re.fullmatch(r"[a-fA-F0-9]{96}", value):
        value = base64.b64encode(bytes.fromhex(value)).decode()
        value = value.replace("+", "@").replace("/", "$")
    return f"node//{value}" if SHORT_NODE_ID.fullmatch(value) else None


def valid_group_name(name):
    return (
        isinstance(name, str)
        and 0 < len(name) <= 128
        and name == name.strip()
        and not any(unicodedata.category(c).startswith("C") for c in name)
    )


def node_matches_hostname(node, hostname):
    return any(
        str(node.get(field, "")).casefold() == hostname.casefold()
        for field in ("name", "rname", "host")
    )


def index_nodes(groups):
    result = {}
    for group_id, values in groups.items():
        if not GROUP_ID.fullmatch(group_id) or not isinstance(values, list):
            raise MeshInventoryUnavailable("Invalid MeshCentral node inventory")
        for node in values:
            node_id = canonical_node(node.get("_id"))
            if not node_id or node_id in result:
                raise MeshInventoryUnavailable("Ambiguous MeshCentral node inventory")
            result[node_id] = dict(node, meshid=group_id)
    return result


class MeshInventoryAPI:
    async def _request(self, action, params):
        response_id = uuid4().hex

        async def receive(socket):
            await socket.send(
                json.dumps(dict(params, action=action, responseid=response_id))
            )
            async for text in socket:
                data = json.loads(text)
                matches_request = data.get("responseid") == response_id
                is_group_snapshot = action == "meshes" and "responseid" not in data
                if data.get("action") == action and (
                    matches_request or is_group_snapshot
                ):
                    return data
            raise MeshInventoryUnavailable("MeshCentral closed the inventory session")

        try:
            async with websockets.connect(
                get_mesh_ws_url(), open_timeout=5, close_timeout=1, max_size=2**24
            ) as socket:
                return await asyncio.wait_for(receive(socket), timeout=8)
        except Exception:
            # The WebSocket URL contains a short-lived signature. Do not log it.
            raise MeshInventoryUnavailable(
                "MeshCentral inventory request failed"
            ) from None

    def request(self, action, **params):
        return asyncio.run(self._request(action, params))

    def mutate(self, action, **params):
        result = self.request(action, **params)
        if result.get("result") not in ("ok", "Device already in correct group"):
            raise MeshInventoryUnavailable(f"MeshCentral rejected {action}")
        return result

    def groups(self):
        result = {}
        for group in self.request("meshes").get("meshes", ()):
            group_id = group.get("_id", "")
            if GROUP_ID.fullmatch(group_id):
                result[group_id] = group
        return result

    def nodes(self):
        grouped = self.request("nodes").get("nodes")
        if not isinstance(grouped, dict):
            raise MeshInventoryUnavailable(
                "MeshCentral did not return a node inventory"
            )
        return index_nodes(grouped)


def reconcile_group(client_id, groups, api):
    with transaction.atomic():
        client = Client.objects.select_for_update().filter(pk=client_id).first()
        if client is None:
            return None
        name = client.name
        if not valid_group_name(name):
            raise InventoryConflict("Invalid client name")
        if Client.objects.filter(name__iexact=name).exclude(pk=client_id).exists():
            raise InventoryConflict("Ambiguous TRMM client name")

        binding = MeshInventoryGroup.objects.filter(client_id=client_id).first()
        candidates = [
            group_id
            for group_id, group in groups.items()
            if group.get("desc") == f"{MARKER}{client_id}"
        ]
        if not binding and len(candidates) > 1:
            raise InventoryConflict("Multiple groups claim this TRMM client")
        group_id = binding.mesh_group_id if binding else next(iter(candidates), None)
        name_conflicts = [
            value
            for value, group in groups.items()
            if value != group_id
            and str(group.get("name", "")).casefold() == name.casefold()
        ]
        if name_conflicts:
            raise InventoryConflict("MeshCentral group name collision")
        if group_id and (
            group_id not in groups
            or groups[group_id].get("mtype") != 2
            or (
                not binding
                and MeshInventoryGroup.objects.filter(mesh_group_id=group_id).exists()
            )
        ):
            raise InventoryConflict("Bound MeshCentral group is missing or reserved")

        if not group_id:
            result = api.mutate(
                "createmesh", meshname=name, meshtype=2, desc=f"{MARKER}{client_id}"
            )
            group_id = result.get("meshid", "")
            if not GROUP_ID.fullmatch(group_id) or group_id in groups:
                raise MeshInventoryUnavailable(
                    "MeshCentral returned an invalid group ID"
                )
            groups[group_id] = {
                "mtype": 2,
                "name": name,
                "desc": f"{MARKER}{client_id}",
            }
        elif groups[group_id].get("name") != name:
            api.mutate("editmesh", meshid=group_id, meshname=name)
            groups[group_id]["name"] = name
        if not binding:
            MeshInventoryGroup.objects.create(
                client_id=client_id, mesh_group_id=group_id
            )
        return group_id


def duplicate_report(agent_pk, node_id):
    short = node_id.removeprefix("node//")
    binary = base64.b64decode(short.replace("@", "+").replace("$", "/"))
    return (
        Agent.objects.exclude(pk=agent_pk)
        .filter(
            Q(mesh_node_id__in=(node_id, short))
            | Q(mesh_node_id__iexact=binary.hex())
            | Q(mesh_node_id__iexact=f"node//{binary.hex()}")
        )
        .exists()
    )


def allowed_initial_group(agent, node, target, groups, nodes):
    source = node["meshid"]
    if source == target:
        return True
    staging = getattr(settings, "MESH_INVENTORY_ENROLLMENT_GROUP", "")
    return (
        source == staging
        and GROUP_ID.fullmatch(staging) is not None
        and groups.get(staging, {}).get("mtype") == 2
        and not str(groups[staging].get("desc", "")).startswith(MARKER)
        and not MeshInventoryGroup.objects.filter(mesh_group_id=staging).exists()
        and not Agent.objects.filter(hostname__iexact=agent.hostname)
        .exclude(pk=agent.pk)
        .exists()
        and sum(
            value["meshid"] == staging and node_matches_hostname(value, agent.hostname)
            for value in nodes.values()
        )
        == 1
    )


def reconcile_agent(agent_pk, api, groups, nodes):
    with transaction.atomic():
        agent = (
            Agent.objects.select_related("site__client")
            .select_for_update(of=("self", "site", "site__client"))
            .filter(pk=agent_pk)
            .first()
        )
        if agent is None:
            return "removed"
        target = (
            MeshInventoryGroup.objects.filter(client_id=agent.site.client_id)
            .values_list("mesh_group_id", flat=True)
            .first()
        )
        if not target or groups.get(target, {}).get("mtype") != 2:
            return "waiting_for_client_group"
        binding = MeshInventoryNode.objects.filter(agent_id=agent_pk).first()
        reported = canonical_node(agent.mesh_node_id)
        if not reported:
            return "waiting_for_agent_node"
        if binding and binding.mesh_node_id != reported:
            raise InventoryConflict(
                "Agent reported a different verified MeshCentral node"
            )
        node = nodes.get(reported)
        if node is None:
            return "waiting_for_meshcentral_node"
        if duplicate_report(agent_pk, reported):
            raise InventoryConflict(
                "Multiple TRMM agents reported this MeshCentral node"
            )
        if not binding:
            if (
                MeshInventoryNode.objects.filter(mesh_node_id=reported).exists()
                or not node_matches_hostname(node, agent.hostname)
                or not allowed_initial_group(agent, node, target, groups, nodes)
            ):
                raise InventoryConflict(
                    "Initial MeshCentral node ownership is unverified"
                )
            MeshInventoryNode.objects.create(agent_id=agent_pk, mesh_node_id=reported)
        short_node = reported.removeprefix("node//")
        if agent.mesh_node_id != short_node:
            Agent.objects.filter(pk=agent_pk).update(mesh_node_id=short_node)
        if node["meshid"] != target:
            api.mutate("changeDeviceMesh", nodeids=[reported], meshid=target)
            node["meshid"] = target
        desired = {"name": agent.hostname, "desc": agent.description or ""}
        if any((node.get(key) or "") != value for key, value in desired.items()):
            api.mutate("changedevice", nodeid=reported, **desired)
            node.update(desired)
        return "linked"


def reconcile_inventory(client_id=None, agent_pk=None, site_id=None, api=None):
    api = api or MeshInventoryAPI()
    agents = Agent.objects.all()
    if agent_pk is not None:
        agents = agents.filter(pk=agent_pk)
    if site_id is not None:
        agents = agents.filter(site_id=site_id)
    if client_id is not None:
        agents = agents.filter(site__client_id=client_id)
    if client_id is None and agent_pk is None and site_id is None:
        client_ids = Client.objects.values_list("pk", flat=True)
    else:
        client_ids = set(agents.values_list("site__client_id", flat=True))
        if client_id is not None:
            client_ids.add(client_id)

    groups = api.groups()
    counts = Counter()
    blocked_clients = set()
    for pk in sorted(client_ids):
        try:
            reconcile_group(pk, groups, api)
        except InventoryConflict:
            counts["client_conflict"] += 1
            blocked_clients.add(pk)

    eligible = agents.exclude(site__client_id__in=blocked_clients)
    if eligible.exists():
        nodes = api.nodes()
        for pk in eligible.values_list("pk", flat=True).iterator():
            try:
                counts[reconcile_agent(pk, api, groups, nodes)] += 1
            except InventoryConflict:
                counts["agent_conflict"] += 1
    return dict(counts)
