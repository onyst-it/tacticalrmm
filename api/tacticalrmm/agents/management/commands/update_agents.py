from django.core.management.base import BaseCommand

from agents.models import Agent
from agents.owned_updates import eligible_update_ids, owned_release
from agents.tasks import send_agent_update_task
from core.utils import get_core_settings, token_is_valid


class Command(BaseCommand):
    help = "Triggers an agent update task to run"

    def handle(self, *args, **kwargs):
        if not get_core_settings().agent_auto_update:
            return

        release = owned_release()
        if release is not None and release.get("pause_auto", True):
            return

        agents = Agent.objects.only("agent_id", "version", "plat", "goarch")
        if release and "catalog" in release:
            agents = agents.select_related("site").only(
                "agent_id", "version", "plat", "goarch", "site__client_id"
            )
        agent_ids = eligible_update_ids(agents, release)
        if agent_ids:
            token = token_is_valid()[0] if release is None else ""
            extra = (
                {"policy_revision": release["revision"]}
                if release and "catalog" in release
                else {}
            )
            send_agent_update_task.delay(
                agent_ids=agent_ids, token=token, force=False, **extra
            )
