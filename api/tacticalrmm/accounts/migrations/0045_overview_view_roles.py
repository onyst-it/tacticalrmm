from django.db import migrations, models


def add_view_roles(apps, schema_editor):
    roles = apps.get_model("accounts", "Role").objects.using(
        schema_editor.connection.alias
    )
    for name, permission in (
        ("View Local Admin Password", "can_view_local_admin_password"),
        ("View BitLocker Recovery Keys", "can_view_bitlocker_recovery_keys"),
    ):
        # A matching user-defined role may already have members. Never promote it.
        if not roles.filter(name__iexact=name).exists():
            roles.create(
                name=name,
                can_list_agents=True,
                can_list_clients=True,
                can_list_sites=True,
                **{permission: True},
            )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0044_copy_mesh_permission_to_file_browser")]

    operations = [
        migrations.AddField(
            model_name="role",
            name="can_view_local_admin_password",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="role",
            name="can_view_bitlocker_recovery_keys",
            field=models.BooleanField(default=False),
        ),
        # Preserve any later role edits and assignments on schema rollback.
        migrations.RunPython(add_view_roles, reverse_code=migrations.RunPython.noop),
    ]
