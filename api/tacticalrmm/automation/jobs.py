"""Durable one-off dispatch. Never retry an ambiguous execution."""

import asyncio
import base64
import hashlib
import json
from datetime import timedelta
from types import SimpleNamespace

from cryptography.fernet import Fernet
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from knox.auth import TokenAuthentication
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from agents.models import Agent, AgentHistory
from logs.models import AuditLog
from tacticalrmm.constants import (
    AGENT_STATUS_ONLINE,
    AgentHistoryType,
    AuditActionType,
    AuditObjType,
)
from tacticalrmm.permissions import _has_perm, _has_perm_on_agent

from .models import ScriptJob


class Options(serializers.Serializer):
    args = serializers.ListField(
        child=serializers.CharField(
            trim_whitespace=False, allow_blank=True, max_length=8192
        ),
        max_length=100,
        default=list,
    )
    env_vars = serializers.ListField(
        child=serializers.CharField(
            trim_whitespace=False, allow_blank=True, max_length=8192
        ),
        max_length=100,
        default=list,
    )
    timeout = serializers.IntegerField(min_value=1, max_value=3600, default=90)
    run_as_user = serializers.BooleanField(default=False)
    expires_hours = serializers.IntegerField(min_value=0, max_value=8760, default=168)
    preflight_retries = serializers.IntegerField(min_value=0, max_value=10, default=3)


