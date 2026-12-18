from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0055_mesh_inventory")]

    operations = [
        migrations.CreateModel(
            name="AgentUpdatePolicy",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("revision", models.PositiveIntegerField(default=0)),
                ("groups", models.JSONField(default=list)),
                ("history", models.JSONField(default=list)),
            ],
        ),
    ]
