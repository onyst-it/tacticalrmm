"""Private dashboard-only version policy editor. Preview before applying any change."""

import hashlib
import json
import re
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils.timezone import now
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_aware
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
from logs.models import AuditLog, PendingAction
from tacticalrmm.constants import (
    AGENT_DEFER,
    AuditActionType,
    AuditObjType,
    PAAction,
    PAStatus,
)

CATALOG_SYNC_TTL = timedelta(minutes=5)
CATALOG_SYNC_COOLDOWN = timedelta(seconds=30)
CATALOG_SYNC_ERRORS = {
    "verification_failed": (
        "Catalog verification failed. The previous verified catalog was retained."
    ),
    "worker_failed": "Catalog sync could not complete. Check the background worker and retry.",
    "download_failed": (
        "Release verification data could not be downloaded. "
        "Check outbound HTTPS connectivity and retry. The previous catalog was retained."
    ),
    "verifier_unavailable": (
        "The background worker is missing the release signature verifier. "
        "The previous catalog was retained."
    ),
    "request_expired": "Catalog sync timed out. Request another sync to retry.",
}


def sync_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = parse_datetime(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed is not None and is_aware(parsed) else None


def catalog_sync_status(raw, at=None):
    """Expose bounded status only. Requests never choose host commands or URLs."""
    status = dict(
        request_id=None,
        state="idle",
        requested_at=None,
        started_at=None,
        completed_at=None,
        error=None,
        last_success_at=None,
    )
    if not isinstance(raw, dict):
        return status
    for key in ("requested_at", "started_at", "completed_at", "last_success_at"):
        value = sync_time(raw.get(key))
        if value is not None:
            status[key] = value.isoformat()
    if not re.fullmatch(r"[a-f0-9]{32}", str(raw.get("request_id", ""))):
        return status
    state = raw.get("state")
    if not isinstance(state, str) or state not in {
        "queued",
        "running",
        "succeeded",
        "failed",
    }:
        return status
    status.update(request_id=raw["request_id"], state=state)
    if state in {"queued", "running"}:
        anchor = sync_time(raw.get("started_at") if state == "running" else None)
        anchor = anchor or sync_time(raw.get("requested_at"))
        current = at or now()
        if (
            anchor is None
            or current - anchor > CATALOG_SYNC_TTL
            or anchor - current > timedelta(seconds=30)
        ):
            status.update(
                state="failed",
                completed_at=(
                    (anchor + CATALOG_SYNC_TTL).isoformat() if anchor else None
                ),
                error=CATALOG_SYNC_ERRORS["request_expired"],
            )
    elif state == "failed":
        # The verifier records an error code, never raw stderr.
        code = raw.get("error")
        status["error"] = CATALOG_SYNC_ERRORS.get(
            code if isinstance(code, str) else "worker_failed",
            CATALOG_SYNC_ERRORS["worker_failed"],
        )
    elif status["completed_at"]:
        status["last_success_at"] = status["completed_at"]
    return status


def audit_catalog_sync(raw, state):
    requester = raw.get("requested_by")
    username = requester[:255] if isinstance(requester, str) else "catalog-worker"
    message = (
        "Requested verified agent release catalog sync."
        if state == "queued"
        else "Verified agent release catalog sync " + state + "."
    )
    AuditLog.objects.create(
        username=username,
        action=AuditActionType.TASK_RUN,
        object_type=AuditObjType.CORE,
        message=message,
        after_value={"request_id": raw["request_id"], "state": state},
    )


@transaction.atomic
def claim_catalog_sync(expected_request_id=None):
    """Claim one queued request under the same lock used by the API."""
    current = AgentUpdatePolicy.objects.select_for_update().filter(pk=1).first()
    raw = current.catalog_sync if current else None
    if not isinstance(raw, dict) or raw.get("state") != "queued":
        return None
    if expected_request_id is not None and raw.get("request_id") != expected_request_id:
        return None
    at = now()
    status = catalog_sync_status(raw, at)
    if status["state"] == "failed":
        current.catalog_sync = dict(
            raw,
            state="failed",
            completed_at=at.isoformat(),
            error="request_expired",
        )
        current.save(update_fields=["catalog_sync"])
        audit_catalog_sync(current.catalog_sync, "failed")
        return None
    if status["state"] != "queued":
        return None
    current.catalog_sync = dict(
        raw,
        state="running",
        started_at=at.isoformat(),
        completed_at=None,
        error=None,
    )
    current.save(update_fields=["catalog_sync"])
    audit_catalog_sync(current.catalog_sync, "running")
    return catalog_sync_status(current.catalog_sync, at)


@transaction.atomic
def finish_catalog_sync(
    request_id, state, verified_catalog=None, error_code="verification_failed"
):
    """Complete only the matching running request, never a replacement request."""
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        raise ValueError("Invalid catalog sync request identity")
    if state not in ("succeeded", "failed"):
        raise ValueError("Invalid catalog sync completion state")
    if not isinstance(error_code, str) or error_code not in CATALOG_SYNC_ERRORS:
        raise ValueError("Invalid catalog sync error code")
    if verified_catalog is not None:
        if state != "succeeded":
            raise ValueError("A failed catalog sync cannot publish release pins")
        from agents.owned_updates import merge_verified_catalog

        verified_catalog = merge_verified_catalog({}, verified_catalog)
    current = AgentUpdatePolicy.objects.select_for_update().filter(pk=1).first()
    raw = current.catalog_sync if current else None
    if (
        not isinstance(raw, dict)
        or raw.get("request_id") != request_id
        or raw.get("state") != "running"
    ):
        return None
    at = now()
    current.catalog_sync = dict(
        raw,
        state=state,
        completed_at=at.isoformat(),
        error=error_code if state == "failed" else None,
    )
    if state == "succeeded":
        current.catalog_sync["last_success_at"] = at.isoformat()
        if verified_catalog is not None:
            current.catalog_sync["verified_catalog"] = merge_verified_catalog(
                raw.get("verified_catalog", {}), verified_catalog
            )
    current.save(update_fields=["catalog_sync"])
    audit_catalog_sync(current.catalog_sync, state)
    return catalog_sync_status(current.catalog_sync, at)


@transaction.atomic
def fail_catalog_sync_dispatch(request_id):
    """A failed broker publish must not leave a request reporting as queued."""
    current = AgentUpdatePolicy.objects.select_for_update().filter(pk=1).first()
    raw = current.catalog_sync if current else None
    if (
        not isinstance(raw, dict)
        or raw.get("request_id") != request_id
        or raw.get("state") != "queued"
    ):
        return None
    current.catalog_sync = dict(
        raw, state="failed", completed_at=now().isoformat(), error="worker_failed"
    )
    current.save(update_fields=["catalog_sync"])
    audit_catalog_sync(current.catalog_sync, "failed")
    return catalog_sync_status(current.catalog_sync)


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


def snapshot(policy, agents, clients, history, catalog_sync=None):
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
        "catalog_sync": catalog_sync_status(catalog_sync),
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
                snapshot(
                    policy,
                    agents,
                    clients,
                    current.history if current else [],
                    current.catalog_sync if current else None,
                )
            )
        body = request.data
        if not isinstance(body, dict) or body.get("revision") != state.revision:
            return Response(
                {"detail": "The policy changed. Refresh and try again."}, status=409
            )
        revised = propose(body, policy, clients, agents)
        before = snapshot(policy, agents, clients, state.history, state.catalog_sync)
        after = snapshot(revised, agents, clients, state.history, state.catalog_sync)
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
        return Response(
            snapshot(revised, agents, clients, state.history, state.catalog_sync)
        )


