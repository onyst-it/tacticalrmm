import asyncio
from datetime import timedelta

from alerts.models import Alert
from django.core import signing
from django.core.cache import cache
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import CursorPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.utils.urls import replace_query_param
from rest_framework.views import APIView
from tacticalrmm.constants import AGENT_STATUS_ONLINE, AgentPlat, CheckType
from tacticalrmm.permissions import _has_perm
from winupdate.models import WinUpdate

from .activity_archive import (
    ACTIVITY_RETENTION_DAYS,
    EVENT_LOGS,
    normalize_endpoint_errors,
    read_endpoint_errors as _read_events,
)
from .models import Agent, AssetActivity
from .permissions import AgentPerms, EvtLogPerms


class LiveStatus(APIView):
    permission_classes = (IsAuthenticated,)

    class Input(serializers.Serializer):
        agent_ids = serializers.ListField(
            child=serializers.CharField(max_length=200),
            max_length=100,
        )

    def post(self, request):
        if not _has_perm(request, "can_list_agents"):
            raise PermissionDenied()
        data = self.Input(data=request.data)
        data.is_valid(raise_exception=True)
        agents = (
            Agent.objects.filter_by_role(request.user)
            .filter(agent_id__in=data.validated_data["agent_ids"])
            .only(
                "agent_id",
                "last_seen",
                "offline_time",
                "overdue_time",
                "battery_status",
            )
        )
        return Response(
            [
                {
                    "agent_id": agent.agent_id,
                    "status": agent.status,
                    "last_seen": agent.last_seen,
                    "battery_status": agent.battery_status,
                }
                for agent in agents
            ]
        )


class AssetActivityPagination(CursorPagination):
    ordering = "-id"
    page_size = 25


class Activity(APIView):
    permission_classes = (IsAuthenticated, AgentPerms)

    def get(self, request, agent_id):
        agent = get_object_or_404(
            Agent.objects.filter_by_role(request.user).only("pk"),
            agent_id=agent_id,
        )
        if "days" in request.query_params:
            return _activity_archive(request, agent)
        pager = AssetActivityPagination()
        software = AssetActivity.objects.filter(
            agent=agent,
            kind__in=(AssetActivity.Kind.INSTALLED, AssetActivity.Kind.UNINSTALLED),
        )
        if not _has_perm(request, "can_list_software"):
            software = software.none()
        events = software.values("id", "kind", "occurred_at", "title", "version")
        response = pager.get_paginated_response(
            pager.paginate_queryset(events, request)
        )
        if not request.query_params.get("cursor"):
            response.data["observations"] = _recent_observations(request, agent)
        return response


class ArchiveQuery(serializers.Serializer):
    days = serializers.IntegerField(min_value=1, max_value=ACTIVITY_RETENTION_DAYS)
    kind = serializers.ChoiceField(
        choices=["all", *AssetActivity.Kind.values], default="all"
    )
    cursor = serializers.CharField(required=False, max_length=512)


