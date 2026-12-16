from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("agents", "0069_cortendesklink"),
        ("automation", "0009_auto_20210917_1954"),
    ]

    operations = [
        migrations.CreateModel(
            name="CortenDeskDeployment",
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
                ("enabled", models.BooleanField(default=False)),
                ("network", models.JSONField(default=dict)),
                (
                    "policies",
                    models.ManyToManyField(blank=True, to="automation.policy"),
                ),
            ],
        ),
        migrations.CreateModel(
            name="CortenDeskDeploymentResult",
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
                ("revision", models.CharField(max_length=64)),
                ("state", models.CharField(max_length=32)),
                ("reported_at", models.DateTimeField(auto_now=True)),
                (
                    "agent",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, to="agents.agent"
                    ),
                ),
            ],
        ),
    ]