class CatalogSync(UpdateGroups):
    """Queue a verification task without host, Docker or signing privileges."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if getattr(request.user, "agent_id", None) is not None:
            raise PermissionDenied("Endpoint credentials cannot refresh the catalog.")

    def get(self, request):
        current = AgentUpdatePolicy.objects.filter(pk=1).first()
        return Response(
            catalog_sync_status(current.catalog_sync if current else None),
            headers={"Cache-Control": "private, no-store"},
        )

    def post(self, request):
        if not isinstance(request.data, dict) or request.data or request.query_params:
            raise ValidationError("Catalog sync accepts an empty JSON object only.")
        headers = {"Cache-Control": "private, no-store"}
        dispatched = {}
        with transaction.atomic():
            current, _ = AgentUpdatePolicy.objects.select_for_update().get_or_create(
                pk=1
            )
            at = now()
            previous = catalog_sync_status(current.catalog_sync, at)
            if previous["state"] in {"queued", "running"}:
                return Response(previous, status=202, headers=headers)
            raw = current.catalog_sync
            expired = isinstance(raw, dict) and raw.get("state") in {
                "queued",
                "running",
            }
            completed = sync_time(previous["completed_at"])
            if not expired and completed and at - completed < CATALOG_SYNC_COOLDOWN:
                seconds = max(
                    1, int((completed + CATALOG_SYNC_COOLDOWN - at).total_seconds()) + 1
                )
                return Response(
                    {
                        "detail": "A catalog sync just finished. Wait briefly before retrying.",
                        "catalog_sync": previous,
                    },
                    status=429,
                    headers={**headers, "Retry-After": str(min(seconds, 30))},
                )
            current.catalog_sync = dict(
                request_id=uuid4().hex,
                state="queued",
                requested_at=at.isoformat(),
                requested_by=request.user.username,
                requested_user_id=request.user.pk,
                started_at=None,
                completed_at=None,
                error=None,
                last_success_at=previous["last_success_at"],
            )
            if isinstance(raw, dict) and isinstance(raw.get("verified_catalog"), dict):
                current.catalog_sync["verified_catalog"] = raw["verified_catalog"]
            current.save(update_fields=["catalog_sync"])
            audit_catalog_sync(current.catalog_sync, "queued")
            request_id = current.catalog_sync["request_id"]

            def enqueue():
                from agents.tasks import sync_agent_release_catalog

                try:
                    sync_agent_release_catalog.delay(request_id)
                except Exception:
                    dispatched["failed"] = fail_catalog_sync_dispatch(request_id)

            transaction.on_commit(enqueue)
        if "failed" in dispatched:
            return Response(
                dict(
                    dispatched["failed"] or catalog_sync_status(current.catalog_sync),
                    detail=CATALOG_SYNC_ERRORS["worker_failed"],
                ),
                status=503,
                headers=headers,
            )
        return Response(
            catalog_sync_status(current.catalog_sync, at), status=202, headers=headers
        )
