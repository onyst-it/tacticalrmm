from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("agents", "0069_cortendesklink"), ("core", "0056_agentupdatepolicy")]

    operations = [
        migrations.RunSQL(
            sql="""
                SET LOCAL lock_timeout = '3s';
                CREATE FUNCTION trmm_agent_update_checkin() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    PERFORM pg_notify(
                        'trmm_agent_update_checkin',
                        NEW.id::text || CASE WHEN NEW.version IS DISTINCT FROM OLD.version
                            THEN ':version' ELSE ':online' END
                    );
                    RETURN NULL;
                END;
                $$;
                CREATE TRIGGER trmm_agent_update_checkin
                AFTER UPDATE OF last_seen, plat, goarch ON agents_agent
                FOR EACH ROW WHEN (
                    NEW.last_seen IS NOT NULL AND (
                        OLD.last_seen IS NULL
                        OR NEW.last_seen >= OLD.last_seen + make_interval(mins => GREATEST(1, NEW.offline_time))
                        OR NEW.version IS DISTINCT FROM OLD.version
                        OR NEW.goarch IS DISTINCT FROM OLD.goarch
                        OR NEW.plat IS DISTINCT FROM OLD.plat
                    )
                ) EXECUTE FUNCTION trmm_agent_update_checkin();
            """,
            reverse_sql="""
                SET LOCAL lock_timeout = '3s';
                DROP TRIGGER IF EXISTS trmm_agent_update_checkin ON agents_agent;
                DROP FUNCTION IF EXISTS trmm_agent_update_checkin();
            """,
        ),
    ]
