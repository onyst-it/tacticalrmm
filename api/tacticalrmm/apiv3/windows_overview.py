from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.authentication import TokenAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from agents.models import Agent, WindowsOverview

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
        report["escrow_status"] = sync_records(
            agent, request.user, info, report, request.data.get("sealed_recovery")
        )
        info.report = report
        info.reported_at = timezone.now()
        info.save()
        return Response(status=204)