def _activity_archive(request, agent):
    query = ArchiveQuery(data=request.query_params)
    query.is_valid(raise_exception=True)
    days = query.validated_data["days"]
    kind = query.validated_data["kind"]
    salt = f"asset-activity:{agent.pk}:{days}:{kind}"
    scope = {
        AssetActivity.Kind.INSTALLED: "can_list_software",
        AssetActivity.Kind.UNINSTALLED: "can_list_software",
        AssetActivity.Kind.ERROR: "can_view_eventlogs",
        AssetActivity.Kind.DISK: "can_list_alerts",
        AssetActivity.Kind.UPDATE: "can_manage_winupdates",
    }
    allowed = [
        category
        for category, permission in scope.items()
        if (kind == "all" or kind == category) and _has_perm(request, permission)
    ]
    cutoff = timezone.now() - timedelta(days=days)
    events = AssetActivity.objects.filter(agent=agent, kind__in=allowed)
    if cursor := query.validated_data.get("cursor"):
        try:
            cutoff_text, timestamp, pk = signing.loads(cursor, salt=salt)
            cutoff = parse_datetime(cutoff_text)
            date = parse_datetime(timestamp)
        except signing.BadSignature as exc:
            raise ValidationError({"cursor": "Invalid activity cursor."}) from exc
        events = events.filter(
            Q(occurred_at__lt=date) | Q(occurred_at=date, id__lt=pk)
        )

    page_size = AssetActivityPagination.page_size
    rows = list(
        events.filter(occurred_at__gte=cutoff)
        .order_by("-occurred_at", "-id")
        .values("id", "kind", "occurred_at", "title", "version", "message", "resolved")[
            : page_size + 1
        ]
    )
    next_url = None
    if len(rows) > page_size:
        rows.pop()
        last = rows[-1]
        token = signing.dumps(
            (cutoff.isoformat(), last["occurred_at"].isoformat(), last["id"]),
            salt=salt,
        )
        next_url = replace_query_param(request.build_absolute_uri(), "cursor", token)
    return Response({"results": rows, "next": next_url})


def _recent_observations(request, agent):
    events = []
    if _has_perm(request, "can_list_alerts"):
        alerts = (
            Alert.objects.filter(
                agent=agent,
                hidden=False,
                alert_time__isnull=False,
                assigned_check__check_type=CheckType.DISK_SPACE,
            )
            .order_by("-alert_time", "-pk")
            .values("id", "alert_time", "message", "resolved")[:25]
        )
        for alert in alerts:
            events.append(
                {
                    "id": f"disk:{alert['id']}",
                    "kind": "disk",
                    "occurred_at": alert["alert_time"],
                    "title": "Disk space alert",
                    "message": str(alert["message"] or "")[:480],
                    "resolved": alert["resolved"],
                }
            )
    if _has_perm(request, "can_manage_winupdates"):
        updates = (
            WinUpdate.objects.filter(
                agent=agent, installed=True, date_installed__isnull=False
            )
            .order_by("-date_installed", "-pk")
            .values("id", "title", "kb", "date_installed")[:25]
        )
        for update in updates:
            events.append(
                {
                    "id": f"update:{update['id']}",
                    "kind": "update",
                    "occurred_at": update["date_installed"],
                    "title": str(update["title"] or "Windows update")[:255],
                    "version": str(update["kb"] or "")[:100],
                }
            )
    return events


class EndpointErrors(APIView):
    permission_classes = (IsAuthenticated, AgentPerms, EvtLogPerms)

    def get(self, request, agent_id):
        agent = get_object_or_404(
            Agent.objects.filter_by_role(request.user).select_related("site__client"),
            agent_id=agent_id,
        )
        if agent.plat != AgentPlat.WINDOWS:
            return Response({"events": [], "state": "unsupported"})

        cache_key = f"asset-endpoint-errors:v2:{agent.pk}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)
        if agent.status != AGENT_STATUS_ONLINE:
            return Response({"events": [], "state": "offline"})
        if not cache.add(f"{cache_key}:fetch", True, timeout=28):
            return Response({"events": [], "state": "collecting"})

        events = []
        missing = 0
        agent_timezone = agent.timezone
        for name, batch in zip(
            EVENT_LOGS, asyncio.run(_read_events(agent)), strict=True
        ):
            if not isinstance(batch, list):
                missing += 1
                continue
            for event in normalize_endpoint_errors(name, batch, agent_timezone):
                event["id"] = event.pop("source_key")
                events.append(event)
        events.sort(key=lambda item: item["occurred_at"], reverse=True)
        response = {
            "events": events[:50],
            "state": "unavailable"
            if missing == 2
            else "partial"
            if missing
            else "ready",
        }
        cache.set(cache_key, response, timeout=30 if missing else 120)
        return Response(response)
