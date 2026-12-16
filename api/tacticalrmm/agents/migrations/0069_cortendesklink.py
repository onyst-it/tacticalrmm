from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("agents", "0068_asset_activity_archive")]

    operations = [
        migrations.CreateModel(
            name="CortenDeskLink",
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
                ("rustdesk_id", models.CharField(max_length=32, unique=True)),
                ("origin", models.URLField()),
                ("client_id", models.PositiveIntegerField()),
                ("book_id", models.PositiveIntegerField()),
                ("password", models.BinaryField(default=bytes, editable=False)),
                ("pending_password", models.BinaryField(default=bytes, editable=False)),
                ("endpoint_applied", models.BooleanField(default=False)),
                (
                    "agent",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, to="agents.agent"
                    ),
                ),
            ],
        ),
    ]
