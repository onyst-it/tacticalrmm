import base64
import binascii
import hashlib
import json
import re

from django.db import transaction
from django.shortcuts import get_object_or_404
from knox.auth import TokenAuthentication as DashboardTokenAuthentication
from rest_framework import serializers
from rest_framework.authentication import TokenAuthentication
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from agents.cortendesk import CortenDeskConfig
from agents.models import Agent
from logs.models import AuditLog
from tacticalrmm.constants import (
    AGENT_DEFER,
    AgentPlat,
    AuditActionType,
    AuditObjType,
    GoArch,
)

from .models import CortenDeskDeployment, CortenDeskDeploymentResult, Policy

DEPLOYMENT_ID = 1
RUSTDESK_VERSION = "1.5.5"
# From the RustDesk release asset and its original Windows x64 payload files.
RUSTDESK_MSI_SHA256 = "ce62a2b8a9071c295eb7a8661854005caeca502a27d99fee377ebc5e775efa8b"
RUSTDESK_EXE_SHA256 = "de5471920c1073f590bfb8f598e47f96973251040c732eb3b0e882ba1d494bd8"
RUSTDESK_DLL_SHA256 = "0cd52912d9a428044627a2f74cfb8fe7e7d0ba05d48f1296428442f2f4dcf05e"
NETWORK_DEFAULTS = {"id_port": 21116, "relay_port": 21117, "use_websocket": False}
STATES = (
    "compliant",
    "installer_download_failed",
    "installer_failed",
    "restart_required",
    "client_unverified",
    "configuration_failed",
)


class DeploymentSettings(serializers.Serializer):
    enabled = serializers.BooleanField()
    origin = serializers.CharField(max_length=200)
    client_api_origin = serializers.CharField(max_length=200)
    id_host = serializers.CharField(max_length=253)
    id_port = serializers.IntegerField(min_value=1, max_value=65535)
    relay_host = serializers.CharField(max_length=253)
    relay_port = serializers.IntegerField(min_value=1, max_value=65535)
    use_websocket = serializers.BooleanField(required=False, default=False)
    public_key = serializers.CharField(max_length=128)
    policy_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Policy.objects.all()
    )

    @staticmethod
    def _origin(value):
        try:
            return CortenDeskConfig.https_origin(value)
        except ValueError:
            raise serializers.ValidationError(
                "Enter an HTTPS origin without a path."
            ) from None

    def validate_origin(self, value):
        return self._origin(value)

    def validate_client_api_origin(self, value):
        return self._origin(value)

    @staticmethod
    def _host(value):
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        name = value.rstrip(".").lower()
        if not re.fullmatch(rf"{label}(?:\.{label})+", name):
            raise serializers.ValidationError("Enter a fully qualified hostname.")
        return name

    def validate_id_host(self, value):
        return self._host(value)

    def validate_relay_host(self, value):
        return self._host(value)

    def validate_public_key(self, value):
        try:
            if len(base64.b64decode(value, validate=True)) == 32:
                return value
        except (binascii.Error, ValueError):
            pass
        raise serializers.ValidationError(
            "Enter the RustDesk server public key in Base64."
        )


def deployment_config(network):
    if not network:
        return {}
    use_websocket = network.get("use_websocket", False)
    id_server = network["id_host"]
    relay_server = network["relay_host"]
    if not use_websocket:
        id_server += f":{network['id_port']}"
        relay_server += f":{network['relay_port']}"
    return {
        "origin": network["origin"],
        "client_api_origin": network["client_api_origin"],
        "id_server": id_server,
        "relay_server": relay_server,
        "use_websocket": use_websocket,
        "public_key": network["public_key"],
        "client_sha256": RUSTDESK_EXE_SHA256,
        "client_library_sha256": RUSTDESK_DLL_SHA256,
    }


def dashboard_network():
    deployment = CortenDeskDeployment.objects.filter(pk=DEPLOYMENT_ID).first()
    return deployment_config(deployment.network) if deployment else {}


