from agents.models import Agent, AssetActivity
from django.db import transaction
from django.utils import timezone

from .models import InstalledSoftware


def _packages(snapshot):
    if not isinstance(snapshot, list):
        return None
    packages = set()
    for item in snapshot:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            return None
        name = item["name"].strip()
        if name:
            version = str(item.get("version") or "").strip()
            packages.add((name, version))
    return packages


@transaction.atomic
def record_software_inventory(agent, software):
    # Serialize automatic reports and manual refreshes for this asset.
    Agent.objects.select_for_update().only("pk").get(pk=agent.pk)
    previous = InstalledSoftware.objects.filter(agent=agent).order_by("pk").first()
    current = _packages(software)
    if current is None:
        return False
    if previous is None:
        InstalledSoftware.objects.create(agent=agent, software=software)
        return True

    baseline = _packages(previous.software)
    if baseline is not None:
        observed_at = timezone.now()
        changes = (
            (AssetActivity.Kind.INSTALLED, current - baseline),
            (AssetActivity.Kind.UNINSTALLED, baseline - current),
        )
        AssetActivity.objects.bulk_create(
            [
                AssetActivity(
                    agent=agent,
                    occurred_at=observed_at,
                    kind=kind,
                    title=name[:255],
                    version=version[:100],
                )
                for kind, packages in changes
                for name, version in sorted(packages)
            ],
            batch_size=500,
        )
    if previous.software != software:
        previous.software = software
        previous.save(update_fields=["software"])
    return True
