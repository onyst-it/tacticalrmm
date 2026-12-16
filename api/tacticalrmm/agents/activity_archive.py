import asyncio
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from alerts.models import Alert
from django.utils import timezone as djangotime
from django.utils.dateparse import parse_datetime
from tacticalrmm.constants import CheckType
from winupdate.models import WinUpdate

from .models import AssetActivity

ACTIVITY_RETENTION_DAYS = 365
EVENT_LOGS = ("Application", "System")
GO_EVENT_TIME = re.compile(
    r"^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d(?:\.\d+)?) ([+-]\d{4})(?: |$)"
)


def event_time(value, agent_timezone):
    if not isinstance(value, str):
        return None
    try:
        go_time = GO_EVENT_TIME.match(value)
        if go_time:
            date, clock, offset = go_time.groups()
            parsed = datetime.fromisoformat(f"{date}T{clock}{offset}")
        else:
            parsed = parse_datetime(value)
            if parsed is None:
                parsed = datetime.strptime(value, "%a %b %d %H:%M:%S %Y")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=ZoneInfo(agent_timezone))
        return parsed.astimezone(timezone.utc)
    except (ValueError, ZoneInfoNotFoundError):
        return None


async def read_endpoint_errors(agent, days=1):
    return await asyncio.gather(
        *(
            agent.nats_cmd(
                {
                    "func": "eventlog",
                    "timeout": 20,
                    "payload": {"logname": name, "days": str(days)},
                },
                timeout=22,
            )
            for name in EVENT_LOGS
        ),
        return_exceptions=True,
    )


def normalize_endpoint_errors(name, batch, agent_timezone):
    occurrences = Counter()
    for entry in batch:
        if not isinstance(entry, dict) or str(
            entry.get("eventType", "")
        ).upper() not in {"ERROR", "CRITICAL"}:
            continue
        occurred_at = event_time(entry.get("time"), agent_timezone)
        if occurred_at is None:
            continue
        title = str(entry.get("source") or name)[:255]
        version = str(entry.get("eventID") or "")[:32]
        message = str(entry.get("message") or "")
        # Legacy RPC UIDs are assigned anew for every response.
        identity = json.dumps(
            (name, occurred_at.isoformat(), title, version, message),
            ensure_ascii=True,
        )
        occurrences[identity] += 1
        digest = hashlib.sha256(
            f"{identity}:{occurrences[identity]}".encode()
        ).hexdigest()
        yield {
            "source_key": f"event:{digest}",
            "kind": AssetActivity.Kind.ERROR,
            "occurred_at": occurred_at,
            "title": title,
            "version": version,
            "message": message[:480],
        }


def archive_endpoint_errors(agent, days=1):
    batches = asyncio.run(read_endpoint_errors(agent, days))
    minimum = djangotime.now() - timedelta(days=ACTIVITY_RETENTION_DAYS)
    zone = agent.timezone
    events = [
        AssetActivity(agent=agent, **record)
        for name, batch in zip(EVENT_LOGS, batches, strict=True)
        if isinstance(batch, list)
        for record in normalize_endpoint_errors(name, batch, zone)
        if record["occurred_at"] >= minimum
    ]
    AssetActivity.objects.bulk_create(events, ignore_conflicts=True, batch_size=500)
    return sum(isinstance(batch, list) for batch in batches)


def archive_disk_alert(alert):
    AssetActivity.objects.update_or_create(
        agent_id=alert.agent_id,
        source_key=f"disk:{alert.pk}",
        defaults={
            "kind": AssetActivity.Kind.DISK,
            "occurred_at": alert.alert_time,
            "title": "Disk space alert",
            "message": str(alert.message or "")[:480],
            "resolved": alert.resolved,
        },
    )


def archive_windows_update(update):
    AssetActivity.objects.update_or_create(
        agent_id=update.agent_id,
        source_key=f"update:{update.pk}",
        defaults={
            "kind": AssetActivity.Kind.UPDATE,
            "occurred_at": update.date_installed,
            "title": str(update.title or "Windows update")[:255],
            "version": str(update.kb or "")[:100],
        },
    )


def backfill_existing_activity():
    since = djangotime.now() - timedelta(days=ACTIVITY_RETENTION_DAYS)
    alerts = Alert.objects.filter(
        agent_id__isnull=False,
        assigned_check__check_type=CheckType.DISK_SPACE,
        alert_time__gte=since,
        hidden=False,
    )
    for alert in alerts.iterator(chunk_size=250):
        archive_disk_alert(alert)
    updates = WinUpdate.objects.filter(installed=True, date_installed__gte=since)
    for update in updates.iterator(chunk_size=250):
        archive_windows_update(update)