def cipher():
    from django.utils.crypto import salted_hmac

    key = salted_hmac(
        "automation.job.options.v1",
        "private",
        secret=settings.SECRET_KEY,
        algorithm="sha256",
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def fingerprint(script):
    return hashlib.sha256(
        json.dumps(
            [
                script.shell,
                script.code,
                script.run_as_user,
                script.supported_platforms,
                script.hidden,
            ]
        ).encode()
    ).hexdigest()


def allowed(user, agent, bulk):
    request = SimpleNamespace(user=user)
    return (
        user.is_active
        and not user.is_installer_user
        and not user.block_dashboard_login
        and user.agent_id is None
        and _has_perm(request, "can_run_scripts")
        and (not bulk or _has_perm(request, "can_run_bulk"))
        and _has_perm_on_agent(user, agent.agent_id)
    )


def record(user, message):
    AuditLog.objects.create(
        username=user.username,
        object_type=AuditObjType.SCRIPT,
        action=AuditActionType.EXEC_SCRIPT,
        message=message,
    )


@transaction.atomic
def enqueue(request, targets, script, *, bulk):
    if (
        request.data.get("run_on_server")
        or request.data.get("custom_field")
        or request.data.get("save_to_agent_note")
    ):
        raise serializers.ValidationError(
            "Queued scripts support endpoint history output only."
        )
    opts = Options(data=request.data)
    opts.is_valid(raise_exception=True)
    data = opts.validated_data
    hours = data.pop("expires_hours")
    limit = data.pop("preflight_retries")
    now = timezone.now()
    version = fingerprint(script)
    jobs = []
    for a in Agent.objects.select_related("site").filter(pk__in=targets):
        if not allowed(request.user, a, bulk):
            raise PermissionDenied()
        if script.hidden or (
            script.supported_platforms and a.plat not in script.supported_platforms
        ):
            raise serializers.ValidationError(
                "Check script visibility and target platforms."
            )
        jobs.append(
            ScriptJob(
                agent=a,
                operator=request.user,
                script=script,
                site=a.site_id,
                client=a.site.client_id,
                bulk=bulk,
                options=cipher().encrypt(json.dumps(data).encode()),
                fingerprint=version,
                next_try=now,
                expires=now + timedelta(hours=hours) if hours else None,
                retry_limit=limit,
            )
        )
    if not jobs:
        raise serializers.ValidationError("No eligible endpoints.")
    ScriptJob.objects.bulk_create(jobs)
    record(
        request.user,
        f"Queued script #{script.pk} for {len(jobs)} endpoint(s). Job IDs: {[job.pk for job in jobs]}",
    )
    return Response(
        f"Queued {len(jobs)} script(s). See Automation Manager → Script queue."
    )


class Jobs(APIView):
    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if not _has_perm(request, "can_run_scripts"):
            raise PermissionDenied()
        jobs = ScriptJob.objects.filter(
            operator=request.user, agent__in=Agent.objects.filter_by_role(request.user)
        )
        if request.query_params.get("waiting") == "1":
            jobs = jobs.filter(state="waiting")
        return Response(
            list(
                jobs.order_by("-pk").values(
                    "id",
                    "agent__hostname",
                    "script__name",
                    "state",
                    "created",
                    "expires",
                    "attempts",
                    "history_id",
                )[:500]
            )
        )

    def delete(self, request):
        count = ScriptJob.objects.filter(
            pk=request.data["id"], operator=request.user, state="waiting"
        ).update(state="cancelled", options=b"")
        if count:
            record(request.user, f"Cancelled script job #{request.data['id']}.")
        return Response(status=204 if count else 409)


def finish(job, state):
    job.state = state
    job.options = b""
    job.save(update_fields=["state", "options", "history", "dispatched", "attempts"])


def dispatch(pk):
    with transaction.atomic():
        job = (
            ScriptJob.objects.select_for_update(of=("self",), skip_locked=True)
            .select_related("agent__site", "script", "operator__role")
            .filter(pk=pk, state="waiting", next_try__lte=timezone.now())
            .first()
        )
        if not job:
            return
        now = timezone.now()
        if job.expires and job.expires <= now:
            return finish(job, "expired")
        agent = job.agent
        if agent.status != AGENT_STATUS_ONLINE:
            return
        if (
            not allowed(job.operator, agent, job.bulk)
            or job.site != agent.site_id
            or job.client != agent.site.client_id
            or fingerprint(job.script) != job.fingerprint
        ):
            return finish(job, "scope or script changed")
        if asyncio.run(agent.nats_cmd({"func": "ping"}, timeout=3)) != "pong":
            job.attempts += 1
            if job.attempts > job.retry_limit:
                return finish(job, "unreachable")
            job.next_try = now + timedelta(minutes=min(30, 2**job.attempts))
            job.save(update_fields=["attempts", "next_try"])
            return
        options = json.loads(cipher().decrypt(bytes(job.options)))
        if job.expires and job.expires <= timezone.now():
            return finish(job, "expired")
        job.history = AgentHistory.objects.create(
            agent=agent,
            type=AgentHistoryType.SCRIPT_RUN,
            script=job.script,
            username=job.operator.username,
        )
        job.dispatched = timezone.now()
        finish(job, "sent, unconfirmed")
        record(
            job.operator,
            f"Dispatching queued script #{job.script_id}, job #{job.pk}, history #{job.history_id}.",
        )
    # Claim and history are durable before any mutating RPC. A lost acknowledgement
    # is not a reason to re-run a potentially non-idempotent script.
    agent.run_script(
        scriptpk=job.script_id,
        full=True,
        wait=False,
        history_pk=job.history_id,
        approved_script=job.script,
        **options,
    )


def sweep(agent_pk=None):
    now = timezone.now()
    waiting = ScriptJob.objects.filter(state="waiting")
    waiting.filter(expires__lte=now).update(state="expired", options=b"")
    sent = ScriptJob.objects.filter(
        state="sent, unconfirmed", history__script_results__isnull=False
    )
    sent.update(state="result received")
    qs = waiting.filter(next_try__lte=now, agent__last_seen__isnull=False)
    if agent_pk:
        qs = qs.filter(agent_id=agent_pk)
    from .tasks import send_job

    for pk in qs.order_by("next_try", "pk").values_list("pk", flat=True):
        send_job.apply_async(args=(pk,), expires=55)
