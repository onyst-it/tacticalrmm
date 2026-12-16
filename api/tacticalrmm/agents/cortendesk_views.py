import asyncio
import secrets
from urllib.parse import urlencode

from cryptography.fernet import InvalidToken
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.views.decorators.debug import sensitive_variables
from knox.auth import TokenAuthentication
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from automation.cortendesk import dashboard_network
from logs.models import AuditLog
from tacticalrmm.constants import (
    AGENT_STATUS_ONLINE,
    AgentPlat,
    AuditActionType,
    AuditObjType,
)
from tacticalrmm.permissions import _has_perm

from .cortendesk import AddressBook, CortenDeskConfig, CortenDeskError, RUSTDESK_ID
from .models import Agent, CortenDeskLink


class CortenDeskPermission(BasePermission):
    def has_permission(self, request, view):
        return (
            not request.user.is_installer_user
            and request.user.agent_id is None
            and not request.user.block_dashboard_login
            and _has_perm(request, "can_list_agents")
            and _has_perm(request, "can_use_mesh")
        )


def _audit(request, agent, action, message):
    AuditLog.objects.create(
        username=request.user.username,
        agent=agent.hostname,
        agent_id=agent.agent_id,
        object_type=AuditObjType.AGENT,
        action=action,
        message=message,
    )


class CortenDeskView(APIView):
    # Accept the dashboard's Knox token only. Generic TRMM API keys and agent
    # tokens have no access to this integration.
    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated, CortenDeskPermission)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def target(self, request, agent_id):
        return get_object_or_404(
            Agent.objects.filter_by_role(request.user).select_related("site"),
            agent_id=agent_id,
        )

    def config(self):
        try:
            return CortenDeskConfig.load(dashboard_network()), None
        except CortenDeskError as exc:
            return None, Response({"detail": str(exc)}, status=503)

    @staticmethod
    def scope(config, agent):
        if config is None or agent.plat != AgentPlat.WINDOWS:
            return None
        if agent.agent_id not in config.pilot_agent_ids:
            return None
        book = config.client_books.get(agent.site.client_id)
        if book is not None:
            return (config.origin, agent.site.client_id, book)

    @staticmethod
    def matches(link, scope):
        return (link.origin, link.client_id, link.book_id) == scope


class CortenDeskStatus(CortenDeskView):
    def get(self, request, agent_id):
        agent = self.target(request, agent_id)
        config, error = self.config()
        if error is not None:
            return error
        scope = self.scope(config, agent)
        if not scope:
            return Response({"enabled": False})
        link = CortenDeskLink.objects.filter(agent=agent).first()
        result = {
            "enabled": True,
            "operator": request.user.pk in config.operator_ids,
            "online": agent.status == AGENT_STATUS_ONLINE,
            "state": "unlinked",
        }
        if link is None:
            return Response(result)
        if not self.matches(link, scope):
            return Response({**result, "state": "scope_changed"})
        state = "linked"
        if link.pending_password:
            state = "sync_pending" if link.endpoint_applied else "apply_pending"
        elif link.password:
            state = "ready"
        return Response(
            {
                **result,
                "state": state,
                "allow_cli_password_rotation": config.allow_cli_password_rotation,
                "rustdesk_id": link.rustdesk_id,
                "desktop_url": f"rustdesk://connection/new/{link.rustdesk_id}",
                "web_url": f"{config.origin}/webclient?{urlencode({'id': link.rustdesk_id})}",
            }
        )


