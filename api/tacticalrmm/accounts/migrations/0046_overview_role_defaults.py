from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("accounts", "0045_overview_view_roles")]

    # Django 4.2 removes the temporary AddField defaults. Keep deny-by-default
    # inserts working for the prior application during upgrade or code rollback.
    operations = [
        migrations.RunSQL(
            """
            ALTER TABLE accounts_role
              ALTER COLUMN can_view_local_admin_password SET DEFAULT FALSE,
              ALTER COLUMN can_view_bitlocker_recovery_keys SET DEFAULT FALSE
            """,
            reverse_sql="""
            ALTER TABLE accounts_role
              ALTER COLUMN can_view_local_admin_password DROP DEFAULT,
              ALTER COLUMN can_view_bitlocker_recovery_keys DROP DEFAULT
            """,
        ),
    ]
