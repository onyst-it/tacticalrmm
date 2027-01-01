"""Session-bound access to an existing, deployment-managed Overview vault."""

import base64
import json
import os
import stat
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.conf import settings
from django.core.cache import cache
from django.utils.crypto import salted_hmac
from django.views.decorators.debug import sensitive_variables
from knox.models import AuthToken
from rest_framework.exceptions import PermissionDenied


def approved_operator(user):
    try:
        policy = json.loads(Path(os.environ["TRMM_MANAGED_ADMIN_FILE"]).read_text())
        return user.pk in policy["operators"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def marker(user, session):
    if (
        not isinstance(session, AuthToken)
        or session.user_id != user.pk
        or not user.totp_key
        or settings.DEBUG
        or getattr(settings, "DEMO", False)
        or not user.is_active
        or user.is_sso_user
        or user.is_installer_user
        or user.block_dashboard_login
        or user.agent_id
        or not approved_operator(user)
    ):
        raise PermissionDenied()
    stamp = salted_hmac(
        "onyst-overview-mfa",
        ":".join(
            (str(user.pk), session.digest, user.get_session_auth_hash(), user.totp_key)
        ),
        algorithm="sha256",
    )
    return "overview-mfa:" + stamp.hexdigest()


def mark_login(user, session):
    try:
        cache.set(marker(user, session), True, timeout=5 * 3600)
    except Exception:
        # A missing policy or cache must deny access without breaking ordinary sign-in.
        return


def verified(request):
    try:
        return cache.get(marker(request.user, request.auth)) is True
    except Exception:
        return False


@sensitive_variables()
def vault():
    """Require a root-owned private file on the backend-only read-only mount."""
    try:
        path = Path(settings.ONYST_OVERVIEW_KEY_FILE)
        if not path.is_absolute():
            raise PermissionDenied()
        with os.fdopen(
            os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as f:
            meta = os.fstat(f.fileno())
            if (
                not stat.S_ISREG(meta.st_mode)
                or meta.st_uid != 0
                or meta.st_mode & 0o027
                or meta.st_size > 16384
            ):
                raise PermissionDenied()
            key = serialization.load_pem_private_key(f.read(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size != 4096:
            raise PermissionDenied()
        return key
    except Exception:
        raise PermissionDenied() from None


def public_spki():
    der = (
        vault()
        .public_key()
        .public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return base64.b64encode(der).decode("ascii")


@sensitive_variables()
def for_session(request, agent, records, *, admin):
    from .rotation import can_view_record

    if not can_view_record(request, agent, admin=admin) or not verified(request):
        raise PermissionDenied()
    try:
        encoded = request.data["recipient"]
        if not isinstance(encoded, str) or len(encoded) > 700:
            raise ValueError()
        recipient = serialization.load_der_public_key(
            base64.b64decode(encoded, validate=True)
        )
        if (
            not isinstance(recipient, rsa.RSAPublicKey)
            or recipient.key_size != 3072
            or recipient.public_numbers().e != 65537
        ):
            raise ValueError()
        key = vault()
        result = []
        for record in records:
            label = (
                "ONYST-admin:" + record["id"]
                if admin
                else "ONYST-bitlocker:" + agent.agent_id + ":" + record["id"]
            ).encode()
            mode = padding.OAEP(
                mgf=padding.MGF1(hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=label,
            )
            box = base64.b64decode(record["sealed"], validate=True)
            wrapped = recipient.encrypt(key.decrypt(box, mode), mode)
            result.append(
                dict(record, sealed=base64.b64encode(wrapped).decode("ascii"))
            )
        return result
    except Exception:
        raise PermissionDenied() from None
