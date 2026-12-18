"""Private dashboard-only version policy editor. Preview before applying any change."""

import hashlib
import json

from django.conf import settings
from django.db import transaction
from django.utils.timezone import now
from knox.auth import TokenAuthentication
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.utils import is_superuser
from agents.models import Agent
from agents.owned_updates import owned_release
from agents.tasks import send_agent_update_task
from agents.update_groups import DEFAULT, releases, resolve, validate_groups
from clients.models import Client
from core.models import AgentUpdatePolicy
from core.utils import get_core_settings
from logs.models import PendingAction
from tacticalrmm.constants import AGENT_DEFER, PAAction, PAStatus


def automatic(policy):
    return bool(
        get_core_settings().agent_auto_update
        and not policy.get("pause_auto", True)
        and not getattr(settings, "TRMM_DISABLE_AGENT_AUTO_UPDATE_TASK", False)
    )


def inventory():
    return list(
        Agent.objects.select_related("site__client")
        .defer(*AGENT_DEFER)
        .order_by("hostname", "pk")
    )


def snapshot(policy, agents, clients, history):
    pending = dict(
        PendingAction.objects.filter(
            action_type=PAAction.AGENT_UPDATE, status=PAStatus.PENDING
        ).values_list("agent_id", "details")
    )
    rows = []
    for a in agents:
        plan = resolve(a, policy)
        payload = plan.pop("payload")
        rows.append(
            dict(
                id=a.pk,
                name=a.hostname,
                client=a.site.client_id,
                site=a.site.name,
                platform=f"{a.plat}-{a.goarch}",
                version=a.version,
                online=a.status == "online",
                next=payload["version"] if payload else None,
                pending=(pending.get(a.pk) or {}).get("version"),
                **plan,
            )
        )
    return {
        "revision": policy["revision"],
        "groups": policy["groups"],
        "automatic": automatic(policy),
        "releases": [
            {
                "version": v,
                "platforms": [s.removesuffix(".exe") for s in policy["catalog"][v]],
            }
            for v in releases(policy)
        ],
        "clients": clients,
        "endpoints": rows,
        "history": history[:10],
    }


def propose(body, policy, clients, agents):
    original = policy["groups"]
    groups = [dict(g) for g in original]
    change = body.get("group")
    if not isinstance(change, dict):
        raise ValidationError("Missing group.")
    existing = next((g for g in groups if g["id"] == change.get("id")), None)
    if existing:
        groups.remove(existing)
    if body.get("delete") is not True:
        groups.append(change)
    elif not existing or existing["id"] == "all":
        raise ValidationError("This group cannot be removed.")
    members = {
        "endpoints": {a.pk for a in agents},
        "clients": {c["id"] for c in clients},
    }
    # Deleted devices must never prevent unrelated policy edits or acquire
    # a new identity. Discard their stale references on the next save.
    for g in list(groups):
        if g is not change and g["scope"] in members:
            g["members"] = [pk for pk in g["members"] if pk in members[g["scope"]]]
            if not g["members"]:
                groups.remove(g)
    try:
        groups = validate_groups(
            groups, members["clients"], members["endpoints"], policy["catalog"]
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    return dict(policy, groups=groups)


def fingerprint(row):
    return [
        row[k]
        for k in (
            "id",
            "client",
            "version",
            "platform",
            "group",
            "target",
            "next",
            "status",
        )
    ]


class UpdateGroups(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not (request.user.is_superuser or is_superuser(request.user)):
            raise PermissionDenied(
                "Only a TRMM administrator can manage fleet updates."
            )

    def get(self, request):
        return self.process(request, False)

    @transaction.atomic
    def post(self, request):
        return self.process(request, True)

    def process(self, request, edit):
        state = None
        if edit:
            state, _ = AgentUpdatePolicy.objects.select_for_update().get_or_create(pk=1)
        policy = owned_release()
        if not policy or "catalog" not in policy:
            return Response(
                {"detail": "No verified GitHub catalog is active."}, status=503
            )
        clients = list(Client.objects.order_by("name").values("id", "name"))
        agents = inventory()
        if not edit:
            current = AgentUpdatePolicy.objects.filter(pk=1).first()
            return Response(
                snapshot(policy, agents, clients, current.history if current else [])
            )
        body = request.data
        if not isinstance(body, dict) or body.get("revision") != state.revision:
            return Response(
                {"detail": "The policy changed. Refresh and try again."}, status=409
            )
        revised = propose(body, policy, clients, agents)
        before = snapshot(policy, agents, clients, state.history)
        after = snapshot(revised, agents, clients, state.history)
        changed = [
            b
            for a, b in zip(before["endpoints"], after["endpoints"])
            if fingerprint(a) != fingerprint(b)
        ]
        ids = {b["id"] for b in changed}
        sign = [
            state.revision,
            revised["groups"],
            policy["catalog"],
            after["automatic"],
            list(map(fingerprint, after["endpoints"])),
        ]
        signature = hashlib.sha256(
            json.dumps(sign, sort_keys=True).encode()
        ).hexdigest()
        if body.get("action") == "preview":
            return Response(
                dict(
                    preview=signature,
                    changes=changed,
                    groups=revised["groups"],
                    automatic=after["automatic"],
                )
            )
        if body.get("action") != "apply" or body.get("preview") != signature:
            return Response(
                {"detail": "Membership, version or policy changed. Review again."},
                status=409,
            )
        if (
            any(r["status"] == "Rollback" for r in changed)
            and body.get("approveRollback") is not True
        ):
            raise ValidationError("Confirm the listed rollbacks.")
        state.groups = revised["groups"]
        state.revision += 1
        name = next(
            (g["name"] for g in policy["groups"] if g["id"] == body["group"]["id"]),
            DEFAULT["name"],
        )
        label = (
            "Deleted " + name
            if body.get("delete")
            else "Saved " + body["group"]["name"]
        )
        entry = dict(
            at=now().isoformat(),
            by=request.user.username,
            change=label,
            count=len(changed),
            revision=state.revision,
        )
        state.history = [entry] + state.history[:49]
        state.save()
        stale = {b["id"] for b in changed if b["pending"] and b["pending"] != b["next"]}
        PendingAction.objects.filter(
            agent_id__in=stale,
            action_type=PAAction.AGENT_UPDATE,
            status=PAStatus.PENDING,
        ).delete()
        if after["automatic"] and ids:
            send = [
                a.agent_id
                for a in agents
                if a.pk in ids and resolve(a, revised)["payload"]
            ]
            if send:
                transaction.on_commit(
                    lambda: send_agent_update_task.delay(
                        agent_ids=send,
                        token="",
                        force=False,
                        policy_revision=state.revision,
                    ),
                    robust=True,
                )
        revised["revision"] = state.revision
        return Response(snapshot(revised, agents, clients, state.history))
