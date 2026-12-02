from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("agents", "0064_filetransfersession_extract")]

    operations = [
        migrations.AddField(
            model_name="agent",
            name="battery_status",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
    ]
