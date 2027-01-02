from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0057_customfield_allow_agent_write")]

    operations = [
        migrations.AddField(
            model_name="agentupdatepolicy",
            name="catalog_sync",
            field=models.JSONField(null=True, blank=True),
        ),
    ]