def policy_payload(deployment, policy_ids):
    network = deployment_config(deployment.network)
    payload = {
        "version": RUSTDESK_VERSION,
        "msi_sha256": RUSTDESK_MSI_SHA256,
        **network,
    }
    data = json.dumps([payload, sorted(policy_ids)], sort_keys=True).encode()
    return {**payload, "revision": hashlib.sha256(data).hexdigest()}


class ManageCortenDeskDeployment(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return (
            not user.block_dashboard_login
            and not user.is_installer_user
            and user.agent_id is None
            and (user.is_superuser or (user.role and user.role.is_superuser))
        )


class CortenDeskDeploymentSettings(APIView):
    authentication_classes = (DashboardTokenAuthentication,)
    permission_classes = (IsAuthenticated, ManageCortenDeskDeployment)

    def get(self, request):
        deployment = CortenDeskDeployment.objects.filter(pk=DEPLOYMENT_ID).first()
        return Response(self.snapshot(deployment))

    def put(self, request):
        data = DeploymentSettings(data=request.data)
        data.is_valid(raise_exception=True)
        network = dict(data.validated_data)
        policies = network.pop("policy_ids")
        enabled = network.pop("enabled")
        with transaction.atomic():
            (
                deployment,
                _,
            ) = CortenDeskDeployment.objects.select_for_update().get_or_create(
                pk=DEPLOYMENT_ID
            )
            before = self.policy_data(deployment)
            deployment.enabled = enabled
            deployment.network = network
            deployment.save(update_fields=["enabled", "network"])
            deployment.policies.set(policies)
            after = self.policy_data(deployment)
            if before != after:
                AuditLog.objects.create(
                    username=request.user.username,
                    object_type=AuditObjType.CORE,
                    action=AuditActionType.MODIFY,
                    message="Updated the CortenDesk deployment policy.",
                    before_value=before,
                    after_value=after,
                )
        return Response(self.snapshot(deployment))

    @staticmethod
    def policy_data(deployment):
        return {
            **NETWORK_DEFAULTS,
            **(deployment.network if deployment else {}),
            "enabled": deployment.enabled if deployment else False,
            "policy_ids": (
                list(deployment.policies.order_by("pk").values_list("pk", flat=True))
                if deployment
                else []
            ),
        }

    def snapshot(self, deployment):
        data = self.policy_data(deployment)
        reports = []
        if deployment and deployment.enabled and data["policy_ids"]:
            revision = policy_payload(deployment, data["policy_ids"])["revision"]
            reports = list(
                CortenDeskDeploymentResult.objects.filter(revision=revision)
                .order_by("-reported_at")
                .values("agent_id", "agent__hostname", "state", "reported_at")[:100]
            )
        return {
            **data,
            "stock_version": RUSTDESK_VERSION,
            "policy_options": list(
                Policy.objects.order_by("name").values("id", "name", "active")
            ),
            "reports": reports,
        }


class CortenDeskAgentPolicy(APIView):
    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    @staticmethod
    def target(request):
        return get_object_or_404(
            Agent.objects.defer(*AGENT_DEFER).select_related("site__client", "policy"),
            user=request.user,
            plat=AgentPlat.WINDOWS,
            goarch=GoArch.AMD64,
        )

    @staticmethod
    def assignment(agent):
        deployment = CortenDeskDeployment.objects.filter(
            pk=DEPLOYMENT_ID, enabled=True
        ).first()
        if deployment is None:
            return None
        assigned = set(deployment.policies.values_list("pk", flat=True))
        if not assigned or not deployment.network:
            return None
        if any(
            policy and policy.active and policy.pk in assigned
            for policy in agent.get_agent_policies().values()
        ):
            return policy_payload(deployment, assigned)

    def get(self, request):
        desired = self.assignment(self.target(request))
        if desired is None:
            return Response(status=204)
        return Response(desired)

    def post(self, request):
        agent = self.target(request)
        desired = self.assignment(agent)
        if desired is None:
            return Response(status=204)
        data = request.data
        if (
            not isinstance(data, dict)
            or data.get("revision") != desired["revision"]
            or data.get("state") not in STATES
        ):
            return Response(status=400)
        CortenDeskDeploymentResult.objects.update_or_create(
            agent=agent,
            defaults={"revision": desired["revision"], "state": data["state"]},
        )
        return Response(status=204)
