from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0056_agentupdatepolicy")]

    operations = [
        migrations.AddField(
            model_name="customfield",
            name="allow_agent_write",
            field=models.BooleanField(default=False),
        ),
    ]
