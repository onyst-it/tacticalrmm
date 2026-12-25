"""Additional task/check policies. No changes to global patch or alert ownership."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from knox.auth import TokenAuthentication
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from agents.models import Agent
from clients.models import Client, Site
from core.models import CustomField
from logs.models import AuditLog
from tacticalrmm.constants import AuditActionType, AuditObjType

from .cortendesk import ManageCortenDeskDeployment
from .models import AutomationGroup, Policy


def members(rules):
    # A deleted FK target must match nothing, never broaden the group.
    qs = Agent.objects.filter(
        block_policy_inheritance=False,
        site__block_policy_inheritance=False,
        site__client__block_policy_inheritance=False,
    )
    if not rules:
        return qs.none()
    for name, lookup in {
        "client": "site__client_id",
        "site": "site_id",
        "platform": "plat",
        "role": "monitoring_type",
        "hostname": "hostname__icontains",
        "tag": "description__iexact",
        "os": "operating_system__icontains",
        "agents": "pk__in",
    }.items():
        if name in rules:
            qs = qs.filter(**{lookup: rules[name]})
    if "field" in rules:
        value = rules["value"]
        match = {
            "custom_fields__field_id": rules["field"],
            "custom_fields__field__model": "agent",
            "custom_fields__field__hide_in_ui": False,
            "custom_fields__field__type": rules["kind"],
        }
        if rules["kind"] == "checkbox":
            match["custom_fields__bool_value"] = value == "true"
        elif rules["kind"] == "multiple":
            match["custom_fields__multiple_value__contains"] = [value]
        else:
            match["custom_fields__string_value__iexact"] = value
        qs = qs.filter(**match)
    return qs


def effective(agent):
    current = agent.get_agent_policies()
    if (
        agent.block_policy_inheritance
        or agent.site.block_policy_inheritance
        or agent.client.block_policy_inheritance
    ):
        return current
    for group in (
        AutomationGroup.objects.filter(enabled=True)
        .prefetch_related(
            "policies__excluded_agents",
            "policies__excluded_sites",
            "policies__excluded_clients",
            "policies__autotasks",
            "policies__policychecks",
        )
        .order_by("pk")
    ):
        if members(group.rules).filter(pk=agent.pk).exists():
            for policy in sorted(group.policies.all(), key=lambda p: p.pk):
                if policy.active and not policy.is_agent_excluded(agent):
                    current[f"group_{policy.pk}"] = policy
    return current


def fields():
    return CustomField.objects.filter(model="agent", hide_in_ui=False).exclude(
        name__iregex=r"password|credential|secret|token|bitlocker.*key|admin.*pw"
    )


class Criteria(serializers.Serializer):
    all_agents = serializers.BooleanField(required=False)
    client = serializers.IntegerField(min_value=1, required=False)
    site = serializers.IntegerField(min_value=1, required=False)
    agents = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        required=False,
        max_length=5000,
    )
    role = serializers.ChoiceField(["workstation", "server"], required=False)
    platform = serializers.ChoiceField(["windows", "linux", "darwin"], required=False)
    os = serializers.CharField(required=False, max_length=100)
    hostname = serializers.CharField(required=False, max_length=100)
    tag = serializers.CharField(required=False, max_length=255)
    field = serializers.IntegerField(min_value=1, required=False)
    value = serializers.CharField(required=False, max_length=255)
    kind = serializers.CharField(required=False)

    def validate(self, attrs):
        if (
            set(self.initial_data if hasattr(self, "initial_data") else {})
            - self.fields.keys()
        ):
            raise serializers.ValidationError("Unknown rule.")
        attrs.pop("kind", None)
        if "field" in attrs:
            field = fields().filter(pk=attrs["field"]).first()
            if not field or not attrs.get("value"):
                raise serializers.ValidationError("Select a visible field and value.")
            attrs["kind"] = field.type
            if field.type == "checkbox":
                attrs["value"] = attrs["value"].lower()
                if attrs["value"] not in ("true", "false"):
                    raise serializers.ValidationError("Use true or false.")
        elif "value" in attrs:
            raise serializers.ValidationError("Select a custom field.")
        if not attrs or (
            "all_agents" in attrs and (len(attrs) != 1 or not attrs["all_agents"])
        ):
            raise serializers.ValidationError(
                "Specify criteria or explicitly select all endpoints."
            )
        return attrs


class GroupForm(serializers.ModelSerializer):
    rules = Criteria()
    policies = serializers.PrimaryKeyRelatedField(
        queryset=Policy.objects.all(), many=True, allow_empty=False
    )
    enabled = serializers.BooleanField(required=True)

    class Meta:
        model = AutomationGroup
        fields = ("id", "name", "rules", "policies", "enabled", "updated")

    def validate_rules(self, rules):
        if set(self.initial_data["rules"]) - Criteria().fields.keys():
            raise serializers.ValidationError("Unrecognized criteria.")
        return rules


def audit(user, message):
    AuditLog.objects.create(
        username=user.username,
        object_type=AuditObjType.POLICY,
        action=AuditActionType.MODIFY,
        message=message,
    )


class Groups(APIView):
    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated, ManageCortenDeskDeployment)

    def get(self, request):
        return Response(
            dict(
                groups=GroupForm(
                    AutomationGroup.objects.all().order_by("name"), many=True
                ).data,
                clients=Client.objects.values("id", "name"),
                sites=Site.objects.values("id", "name", "client_id"),
                agents=Agent.objects.values("id", "hostname", "site_id").order_by(
                    "hostname"
                ),
                policies=Policy.objects.values("id", "name", "active"),
                fields=fields().values("id", "name", "type"),
            )
        )

    @transaction.atomic
    def post(self, request):
        existing = None
        if request.data.get("id"):
            existing = get_object_or_404(
                AutomationGroup.objects.select_for_update(), pk=request.data["id"]
            )
            if request.data.get("updated") != GroupForm(existing).data["updated"]:
                return Response(
                    {"detail": "Group changed. Reopen it before editing."}, status=409
                )
        form = GroupForm(existing, data=request.data)
        form.is_valid(raise_exception=True)
        matches = members(form.validated_data["rules"])
        if request.data.get("preview") is True:
            return Response(
                dict(
                    count=matches.count(),
                    sample=list(
                        matches.order_by("hostname").values_list("hostname", flat=True)[
                            :30
                        ]
                    ),
                )
            )
        group = form.save()
        audit(
            request.user,
            f"Saved automation group {group.pk} ({group.name}), enabled={group.enabled}, policies={list(group.policies.values_list('pk', flat=True))}",
        )
        return Response(GroupForm(group).data)

    @transaction.atomic
    def delete(self, request):
        group = get_object_or_404(
            AutomationGroup.objects.select_for_update(), pk=request.data.get("id")
        )
        if (
            group.enabled
            or request.data.get("updated") != GroupForm(group).data["updated"]
        ):
            return Response(
                {"detail": "Disable and refresh this group before deletion."},
                status=409,
            )
        audit(request.user, f"Removed automation group {group.pk} ({group.name}).")
        group.delete()
        return Response(status=204)
