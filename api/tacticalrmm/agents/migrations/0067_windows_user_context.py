from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("agents", "0066_asset_activity_and_lease")]

    operations = [
        migrations.AddField(
            model_name="agent",
            name="windows_user_context",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
    ]
