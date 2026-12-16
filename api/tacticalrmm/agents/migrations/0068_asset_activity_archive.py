from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("agents", "0067_windows_user_context")]

    operations = [
        migrations.AlterField(
            model_name="assetactivity",
            name="kind",
            field=models.CharField(
                choices=[
                    ("installed", "Installed"),
                    ("uninstalled", "Uninstalled"),
                    ("error", "Endpoint error"),
                    ("disk", "Disk space alert"),
                    ("update", "Windows update"),
                ],
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="assetactivity",
            name="message",
            field=models.CharField(blank=True, default="", max_length=480),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="assetactivity",
            name="resolved",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="assetactivity",
            name="source_key",
            field=models.CharField(blank=True, max_length=80, null=True),
        ),
        migrations.AddIndex(
            model_name="assetactivity",
            index=models.Index(
                fields=["agent", "-occurred_at", "-id"],
                name="asset_activity_timeline",
            ),
        ),
        migrations.AddConstraint(
            model_name="assetactivity",
            constraint=models.UniqueConstraint(
                fields=("agent", "source_key"), name="asset_activity_source_unique"
            ),
        ),
    ]
