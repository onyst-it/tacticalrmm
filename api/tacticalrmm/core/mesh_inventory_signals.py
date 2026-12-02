import logging

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

logger = logging.getLogger(__name__)
FIELDS = {
    "clients.client": ("name",),
    "clients.site": ("client_id",),
    "agents.agent": ("hostname", "description", "site_id", "mesh_node_id"),
}
TARGETS = {
    "clients.client": "client_id",
    "clients.site": "site_id",
    "agents.agent": "agent_pk",
}


@receiver(pre_save, sender="clients.Client")
@receiver(pre_save, sender="clients.Site")
@receiver(pre_save, sender="agents.Agent")
def track_inventory_change(sender, instance, raw, using, update_fields, **kwargs):
    if raw or not getattr(settings, "MESH_INVENTORY_SYNC", False):
        return
    fields = FIELDS[sender._meta.label_lower]
    if update_fields is not None and not any(
        field in update_fields or field.removesuffix("_id") in update_fields
        for field in fields
    ):
        instance._mesh_inventory_changed = False
        return
    previous = (
        sender._base_manager.using(using).filter(pk=instance.pk).values(*fields).first()
        if instance.pk
        else None
    )
    instance._mesh_inventory_changed = previous is None or any(
        previous[field] != getattr(instance, field) for field in fields
    )


@receiver(post_save, sender="clients.Client")
@receiver(post_save, sender="clients.Site")
@receiver(post_save, sender="agents.Agent")
def queue_inventory_change(sender, instance, raw, using, **kwargs):
    if raw or not getattr(settings, "MESH_INVENTORY_SYNC", False):
        return
    if not getattr(instance, "_mesh_inventory_changed", False):
        return
    target = {TARGETS[sender._meta.label_lower]: instance.pk}

    def publish():
        from core.tasks import sync_mesh_inventory_task

        try:
            sync_mesh_inventory_task.apply_async(kwargs=target, retry=False)
        except Exception:
            logger.warning("MeshCentral inventory event will be retried by the sweep")

    transaction.on_commit(publish, using=using)
