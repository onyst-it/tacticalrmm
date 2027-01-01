import base64
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from knox.models import AuthToken
from rest_framework.exceptions import PermissionDenied

from accounts.models import User
from agents import overview_vault as vault


def test_session_is_bound_to_token_and_factor(monkeypatch, settings, tmp_path):
    monkeypatch.setattr(User, "is_sso_user", False)
    settings.DEBUG = False
    settings.DEMO = False
    settings.CACHES = {
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    }
    policy = tmp_path / "operators"
    policy.write_text(json.dumps({"operators": [1]}))
    monkeypatch.setenv("TRMM_MANAGED_ADMIN_FILE", str(policy))
    user = User(pk=1, totp_key="synthetic", is_active=True)
    session = AuthToken(user=user, digest="one")
    request = SimpleNamespace(user=user, auth=session)
    assert not vault.verified(request)
    vault.mark_login(user, session)
    assert vault.verified(request)
    request.auth = AuthToken(user=user, digest="two")
    assert not vault.verified(request)
    request.auth = session
    user.totp_key = "replaced"
    assert not vault.verified(request)
    user.totp_key = "synthetic"
    policy.unlink()
    assert not vault.verified(request)


def test_no_private_configuration_fails_closed(settings):
    settings.ONYST_OVERVIEW_KEY_FILE = ""
    with pytest.raises(PermissionDenied):
        vault.public_spki()


def test_recipient_and_device_binding():
    transient = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    storage = rsa.generate_private_key(public_exponent=65537, key_size=4096)
    encoded = transient.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    req = SimpleNamespace(
        user=object(), data={"recipient": base64.b64encode(encoded).decode()}
    )
    agent = SimpleNamespace(agent_id="unit")
    mode = padding.OAEP(
        mgf=padding.MGF1(hashes.SHA256()),
        algorithm=hashes.SHA256(),
        label=b"ONYST-bitlocker:unit:test",
    )
    sealed = storage.public_key().encrypt(b"fixture", mode)
    records = [{"id": "test", "sealed": base64.b64encode(sealed).decode()}]
    with patch("agents.rotation.can_view_record", return_value=True), patch.object(
        vault, "vault", return_value=storage
    ):
        with pytest.raises(PermissionDenied):
            vault.for_session(req, agent, records, admin=False)
        with patch.object(vault, "verified", return_value=True):
            result = vault.for_session(req, agent, records, admin=False)
            assert (
                transient.decrypt(base64.b64decode(result[0]["sealed"]), mode)
                == b"fixture"
            )
            for invalid in ({"id": "other"}, {"sealed": "invalid"}):
                with pytest.raises(PermissionDenied):
                    vault.for_session(
                        req, agent, [dict(records[0], **invalid)], admin=False
                    )
            agent.agent_id = "another"
            with pytest.raises(PermissionDenied):
                vault.for_session(req, agent, records, admin=False)