class CortenDeskAction(CortenDeskView):
    @sensitive_variables()
    def post(self, request, agent_id):
        agent = self.target(request, agent_id)
        config, error = self.config()
        if error is not None:
            return error
        scope = self.scope(config, agent)
        if not scope or request.user.pk not in config.operator_ids:
            return Response(status=403)
        if not isinstance(request.data, dict):
            return Response({"detail": "A CortenDesk action is required."}, status=400)
        operation = request.data.get("action")
        if operation not in ("link", "rotate", "retry", "reveal"):
            return Response({"detail": "Unknown CortenDesk action."}, status=400)
        try:
            if operation == "link":
                rustdesk_id = request.data.get("rustdesk_id")
                if not isinstance(rustdesk_id, str) or not RUSTDESK_ID.fullmatch(
                    rustdesk_id
                ):
                    return Response(
                        {"detail": "Enter the device ID from CortenDesk."}, status=400
                    )
                self.link(request, agent, config, scope, rustdesk_id)
            elif operation == "reveal":
                return self.reveal(request, agent, config, scope)
            else:
                self.rotate(request, agent, config, scope, retry=operation == "retry")
        except CortenDeskError as exc:
            return Response({"detail": str(exc)}, status=409)
        except InvalidToken:
            return Response(
                {"detail": "The CortenDesk vault could not decrypt this record."},
                status=503,
            )
        return Response(status=204)

    @sensitive_variables()
    def rpc(self, agent, config, expected_id="", password=""):
        if agent.status != AGENT_STATUS_ONLINE:
            raise CortenDeskError("The Windows agent must be online.")
        if password and not config.allow_cli_password_rotation:
            raise CortenDeskError("Stock CLI password rotation is disabled.")
        data = {
            "func": "cortendesk_password" if password else "cortendesk_probe",
            "payload": {
                "sha256": config.client_sha256,
                "library_sha256": config.client_library_sha256,
                "id_server": config.id_server,
                "relay_server": config.relay_server,
                "api_server": config.client_api_origin,
                "public_key": config.public_key,
                "use_websocket": "true" if config.use_websocket else "false",
                "expected_id": expected_id,
            },
        }
        if password:
            data["payload"].update(
                password=password, allow_cli_password_rotation="true"
            )
        result = asyncio.run(agent.nats_cmd(data, timeout=16))
        if not isinstance(result, dict):
            raise CortenDeskError(
                "The CortenDesk-capable Windows agent did not acknowledge the request."
            )
        if result.get("status") == "configuration_mismatch":
            raise CortenDeskError(
                "RustDesk configuration differs from the approved CortenDesk settings."
            )
        if result.get("status") == "client_unverified":
            raise CortenDeskError(
                "The installed RustDesk executable does not match the approved build."
            )
        if result.get("status") == "rotation_disabled":
            raise CortenDeskError("Stock CLI password rotation is disabled.")
        if result.get("status") == "apply_unconfirmed":
            raise CortenDeskError("RustDesk did not acknowledge the password change.")
        rustdesk_id = result.get("id")
        if (
            result.get("status") != "ok"
            or not isinstance(rustdesk_id, str)
            or not RUSTDESK_ID.fullmatch(rustdesk_id)
            or (expected_id and expected_id != rustdesk_id)
        ):
            raise CortenDeskError(
                "The Windows agent did not verify the RustDesk ID and requested action."
            )
        return rustdesk_id

    def link(self, request, agent, config, scope, rustdesk_id):
        self.rpc(agent, config, expected_id=rustdesk_id)
        try:
            with transaction.atomic():
                self.lock_agent(request, agent, config, scope)
                link, _ = CortenDeskLink.objects.get_or_create(
                    agent=agent,
                    defaults={
                        "rustdesk_id": rustdesk_id,
                        "origin": scope[0],
                        "client_id": scope[1],
                        "book_id": scope[2],
                    },
                )
                if not self.matches(link, scope) or link.rustdesk_id != rustdesk_id:
                    raise CortenDeskError(
                        "The existing device link requires administrator review."
                    )
                _audit(
                    request,
                    agent,
                    AuditActionType.MODIFY,
                    "Verified the CortenDesk device link.",
                )
        except IntegrityError:
            raise CortenDeskError(
                "This RustDesk ID is already linked to an asset."
            ) from None

    def lock_agent(self, request, agent, config, scope):
        target = get_object_or_404(
            Agent.objects.filter_by_role(request.user)
            .select_related("site")
            .select_for_update(),
            pk=agent.pk,
        )
        if self.scope(config, target) != scope:
            raise CortenDeskError(
                "The asset moved outside its approved CortenDesk scope."
            )
        return target

    def lock_link(self, request, agent, config, scope):
        target = self.lock_agent(request, agent, config, scope)
        link = CortenDeskLink.objects.select_for_update().filter(agent=target).first()
        if link is None or not self.matches(link, scope):
            raise CortenDeskError("Verify the CortenDesk link for this asset first.")
        return target, link

    @sensitive_variables()
    def reveal(self, request, agent, config, scope):
        with transaction.atomic():
            _, link = self.lock_link(request, agent, config, scope)
            if not link.password or link.pending_password:
                raise CortenDeskError(
                    "A synchronized RustDesk password is unavailable."
                )
            password = config.vault.decrypt(bytes(link.password)).decode("ascii")
            _audit(
                request,
                agent,
                AuditActionType.VIEW,
                "Viewed the RustDesk unattended password.",
            )
        return Response({"password": password})

    @sensitive_variables()
    def rotate(self, request, agent, config, scope, *, retry):
        if not retry and not config.allow_cli_password_rotation:
            raise CortenDeskError("Stock CLI password rotation is disabled.")
        book = AddressBook(config, scope[2])
        with transaction.atomic():
            target, link = self.lock_link(request, agent, config, scope)
            if not retry:
                if link.pending_password:
                    raise CortenDeskError("Retry the pending RustDesk rotation first.")
                book.check_shared()
                self.rpc(target, config, expected_id=link.rustdesk_id)
                link.pending_password = config.vault.encrypt(
                    secrets.token_urlsafe(24).encode("ascii")
                )
                link.save(update_fields=["pending_password"])
            else:
                if not link.pending_password:
                    raise CortenDeskError("There is no pending RustDesk rotation.")
                if not link.endpoint_applied and not config.allow_cli_password_rotation:
                    raise CortenDeskError("Stock CLI password rotation is disabled.")
                book.check_shared()
            pending = bytes(link.pending_password)
            _audit(
                request,
                agent,
                AuditActionType.MODIFY,
                (
                    "Requested RustDesk password rotation."
                    if not retry
                    else "Retried RustDesk password rotation."
                ),
            )

        # Commit the candidate before sending it. A timeout or a worker crash
        # leaves the same encrypted candidate available for a safe retry.
        password = config.vault.decrypt(pending).decode("ascii")
        with transaction.atomic():
            target, link = self.lock_link(request, agent, config, scope)
            if bytes(link.pending_password) != pending:
                return
            if not link.endpoint_applied:
                self.rpc(
                    target, config, expected_id=link.rustdesk_id, password=password
                )
                link.endpoint_applied = True
                link.save(update_fields=["endpoint_applied"])

        with transaction.atomic():
            target, link = self.lock_link(request, agent, config, scope)
            if bytes(link.pending_password) != pending:
                return
            book.sync_password(link.rustdesk_id, target.hostname, password)
            link.password = pending
            link.pending_password = b""
            link.endpoint_applied = False
            link.save(
                update_fields=["password", "pending_password", "endpoint_applied"]
            )
            _audit(
                request,
                agent,
                AuditActionType.MODIFY,
                "Synchronized the RustDesk unattended password.",
            )
