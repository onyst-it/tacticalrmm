import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from alerts.models import Alert
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.pagination import CursorPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from tacticalrmm.constants import AGENT_STATUS_ONLINE, AgentPlat, CheckType
from tacticalrmm.permissions import _has_perm
from winupdate.models import WinUpdate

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
        pager = AssetActivityPagination()
        software = AssetActivity.objects.filter(agent=agent)
        if not _has_perm(request, "can_list_software"):
            software = software.none()
        events = software.values("id", "kind", "occurred_at", "title", "version")
        response = pager.get_paginated_response(
            pager.paginate_queryset(events, request)
        )
        if not request.query_params.get("cursor"):
            response.data["observations"] = _recent_observations(request, agent)
        return response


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


def _event_time(value, agent_timezone):
    if not isinstance(value, str):
        return None
    try:
        parsed = parse_datetime(value)
        if parsed is None:
            parsed = datetime.strptime(value, "%a %b %d %H:%M:%S %Y")
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=ZoneInfo(agent_timezone))
        return parsed
    except (ValueError, ZoneInfoNotFoundError):
        return None


async def _read_events(agent):
    return await asyncio.gather(
        *(
            agent.nats_cmd(
                {
                    "func": "eventlog",
                    "timeout": 15,
                    "payload": {"logname": name, "days": "1"},
                },
                timeout=17,
            )
            for name in ("Application", "System")
        ),
        return_exceptions=True,
    )


class EndpointErrors(APIView):
    permission_classes = (IsAuthenticated, AgentPerms, EvtLogPerms)

    def get(self, request, agent_id):
        agent = get_object_or_404(
            Agent.objects.filter_by_role(request.user).select_related("site__client"),
            agent_id=agent_id,
        )
        if agent.plat != AgentPlat.WINDOWS:
            return Response({"events": [], "state": "unsupported"})

        cache_key = f"asset-endpoint-errors:v1:{agent.pk}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)
        if agent.status != AGENT_STATUS_ONLINE:
            return Response({"events": [], "state": "offline"})
        if not cache.add(f"{cache_key}:fetch", True, timeout=20):
            return Response({"events": [], "state": "collecting"})

        events = []
        missing = 0
        agent_timezone = agent.timezone
        for name, batch in zip(
            ("Application", "System"), asyncio.run(_read_events(agent))
        ):
            if not isinstance(batch, list):
                missing += 1
                continue
            batch_errors = (
                entry
                for entry in batch
                if isinstance(entry, dict)
                and str(entry.get("eventType", "")).upper() in {"ERROR", "CRITICAL"}
            )
            for entry in sorted(
                batch_errors,
                key=lambda item: str(item.get("record") or "").zfill(24),
                reverse=True,
            )[:50]:
                events.append(
                    {
                        "id": f"{name}:{str(entry.get('record'))[:32]}",
                        "kind": "error",
                        "occurred_at": _event_time(entry.get("time"), agent_timezone),
                        "reported_time": str(entry.get("time") or "")[:100],
                        "title": str(entry.get("source") or name)[:255],
                        "version": str(entry.get("eventID") or "")[:32],
                        "message": str(entry.get("message") or "")[:480],
                    }
                )
        events.sort(
            key=lambda item: (
                item["occurred_at"].timestamp() if item["occurred_at"] else 0
            ),
            reverse=True,
        )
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
