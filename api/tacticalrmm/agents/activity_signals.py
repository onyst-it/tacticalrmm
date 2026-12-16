from alerts.models import Alert
from django.db.models.signals import post_save
from django.dispatch import receiver
from tacticalrmm.constants import CheckType
from winupdate.models import WinUpdate

from .activity_archive import archive_disk_alert, archive_windows_update


@receiver(post_save, sender=Alert)
def save_disk_alert(sender, instance, raw, update_fields, **kwargs):
    if raw or instance.hidden or not instance.agent_id or not instance.alert_time:
        return
    if update_fields and not update_fields.intersection(
        {"hidden", "resolved", "message", "assigned_check", "assigned_check_id"}
    ):
        return
    if (
        instance.assigned_check_id
        and instance.assigned_check.check_type == CheckType.DISK_SPACE
    ):
        archive_disk_alert(instance)


@receiver(post_save, sender=WinUpdate)
def save_windows_update(sender, instance, raw, update_fields, **kwargs):
    if raw or not instance.installed or not instance.date_installed:
        return
    if update_fields and "date_installed" not in update_fields:
        return
    archive_windows_update(instance)
