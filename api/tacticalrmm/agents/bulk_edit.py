from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from clients.models import Site
from core.tasks import sync_mesh_perms_task
from tacticalrmm.permissions import _has_perm

from .models import Agent


class BulkAssetEdit(APIView):
    permission_classes = [IsAuthenticated]

    class InputSerializer(serializers.Serializer):
        agent_ids = serializers.ListField(
            child=serializers.CharField(max_length=200), allow_empty=False
        )
        site = serializers.IntegerField(min_value=1, required=False)
        overdue_text_alert = serializers.BooleanField(required=False)
        overdue_email_alert = serializers.BooleanField(required=False)
        overdue_dashboard_alert = serializers.BooleanField(required=False)

        def validate(self, attrs):
            if set(attrs) == {"agent_ids"}:
                raise serializers.ValidationError("Choose at least one change.")
            return attrs

    @transaction.atomic
    def patch(self, request):
        user = request.user
        if (
            user.is_installer_user
            or user.agent_id
            or not _has_perm(request, "can_edit_agent")
        ):
            raise PermissionDenied()

        serializer = self.InputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        changes = dict(serializer.validated_data)
        agent_ids = set(changes.pop("agent_ids"))
        site_id = changes.pop("site", None)
        destination = None
        if site_id is not None:
            destination = Site.objects.filter_by_role(user).filter(pk=site_id).first()
            if destination is None:
                raise PermissionDenied("The destination site is unavailable.")

        agents = list(
            Agent.objects.filter_by_role(user)
            .filter(agent_id__in=agent_ids)
            .order_by("pk")
            .select_for_update(of=("self",))
        )
        if len(agents) != len(agent_ids):
            raise PermissionDenied("At least one selected asset is unavailable.")

        updated = 0
        moved = False
        for agent in agents:
            fields = {
                field: value
                for field, value in changes.items()
                if getattr(agent, field) != value
            }
            if destination is not None and destination.pk != agent.site_id:
                moved = True
                # The normal save also recalculates the inherited alert template.
                fields["site"] = destination
            if fields:
                for field, value in fields.items():
                    setattr(agent, field, value)
                if "site" in fields:
                    agent.save()
                else:
                    agent.save(update_fields=fields.keys())
                updated += 1

        if moved:
            transaction.on_commit(sync_mesh_perms_task.delay, robust=True)
        return Response({"updated": updated})
