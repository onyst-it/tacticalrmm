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
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from knox.auth import TokenAuthentication
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from logs.models import AuditLog
from tacticalrmm.constants import AGENT_STATUS_ONLINE, AuditActionType, AuditObjType
from tacticalrmm.permissions import _has_perm, _has_perm_on_agent

from . import overview_vault
from .cortendesk import AddressBook, CortenDeskError
from .models import Agent, CortenDeskLink, ManagedRotation, WindowsOverview


def admin_allowed(user, agent, *, automatic=False):
    # Management authority is separate from a request to read a stored record.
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
        bindings = cfg.get("agents", {})
        # A protected operator with edit access can supervise the native
        # enrollment workflow. Never broaden manual or script permissions.
        bound = bindings.get(agent.agent_id) == agent.site.client_id
        if automatic:
            bound = (
                agent.plat == "windows"
                and cfg.get("automatic_admin", True) is True
                and (bound or agent.agent_id not in bindings)
            )
        return (
            user.pk in cfg["operators"]
            and bound
            and _has_perm_on_agent(user, agent.agent_id)
            and _has_perm(SimpleNamespace(user=user), "can_edit_agent")
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def enrollment_manager(agent):
    """Pick an existing authorized manager, never the reporting agent or viewer."""
    try:
        policy = json.loads(Path(os.environ["TRMM_MANAGED_ADMIN_FILE"]).read_text())
        ids = policy["operators"]
        if (
            policy.get("automatic_admin", True) is not True
            or not isinstance(ids, list)
            or not all(type(pk) is int and pk > 0 for pk in ids)
        ):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    for user in User.objects.filter(pk__in=ids).select_related("role").order_by("pk"):
        if admin_allowed(user, agent, automatic=True):
            return user
    return None


def enrollment_binding(agent, *, recent=False):
    reports = WindowsOverview.objects.filter(
        agent=agent, report__admin_managed_client=agent.site.client_id
    )
    if recent:
        reports = reports.filter(reported_at__gte=timezone.now() - timedelta(hours=2))
    return reports.values_list("report__admin_binding", flat=True).first()


def can_view_record(request, agent, *, admin):
    # The same role applies to existing and future Windows assets. The vault
    # separately verifies the operator's two-factor session on every release.
    permission = (
        "can_view_local_admin_password" if admin else "can_view_bitlocker_recovery_keys"
    )
    user = request.user
    return bool(
        agent.plat == "windows"
        and user.is_active
        and not user.is_installer_user
        and not user.block_dashboard_login
        and not user.agent_id
        and _has_perm(request, "can_list_agents")
        and _has_perm(request, permission)
        and _has_perm_on_agent(user, agent.agent_id)
    )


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


ADMIN_MAX_AGE = timedelta(days=7)
REVEAL_INTERVAL = timedelta(hours=24)


def rotation_deadline(row):
    """Only confirmed local passwords have an age limit. Keep RustDesk independent."""
    if row.kind == "admin" and row.active_id and row.last_confirmed:
        weekly = row.last_confirmed + ADMIN_MAX_AGE
        return min(weekly, row.due) if row.due else weekly
    return row.due


def rotation_due(now):
    # Derive the weekly deadline from the durable confirmation timestamp.
    # Existing records need no migration and offline time never resets the clock.
    weekly = Q(kind="admin", last_confirmed__lte=now - ADMIN_MAX_AGE) & ~Q(active_id="")
    return Q(due__lte=now) | weekly | ~Q(phase="idle")


def expose(row, user):
    if row.phase not in ("idle", "ack"):
        raise CortenDeskError("Waiting for confirmation from the endpoint.")
    if not row.due:
        # Reading must not transfer rotation authority to a view-only user.
        if row.kind == "admin" and not admin_allowed(user, row.agent):
            if not admin_allowed(
                row.operator, row.agent, automatic=bool(enrollment_binding(row.agent))
            ):
                raise CortenDeskError("An authorized rotation manager is required.")
            user = row.operator
        row.due = timezone.now() + REVEAL_INTERVAL
        row.operator = user
        row.save(update_fields=["due", "operator"])
    return rotation_deadline(row)


def locally_enabled(row):
    # Require a recent native acknowledgment or the legacy local opt-in.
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
            deadline = rotation_deadline(row)
            if row.phase == "idle" and (not deadline or deadline > timezone.now()):
                return
            renewal = row.kind == "admin" and bool(row.active_id) and row.phase != "ack"
            if renewal and (
                not row.current_envelope
                or not row.last_confirmed
                or not deadline
                or deadline > timezone.now()
                or not agent.last_seen
                or (row.retry_at and agent.last_seen <= row.retry_at)
            ):
                return
            payload = {}
            if row.kind == "admin":
                binding = enrollment_binding(agent, recent=True)
                if not admin_allowed(user, agent, automatic=bool(binding)):
                    return
                if binding:
                    payload["admin_binding"] = binding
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
            # Old agents reject this kind. Never retry a renewal as account setup.
            payload.update(
                kind="admin_renewal" if renewal else row.kind,
                rotation_id=row.pending_id,
                previous=row.active_id,
                phase="commit" if row.phase == "ack" else row.phase,
            )
            reply = asyncio.run(
                agent.nats_cmd(
                    {"func": "managed_rotation", "payload": payload}, timeout=24
                )
            )
            if renewal and reply == {
                "status": "session_deferred",
                "rotation_id": row.pending_id,
            }:
                # Keep the original operation and any staged envelope. The next
                # heartbeat makes the same operation eligible for another check.
                row.retry_at = agent.last_seen
                row.save(update_fields=["retry_at"])
                return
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
                row.retry_at = None
                row.save()
                return
            row.save()


def confirm(row, agent, user):
    row.due = None
    row.retry_at = None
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
        admin = can_view_record(request, agent, admin=True)
        recovery = can_view_record(request, agent, admin=False)
        eligible = admin or recovery
        verified = eligible and overview_vault.verified(request)
        needs_approval = (
            eligible
            and not verified
            and not overview_vault.approved_operator(request.user)
        )
        managed = None
        if verified:
            try:
                managed = overview_vault.public_spki()
            except PermissionDenied:
                pass
        unlocked = verified and bool(managed)
        editable = _has_perm(request, "can_edit_agent")
        manager = unlocked and admin and admin_allowed(request.user, agent)
        row = ManagedRotation.objects.filter(
            agent=agent, kind="admin", client=agent.site.client_id
        ).first()
        info = WindowsOverview.objects.filter(agent=agent).first()
        records = (
            [
                {k: item[k] for k in ("drive", "volume", "id", "received") if k in item}
                for item in info.recovery_records
            ]
            if info
            and info.recovery_client == agent.site.client_id
            and recovery
            and unlocked
            else []
        )
        return Response(
            dict(
                ignore=bool(info and info.ignore_bitlocker),
                records=records,
                recorded=info.recovery_updated if records else None,
                report=info.report if info else {},
                reported=info.reported_at if info else None,
                editable=editable,
                # Old dashboards have one switch for both fields and both writes.
                operator=manager and recovery,
                can_view_admin=unlocked and admin,
                can_view_recovery=unlocked and recovery,
                can_initialize_admin=manager,
                can_add_recovery=unlocked and recovery and editable,
                operator_approval_required=needs_approval,
                relogin=eligible and not verified and not needs_approval,
                vault_unavailable=verified and not managed,
                managed=managed,
                state=row.phase if row else "unmanaged",
                due=rotation_deadline(row) if row else None,
                updated=row.last_confirmed if row else None,
            )
        )

    def post(self, request, agent_id):
        if not isinstance(request.data, dict):
            return Response(status=400)
        action = request.data.get("action")
        reading = action in ("reveal", "recovery")
        agent = None
        try:
            with transaction.atomic():
                agent = self.target(request, agent_id, True)
                if reading and "ignore" in request.data:
                    response = Response(status=400)
                else:
                    response = self._update(request, agent)
                if reading and response.status_code == 200:
                    # No release or rotation deadline can commit without its audit.
                    outcome = "released" if response.data else "no records"
                    self._audit_read(request, agent, agent_id, action, outcome)
        except (PermissionDenied, Http404):
            if reading:
                self._audit_read(request, agent, agent_id, action, "denied")
            raise
        except Exception:
            if reading:
                self._audit_read(request, agent, agent_id, action, "failed")
            raise
        # Conflicts can roll back a newly created rotation or a pending change.
        # Write the refusal after that rollback so it remains in the audit log.
        if reading and response.status_code != 200:
            self._audit_read(request, agent, agent_id, action, "unavailable")
        return response

    @staticmethod
    def _audit_read(request, agent, agent_id, action, outcome):
        # Use canonical identity only. Never log request or response bodies,
        # recipient material, recovery IDs, exception text or supplied path data.
        if agent is None:
            agent = (
                Agent.objects.filter(agent_id=agent_id, plat="windows")
                .only("hostname", "agent_id")
                .first()
            )
        field = "Local admin password" if action == "reveal" else "BitLocker recovery"
        AuditLog.objects.create(
            username=request.user.username,
            agent=agent.hostname if agent else None,
            agent_id=agent.agent_id if agent else None,
            action=AuditActionType.VIEW,
            object_type=AuditObjType.AGENT,
            message=f"Windows Overview - {field} request {outcome}.",
        )

    def _update(self, request, a):
        action = request.data.get("action")
        if action not in ("reveal", "recovery") and not _has_perm(
            request, "can_edit_agent"
        ):
            raise PermissionDenied()
        if type(request.data.get("ignore")) is bool:
            WindowsOverview.objects.update_or_create(
                agent=a, defaults={"ignore_bitlocker": request.data["ignore"]}
            )
            log(request.user, a, f"Ignore BitLocker status: {request.data['ignore']}")
            return Response(status=204)
        if action not in ("initialize", "reveal", "recovery", "escrow"):
            return Response(status=400)
        if not can_view_record(
            request, a, admin=action in ("initialize", "reveal")
        ) or not overview_vault.verified(request):
            raise PermissionDenied()
        if action == "initialize" and not admin_allowed(request.user, a):
            raise PermissionDenied()
        if action in ("recovery", "escrow"):
            if action == "recovery":
                info = (
                    WindowsOverview.objects.select_for_update().filter(agent=a).first()
                )
                if not info or not info.recovery_records:
                    return Response([])
                if info.recovery_client != a.site.client_id:
                    raise PermissionDenied()
                return Response(
                    overview_vault.for_session(
                        request, a, info.recovery_records, admin=False
                    )
                )
            info, _ = WindowsOverview.objects.select_for_update().get_or_create(agent=a)
            if (
                info.recovery_client is not None or info.recovery_records
            ) and info.recovery_client != a.site.client_id:
                raise PermissionDenied()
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
            if action == "initialize" and not row.active_id:
                overview_vault.public_spki()
                start(row, request.user)
                return Response(status=202)
            if action == "reveal" and row.active_id:
                due = expose(row, request.user)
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
