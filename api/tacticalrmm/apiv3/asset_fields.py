"""Write-only requests from the enrolled agent. No caller-supplied agent ID."""

import json
import math
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from django.db import transaction
from django.db.models.functions import Lower
from django.utils import timezone
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from agents.models import Agent, AgentCustomField, ManagedRotation, WindowsOverview
from agents.rotation import admin_allowed, locally_enabled, log
from automation.models import AutomationGroup
from core.field_access import protected_field
from core.models import CustomField
from tacticalrmm.constants import CustomFieldType as Kind

from .escrow_records import sync_records


class WriteRate(UserRateThrottle):
    scope = "agent_field_write"
    rate = "60/min"


class Conflict(APIException):
    status_code = 409
    default_detail = "Review the enrollment, field definition or inventory."


def invalid():
    # Never echo input or values from a protected record in an API error.
    raise ValidationError("Invalid field, type, option or batch.")


def check_text(value):
    if not isinstance(value, str) or "\x00" in value or len(value) > 16384:
        invalid()
    try:
        value.encode("utf-8")
    except UnicodeError:
        invalid()
    return value


def convert(field, value):
    if value is None:
        if field.required:
            invalid()
        return {Kind.CHECKBOX: False, Kind.MULTIPLE: []}.get(field.type, "")
    if field.type == Kind.CHECKBOX:
        if type(value) is bool:
            return value
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
        invalid()
    if field.type == Kind.MULTIPLE:
        if (
            not isinstance(value, list)
            or len(value) > 128
            or (field.required and not value)
        ):
            invalid()
        if any(check_text(item) not in (field.options or []) for item in value):
            invalid()
        return list(dict.fromkeys(value))
    if field.type == Kind.NUMBER and type(value) in (float, int):
        value = str(value)
    value = check_text(value)
    if not value.strip() and field.required:
        invalid()
    if value == "" or field.type == Kind.TEXT:
        return value
    if field.type == Kind.SINGLE and value in (field.options or []):
        return value
    if field.type == Kind.DATETIME and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?", value
    ):
        try:
            datetime.fromisoformat(value)
        except ValueError:
            invalid()
        return value
    if (
        field.type == Kind.NUMBER
        and re.fullmatch(r"-?(?:\d+|\d*\.\d+)(?:[eE][+-]?\d+)?", value)
        and math.isfinite(float(value))
    ):
        return value
    invalid()


