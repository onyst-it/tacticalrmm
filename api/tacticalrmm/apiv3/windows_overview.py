import hashlib
import re

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from agents import overview_vault, rotation
from agents.models import Agent, ManagedRotation, WindowsOverview

from .escrow_records import sync_records


class Volume(serializers.Serializer):
    DriveLetter = serializers.RegexField(r"^[A-Z]:$", allow_blank=True)
    VolumeID = serializers.RegexField(
        r"^[A-F0-9]{8}(-[A-F0-9]{4}){3}-[A-F0-9]{12}$", required=False
    )
    RecoveryProtectors = serializers.ListField(
        child=serializers.RegexField(r"^[A-F0-9]{8}(-[A-F0-9]{4}){3}-[A-F0-9]{12}$"),
        required=False,
        max_length=128,
    )
    ConversionStatus = serializers.IntegerField(
        min_value=0, max_value=5, required=False
    )
    ProtectionStatus = serializers.IntegerField(
        min_value=0, max_value=2, required=False
    )
    EncryptionMethod = serializers.IntegerField(
        min_value=0, max_value=4294967295, required=False
    )
    Protectors = serializers.ListField(
        child=serializers.RegexField(r"^[A-F0-9-]{36}$"), max_length=128, required=False
    )


class Member(serializers.Serializer):
    Account = serializers.CharField(max_length=512)
    Type = serializers.CharField(max_length=24)
    Source = serializers.CharField(max_length=255)


class Product(serializers.Serializer):
    Name = serializers.CharField(max_length=255)
    Version = serializers.CharField(max_length=120, allow_blank=True)


class Report(serializers.Serializer):
    admin_setup = serializers.ChoiceField(
        choices=(
            "request",
            "ready",
            "missing",
            "disabled",
            "unsupported",
            "review",
            "manual",
        ),
        required=False,
    )
    admin_binding = serializers.RegexField(r"^[0-9a-f]{64}\Z", required=False)
    admin_rotation_enabled = serializers.BooleanField(required=False)
    rustdesk_rotation_enabled = serializers.BooleanField(required=False)
    administrators = Member(many=True, required=False, max_length=2048)
    antivirus = Product(many=True, required=False, max_length=64)
    release = serializers.CharField(max_length=100, required=False)
    power_plan = serializers.CharField(max_length=256, required=False)
    license = serializers.IntegerField(min_value=0, max_value=6, required=False)
    tpm_present = serializers.BooleanField(required=False)
    tpm_ready = serializers.BooleanField(required=False)
    tpm_version = serializers.RegexField(r"^[0-9a-zA-Z., ]{1,64}$", required=False)
    volumes = Volume(many=True, required=False, max_length=1024)
    collected = serializers.DateTimeField()


def admin_offer(agent, report):
    """Only the authenticated agent's own row participates in enrollment."""
    binding = report.pop("admin_binding", None)
    state = report.get("admin_setup")
    if not state or state == "manual":
        return None
    report["admin_rotation_enabled"] = False
    if state not in ("request", "ready"):
        return None
    report["admin_setup"] = "waiting"
    if not re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){3}", agent.version) or tuple(
        map(int, agent.version.split("."))
    ) < (2, 12, 0, 16):
        return None
    row = (
        ManagedRotation.objects.select_for_update()
        .filter(agent=agent, kind="admin")
        .first()
    )
    if row and row.client != agent.site.client_id:
        report["admin_setup"] = "review"
        return None
    manager = rotation.enrollment_manager(agent)
    if not manager:
        report["admin_setup"] = "policy"
        return None
    try:
        recipient = overview_vault.public_spki()
    except PermissionDenied:
        report["admin_setup"] = "vault"
        return None
    client = agent.site.client_id
    if state == "request":
        return dict(agent=agent.agent_id, client=client, recipient=recipient)
    expected = hashlib.sha256(
        f"admin-v1:{agent.agent_id}:{client}:{recipient}".encode()
    ).hexdigest()
    if binding != expected:
        report["admin_setup"] = "review"
        return None
    report.update(
        admin_rotation_enabled=True,
        admin_setup="ready",
        admin_managed_client=client,
        admin_binding=expected,
    )
    return manager


class WindowsReport(APIView):
    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        agent = get_object_or_404(
            Agent.objects.select_for_update(of=("self", "site")).select_related("site"),
            user=request.user,
            plat="windows",
        )
        form = Report(data=request.data)
        form.is_valid(raise_exception=True)
        info, _ = WindowsOverview.objects.select_for_update().get_or_create(agent=agent)
        report = dict(form.data)
        offer = admin_offer(agent, report)
        if isinstance(offer, dict):
            # The service resubmits the inventory with its decision. Keep the
            # last confirmed snapshot until then and ingest sealed records once.
            return Response(offer, headers={"Cache-Control": "private, no-store"})
        report["escrow_status"] = sync_records(
            agent, request.user, info, report, request.data.get("sealed_recovery")
        )
        # An on-demand inventory refresh cannot authorize or undo enrollment.
        if "admin_setup" not in report and info.report.get("admin_setup"):
            for field in (
                "admin_setup",
                "admin_rotation_enabled",
                "admin_binding",
                "admin_managed_client",
            ):
                if field in info.report:
                    report[field] = info.report[field]
        info.report = report
        info.reported_at = timezone.now()
        info.save()
        if offer is not None:
            row = rotation.locked(agent, "admin", offer)
            if (
                row.phase == "idle"
                and not row.active_id
                and not row.pending_id
                and not row.current_envelope
                and not row.staged
                and not row.due
                and not row.last_confirmed
            ):
                rotation.start(row, offer)
        return Response(status=204)
