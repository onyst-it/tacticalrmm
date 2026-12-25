"""Wake the policy worker from committed agent check-ins, including direct NATS SQL."""

import logging
import re
import threading
import time

import psycopg
from django.conf import settings
from django.db import connection

logger = logging.getLogger(__name__)
CHANNEL = "trmm_agent_update_checkin"
_listener = None


def open_listener():
    # Dedicated, autocommit connection. Never use the request or worker pool.
    params = connection.get_connection_params()
    params.update(
        autocommit=True,
        connect_timeout=8,
        application_name=CHANNEL,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=3,
    )
    conn = psycopg.connect(**params)
    try:
        conn.execute("LISTEN trmm_agent_update_checkin")
    except Exception:
        conn.close()
        raise
    return conn


def enqueue_checkin(message):
    from agents.tasks import reconcile_agent_checkin

    match = re.fullmatch(r"([1-9][0-9]{0,9}):(online|version)", message)
    if match and int(match[1]) <= 2147483647:
        # Never trust a notification as authorization or as an installed version.
        reconcile_agent_checkin.apply_async(args=(int(match[1]), match[2]), expires=180)
        if match[2] == "online":
            from automation.tasks import process_due

            process_due.apply_async(args=(int(match[1]),), expires=55)


def listen():
    delay = 1
    while True:
        try:
            with open_listener() as conn:
                logger.info("Agent update check-in listener ready")
                delay = 1
                for event in conn.notifies():
                    enqueue_checkin(event.payload)
        except Exception as exc:
            logger.warning(
                "Agent update listener retry in %ss (%s)", delay, type(exc).__name__
            )
        time.sleep(delay)
        delay = min(60, delay * 2)


def start_listener(**kwargs):
    global _listener
    if not getattr(settings, "ONYST_AGENT_UPDATE_POLICY_FILE", None) or getattr(
        settings, "TRMM_DISABLE_AGENT_AUTO_UPDATE_TASK", False
    ):
        return
    if _listener is None or not _listener.is_alive():
        _listener = threading.Thread(
            target=listen, name="trmm-checkin-listener", daemon=True
        )
        _listener.start()