def batch(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        invalid()
    result = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {"name", "value"}:
            invalid()
        name = check_text(item["name"]).strip().lower()
        if not name or len(name) > 100 or name in result:
            invalid()
        if protected_field(name):
            raise PermissionDenied()
        result[name] = item["value"]
    return result


def custom(agent, rows):
    definitions = list(
        CustomField.objects.select_for_update()
        .filter(model="agent")
        .annotate(key=Lower("name"))
        .filter(key__in=rows)
        .order_by("pk")
    )
    if len(definitions) != len(rows) or {f.key for f in definitions} != rows.keys():
        raise Conflict()
    if any(not f.allow_agent_write or protected_field(f.name) for f in definitions):
        raise PermissionDenied()
    # An endpoint must not be able to select its own policy assignments.
    if AutomationGroup.objects.filter(
        enabled=True, rules__field__in=[f.pk for f in definitions]
    ).exists():
        raise PermissionDenied()
    changed = []
    for field in definitions:
        value = convert(field, rows[field.key])
        column = {Kind.CHECKBOX: "bool_value", Kind.MULTIPLE: "multiple_value"}.get(
            field.type, "string_value"
        )
        rec, created = AgentCustomField.objects.select_for_update().get_or_create(
            agent=agent, field=field, defaults={column: value}
        )
        if not created and getattr(rec, column) == value:
            continue
        if not created:
            setattr(rec, column, value)
            rec.save(update_fields=[column])
        changed.append(str(field.pk))
    return changed


METADATA = {
    "tag": "tag",
    "description": "tag",
    "warranty expiration date": "warranty_expiration",
    "warranty_expiration": "warranty_expiration",
    "leased": "leased",
    "lease term months": "lease_term_months",
    "lease_term_months": "lease_term_months",
    "lease end date": "lease_end_date",
    "lease_end_date": "lease_end_date",
}


def metadata(agent, rows):
    from agents.views import GetUpdateDeleteAgent

    if not rows.keys() <= METADATA.keys():
        raise PermissionDenied()
    data = {METADATA[k]: v for k, v in rows.items()}
    if len(data) != len(rows):
        invalid()
    if "tag" in data:
        if AutomationGroup.objects.filter(enabled=True, rules__has_key="tag").exists():
            raise PermissionDenied()
        if data["tag"] is not None:
            check_text(data["tag"])
    if "leased" in data and type(data["leased"]) is not bool:
        invalid()
    if data.get("leased") is False and (
        data.get("lease_end_date") is not None
        or data.get("lease_term_months") is not None
    ):
        invalid()
    form = GetUpdateDeleteAgent.InputSerializer(instance=agent, data=data, partial=True)
    if not form.is_valid():
        invalid()
    # The dashboard serializer also normalizes shell configuration. Never copy it.
    updates = {
        key: value
        for key, value in form.validated_data.items()
        if key
        in {
            "description",
            "warranty_expiration",
            "leased",
            "lease_term_months",
            "lease_end_date",
        }
        and getattr(agent, key) != value
    }
    if updates:
        Agent.objects.filter(pk=agent.pk).update(**updates)
    return list(updates)


def recovery(agent, user, records):
    if not isinstance(records, list) or not 1 <= len(records) <= 64:
        invalid()
    info = (
        WindowsOverview.objects.select_for_update()
        .filter(agent=agent, reported_at__gte=timezone.now() - timedelta(hours=2))
        .first()
    )
    if not info:
        raise Conflict()
    before = len(info.recovery_records)
    status = sync_records(agent, user, info, info.report, records)
    if status in ("not_approved", "client_changed"):
        raise PermissionDenied()
    if status != "received":
        # Raising here also rolls back any audit record from a mixed batch.
        raise Conflict()
    count = len(info.recovery_records) - before
    if count:
        info.report["escrow_status"] = status
        info.save(
            update_fields=[
                "recovery_client",
                "recovery_records",
                "recovery_updated",
                "report",
            ]
        )
    return Response({"status": "updated" if count else "unchanged", "count": count})


def request_rotation(agent, user):
    # A request can only wake the existing managed workflow. It cannot choose
    # a password, establish a new owner, enroll a device or confirm a change.
    row = (
        ManagedRotation.objects.select_for_update()
        .filter(agent=agent, client=agent.site.client_id, kind="admin")
        .first()
    )
    if (
        not row
        or not row.active_id
        or not row.operator
        or not row.operator.is_active
        or not admin_allowed(row.operator, agent)
    ):
        raise PermissionDenied()
    try:
        config = json.loads(
            Path(os.environ["TRMM_MANAGED_ADMIN_FILE"]).read_text(encoding="utf-8")
        )
        permitted = (
            config.get("script_rotation_agents", {}).get(agent.agent_id)
            == agent.site.client_id
        )
    except (KeyError, AttributeError, OSError, ValueError, TypeError):
        permitted = False
    if not permitted:
        raise PermissionDenied()
    if not locally_enabled(row):
        raise Conflict()
    if row.phase != "idle" or row.due:
        return Response({"status": "pending", "count": 0}, status=202)
    now = timezone.now()
    if row.last_confirmed and row.last_confirmed > now - timedelta(hours=24):
        raise Conflict()
    row.due = now
    row.save(update_fields=["due"])
    log(user, agent, "Agent requested a managed local administrator rotation.")
    return Response({"status": "queued", "count": 1}, status=202)


class AssetFields(APIView):
    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)
    parser_classes = (JSONParser,)
    throttle_classes = (WriteRate,)

    @transaction.atomic
    def post(self, request):
        if not request.user.agent_id or request.user.is_installer_user:
            raise PermissionDenied()
        agent = (
            Agent.objects.select_for_update(of=("self", "site"))
            .select_related("site")
            .filter(pk=request.user.agent_id, plat="windows")
            .first()
        )
        if not agent:
            raise PermissionDenied()
        if len(request.body) > 131072:
            invalid()
        body = request.data
        if not isinstance(body, dict):
            invalid()
        action = body.get("operation")
        if action == "rotate_admin" and set(body) == {"operation"}:
            return request_rotation(agent, request.user)
        if action == "bitlocker" and set(body) == {"operation", "records"}:
            return recovery(agent, request.user, body["records"])
        if action not in ("custom", "metadata") or set(body) != {"operation", "fields"}:
            invalid()
        rows = batch(body["fields"])
        changes = custom(agent, rows) if action == "custom" else metadata(agent, rows)
        if changes:
            log(
                request.user,
                agent,
                f"Agent updated {action} fields {', '.join(changes)}.",
            )
        return Response(
            {"status": "updated" if changes else "unchanged", "count": len(changes)}
        )
