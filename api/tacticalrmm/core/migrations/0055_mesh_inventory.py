from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("agents", "0064_filetransfersession_extract"),
        ("clients", "0001_initial"),
        ("core", "0054_coresettings_file_browser_mode"),
    ]

    operations = [
        migrations.CreateModel(
            name="MeshInventoryGroup",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("mesh_group_id", models.CharField(max_length=140, unique=True)),
                (
                    "client",
                    models.OneToOneField(
                        null=True, on_delete=django.db.models.deletion.SET_NULL, to="clients.client"
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="MeshInventoryNode",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("mesh_node_id", models.CharField(max_length=140, unique=True)),
                (
                    "agent",
                    models.OneToOneField(
                        null=True, on_delete=django.db.models.deletion.SET_NULL, to="agents.agent"
                    ),
                ),
            ],
        ),
    ]
