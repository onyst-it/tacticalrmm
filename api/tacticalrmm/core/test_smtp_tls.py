from unittest.mock import patch

import pytest

from core.models import CoreSettings


@pytest.mark.parametrize(
    "host, port, implicit",
    [
        ("mail.smtp2go.com", 443, True),
        ("MAIL.SMTP2GO.COM.", 443, True),
        ("mail.smtp2go.com.example.org", 443, False),
        ("mail.smtp2go.com", 587, False),
        ("smtp.example.org", 465, True),
    ],
)
def test_smtp_transport(host, port, implicit):
    config = CoreSettings(smtp_host=host, smtp_port=port, smtp_requires_auth=True)
    with patch("core.models.smtplib.SMTP_SSL") as tls, patch(
        "core.models.smtplib.SMTP"
    ) as plain:
        _, ok = config.send_mail(
            "Test", "Body", override_recipients=["test@example.org"], test=True
        )
    assert ok
    if implicit:
        plain.assert_not_called()
        tls.assert_called_once()
        assert tls.call_args.kwargs["context"].check_hostname
        server = tls.return_value
        server.starttls.assert_not_called()
    else:
        tls.assert_not_called()
        plain.assert_called_once()
        server = plain.return_value
        server.starttls.assert_called_once()
    server.login.assert_called_once()
    server.send_message.assert_called_once()
