"""Endpoint-led rotation with durable escrow, apply receipt and final ack.

The managed vault rewraps authorized records in memory for one browser session.
RustDesk uses its separate vault for address-book synchronization.
"""

import asyncio
import base64
import json
import os
import re
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from knox.auth import TokenAuthentication
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from logs.models import AuditLog
from tacticalrmm.constants import AGENT_STATUS_ONLINE, AuditActionType, AuditObjType
from tacticalrmm.permissions import _has_perm, _has_perm_on_agent

from . import overview_vault
from .cortendesk import AddressBook, CortenDeskError
from .models import Agent, CortenDeskLink, ManagedRotation, WindowsOverview


def admin_allowed(user, agent):
    path = os.environ.get("TRMM_MANAGED_ADMIN_FILE")
    if (
        not path
        or not user
        or not user.is_active
        or user.is_installer_user
        or user.block_dashboard_login
        or user.agent_id
    ):
        return False
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
        return (
            user.pk in cfg["operators"]
            and cfg["agents"].get(agent.agent_id) == agent.site.client_id
            and _has_perm_on_agent(user, agent.agent_id)
            and _has_perm(SimpleNamespace(user=user), "can_edit_agent")
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def log(user, a, msg):
    AuditLog.objects.create(
        username=user.username,
        agent=a.hostname,
        agent_id=a.agent_id,
        action=AuditActionType.MODIFY,
        object_type=AuditObjType.AGENT,
        message=msg,
    )


def locked(agent, kind, user):
    row, _ = ManagedRotation.objects.select_for_update().get_or_create(
        agent=agent,
        kind=kind,
        defaults=dict(client=agent.site.client_id, operator=user),
    )
    if row.client != agent.site.client_id:
        raise CortenDeskError("Client changed. Review the protected record.")
    return row


def expose(row, user):
    if row.phase not in ("idle", "ack"):
        raise CortenDeskError("Waiting for confirmation from the endpoint.")
    if not row.due:
        row.due = timezone.now() + timedelta(hours=24)
        row.operator = user
        row.save(update_fields=["due", "operator"])
    return row.due


def locally_enabled(row):
    # Older agents and endpoints without an explicit opt-in must stay idle.
    return WindowsOverview.objects.filter(
        agent_id=row.agent_id,
        reported_at__gte=timezone.now() - timedelta(hours=2),
        report__contains={f"{row.kind}_rotation_enabled": True},
    ).exists()


def start(row, user):
    if not locally_enabled(row):
        raise CortenDeskError("Awaiting a recent endpoint rotation opt-in.")
    if row.phase != "idle":
        raise CortenDeskError("A change is already in progress.")
    row.pending_id = uuid.uuid4().hex
    row.operator = user
    row.phase = "prepare"
    row.retry_at = None
    row.save()
    log(user, row.agent, f"Requested endpoint-managed {row.kind} rotation.")


def rustdesk_context(row, user, agent):
    from .cortendesk_views import CortenDeskAction, CortenDeskPermission

    action = CortenDeskAction()
    config, error = action.config()
    req = SimpleNamespace(user=user)
    if (
        error is not None
        or not config
        or user.pk not in config.operator_ids
        or not CortenDeskPermission().has_permission(req, action)
        or not _has_perm_on_agent(user, agent.agent_id)
    ):
        raise CortenDeskError("Review operator scope.")
    scope = action.scope(config, agent)
    link = CortenDeskLink.objects.select_for_update().filter(agent=agent).first()
    if (
        not scope
        or not link
        or not action.matches(link, scope)
        or link.pending_password
    ):
        raise CortenDeskError("Review device link or previous rotation.")
    payload = dict(
        expected_id=link.rustdesk_id,
        sha256=config.client_sha256,
        library_sha256=config.client_library_sha256,
        id_server=config.id_server,
        relay_server=config.relay_server,
        public_key=config.public_key,
        api_server=config.client_api_origin,
        use_websocket=str(config.use_websocket).lower(),
        allow_cli_password_rotation="true",
    )
    return config, link, payload, AddressBook(config, scope[2])


@sensitive_variables()
def advance(pk):
    # Every phase commits independently. Repeated delivery uses the original ID.
    for _ in range(5):
        with transaction.atomic():
            ref = (
                ManagedRotation.objects.filter(pk=pk).values("agent_id", "kind").first()
            )
            if not ref:
                return
            agent = (
                Agent.objects.select_for_update()
                .select_related("site")
                .get(pk=ref["agent_id"])
            )
            row = ManagedRotation.objects.select_for_update().get(pk=pk)
            user = row.operator
            if (
                not user
                or not user.is_active
                or agent.plat != "windows"
                or agent.site.client_id != row.client
                or agent.status != AGENT_STATUS_ONLINE
                or (row.retry_at and row.retry_at > timezone.now())
            ):
                return
            if row.phase == "idle" and (not row.due or row.due > timezone.now()):
                return
            payload = {}
            if row.kind == "admin":
                if not admin_allowed(user, agent):
                    return
            else:
                config, link, payload, book = rustdesk_context(row, user, agent)
                if (
                    row.phase in ("prepare", "apply")
                    and not config.allow_cli_password_rotation
                ):
                    raise CortenDeskError("Rotation is disabled.")
                if row.phase == "prepare":
                    book.check_shared()
            if row.phase == "idle":
                if row.kind == "rustdesk" and not config.allow_cli_password_rotation:
                    return
                if not locally_enabled(row):
                    return
                start(row, user)
                continue
            if row.phase == "sync":
                book.sync_password(
                    link.rustdesk_id,
                    agent.hostname,
                    config.vault.decrypt(bytes(row.staged)).decode("ascii"),
                )
                link.password = bytes(row.staged)
                link.save(update_fields=["password"])
                confirm(row, agent, user)
                continue
            payload.update(
                kind=row.kind,
                rotation_id=row.pending_id,
                previous=row.active_id,
                phase="commit" if row.phase == "ack" else row.phase,
            )
            reply = asyncio.run(
                agent.nats_cmd(
                    {"func": "managed_rotation", "payload": payload}, timeout=24
                )
            )
            expected = {"prepare": "prepared", "apply": "applied", "ack": "committed"}[
                row.phase
            ]
            if (
                not isinstance(reply, dict)
                or reply.get("status") != expected
                or reply.get("rotation_id") != row.pending_id
            ):
                raise CortenDeskError("Pending a verified endpoint receipt.")
            if row.phase == "prepare":
                if row.kind == "admin":
                    envelope = base64.b64decode(reply.get("sealed", ""), validate=True)
                    if len(envelope) not in (384, 512):
                        raise CortenDeskError("Invalid sealed record.")
                    row.staged = envelope
                else:
                    value = reply.get("candidate", "")
                    if not re.fullmatch("[A-Za-z0-9_-]{32}", value):
                        raise CortenDeskError("Invalid candidate.")
                    row.staged = config.vault.encrypt(value.encode("ascii"))
                row.phase = "apply"
            elif row.phase == "apply":
                if row.kind == "admin":
                    row.current_envelope = bytes(row.staged)
                    confirm(row, agent, user)
                    continue
                row.phase = "sync"
            elif row.phase == "ack":
                row.pending_id = ""
                row.phase = "idle"
                row.save()
                return
            row.save()


def confirm(row, agent, user):
    row.due = None
    row.last_confirmed = timezone.now()
    row.active_id = row.pending_id
    row.staged = b""
    row.phase = "ack"
    row.save()
    log(user, agent, f"Confirmed endpoint-managed {row.kind} rotation.")


class SecurityOverview(APIView):
    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    def finalize_response(self, *args, **kwargs):
        response = super().finalize_response(*args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def target(self, request, agent_id, lock=False):
        if not _has_perm(request, "can_list_agents") or not _has_perm_on_agent(
            request.user, agent_id
        ):
            raise PermissionDenied()
        qs = Agent.objects.select_related("site")
        if lock:
            qs = qs.select_for_update()
        return get_object_or_404(qs, agent_id=agent_id, plat="windows")

    def get(self, request, agent_id):
        agent = self.target(request, agent_id)
        eligible = admin_allowed(request.user, agent)
        verified = eligible and overview_vault.verified(request)
        managed = None
        if verified:
            try:
                managed = overview_vault.public_spki()
            except PermissionDenied:
                pass
        allowed = verified and bool(managed)
        row = ManagedRotation.objects.filter(
            agent=agent, kind="admin", client=agent.site.client_id
        ).first()
        info = WindowsOverview.objects.filter(agent=agent).first()
        records = (
            [
                {k: item[k] for k in ("drive", "volume", "id", "received") if k in item}
                for item in info.recovery_records
            ]
            if info and info.recovery_client == agent.site.client_id and allowed
            else []
        )
        return Response(
            dict(
                ignore=bool(info and info.ignore_bitlocker),
                records=records,
                recorded=info.recovery_updated if records else None,
                report=info.report if info else {},
                reported=info.reported_at if info else None,
                editable=_has_perm(request, "can_edit_agent"),
                operator=allowed,
                relogin=eligible and not verified,
                managed=managed,
                state=row.phase if row else "unmanaged",
                due=row.due if row else None,
                updated=row.last_confirmed if row else None,
            )
        )

    @transaction.atomic
    def post(self, request, agent_id):
        a = self.target(request, agent_id, True)
        if not _has_perm(request, "can_edit_agent"):
            raise PermissionDenied()
        if type(request.data.get("ignore")) is bool:
            WindowsOverview.objects.update_or_create(
                agent=a, defaults={"ignore_bitlocker": request.data["ignore"]}
            )
            log(request.user, a, f"Ignore BitLocker status: {request.data['ignore']}")
            return Response(status=204)
        if not admin_allowed(request.user, a) or not overview_vault.verified(request):
            raise PermissionDenied()
        if request.data.get("action") in ("recovery", "escrow"):
            info, _ = WindowsOverview.objects.select_for_update().get_or_create(agent=a)
            if info.recovery_client and info.recovery_client != a.site.client_id:
                raise PermissionDenied()
            if request.data["action"] == "recovery":
                log(request.user, a, "Accessed sealed BitLocker recovery records.")
                return Response(
                    overview_vault.for_session(
                        request, a, info.recovery_records, admin=False
                    )
                )
            overview_vault.public_spki()
            records = request.data.get("records")
            if not isinstance(records, list) or not 1 <= len(records) <= 50:
                return Response(status=400)
            clean = []
            for item in records:
                if (
                    not isinstance(item, dict)
                    or not re.fullmatch("[A-Z]:", str(item.get("drive", "")))
                    or not re.fullmatch(
                        "[A-F0-9]{8}(-[A-F0-9]{4}){3}-[A-F0-9]{12}",
                        str(item.get("id", "")),
                    )
                ):
                    return Response(status=400)
                try:
                    raw = base64.b64decode(item.get("sealed", ""), validate=True)
                except (TypeError, ValueError):
                    return Response(status=400)
                if len(raw) not in (384, 512):
                    return Response(status=400)
                clean.append(
                    {"drive": item["drive"], "id": item["id"], "sealed": item["sealed"]}
                )
            known = {item["id"]: item for item in info.recovery_records}
            for item in clean:
                if item["id"] in known:
                    return Response(
                        {
                            "detail": "Protector ID already stored. Existing records are preserved."
                        },
                        status=409,
                    )
                known[item["id"]] = item
            info.recovery_client = a.site.client_id
            info.recovery_records = list(known.values())
            info.recovery_updated = timezone.now()
            info.save()
            log(
                request.user,
                a,
                f"Added {len(clean)} sealed BitLocker recovery record(s).",
            )
            return Response(status=204)
        try:
            row = locked(a, "admin", request.user)
            if request.data.get("action") == "initialize" and not row.active_id:
                overview_vault.public_spki()
                start(row, request.user)
                return Response(status=202)
            if request.data.get("action") == "reveal" and row.active_id:
                due = expose(row, request.user)
                log(
                    request.user,
                    a,
                    "Released a sealed local admin record to an authorized operator.",
                )
                record = dict(
                    id=row.active_id,
                    sealed=base64.b64encode(bytes(row.current_envelope)).decode(
                        "ascii"
                    ),
                    due=due,
                )
                return Response(
                    overview_vault.for_session(request, a, [record], admin=True)[0]
                )
        except CortenDeskError:
            pass
        transaction.set_rollback(True)
        return Response(
            {"detail": "Confirm local enrollment and endpoint synchronization."},
            status=409,
        )
