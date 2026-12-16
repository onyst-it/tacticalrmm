import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("agents", "0065_agent_battery_status")]

    operations = [
        migrations.AddField(
            model_name="agent",
            name="warranty_expiration",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="agent",
            name="leased",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="agent",
            name="lease_term_months",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="agent",
            name="lease_end_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="AssetActivity",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("occurred_at", models.DateTimeField()),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("installed", "Installed"),
                            ("uninstalled", "Uninstalled"),
                        ],
                        max_length=16,
                    ),
                ),
                ("title", models.CharField(max_length=255)),
                ("version", models.CharField(blank=True, max_length=100)),
                (
                    "agent",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="agents.agent"
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["agent", "-id"], name="asset_activity_agent_latest"
                    ),
                ],
            },
        ),
    ]
