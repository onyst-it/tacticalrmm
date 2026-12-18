"""Scoped installer credentials, accepted only by the installer and registration views."""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from pathlib import Path

from django.contrib.auth import get_user_model
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from clients.models import Site

INTAKE_CLIENT = "RMM Auto-Joined"
INTAKE_SITE = "RMM Auto-Joined"
PRIVATE = Path(__file__).resolve().parents[1] / "tacticalrmm" / "private"
AUTO_VERIFIER = PRIVATE / "onyst-auto-joined.sha256"
POLICY_FILE = PRIVATE / "syncro-enrollment.json"
TRMM_PREFIX = b"onyst_trmm_"
LEGACY_PREFIX = b"onyst_syncro_"


def is_intake_site(site):
    return site.name == INTAKE_SITE and site.client.name == INTAKE_CLIENT


@dataclass(frozen=True)
class Enrollment:
    site_id: int
    # Only a verified TRMM credential can select the unrestricted hostname path.
    targets: dict[str, str] | None

    def sites(self):
        sites = Site.objects.filter(
            pk=self.site_id, name=INTAKE_SITE, client__name=INTAKE_CLIENT
        )
        return sites.filter(client_id=2) if self.targets is None else sites

    def validate_registration(self, data):
        hostname = data.get("hostname")
        role = data.get("monitoring_type")
        if (
            not isinstance(hostname, str)
            or not hostname.strip()
            or role not in ("server", "workstation")
            or (
                self.targets is not None
                and self.targets.get(hostname.casefold()) != role
            )
            or str(data.get("site")) != str(self.site_id)
            or data.get("plat") != "windows"
            or data.get("goarch") != "amd64"
            or data.get("mesh_node_id") not in (None, "")
        ):
            raise PermissionDenied("This device is outside the enrollment scope.")


def _scope(token: bytes, prefix: bytes) -> Enrollment:
    if not re.fullmatch(rb"[0-9a-f]{64}", token[len(prefix) :]):
        raise AuthenticationFailed("Invalid enrollment credential.")
    try:
        if prefix == TRMM_PREFIX:
            digest = AUTO_VERIFIER.read_text(encoding="ascii").strip()
            scope = Enrollment(site_id=2, targets=None)
        else:
            policy = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
            digest = policy["credential_sha256"]
            site_id = policy["site_id"]
            targets = policy["targets"]
            if type(site_id) is not int or site_id < 1 or not isinstance(targets, dict):
                raise ValueError("Invalid enrollment policy")
            scope = Enrollment(site_id, targets)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid verifier")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AuthenticationFailed("Enrollment unavailable.") from exc

    if not hmac.compare_digest(hashlib.sha256(token).hexdigest(), digest):
        raise AuthenticationFailed("Invalid enrollment credential.")
    if not scope.sites().exists():
        raise AuthenticationFailed("Enrollment unavailable.")
    return scope


class EnrollmentAuthentication(BaseAuthentication):
    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if len(parts) != 2 or parts[0].lower() != b"token":
            return None
        token = parts[1]
        if token.startswith(TRMM_PREFIX):
            scope = _scope(token, TRMM_PREFIX)
        elif token.startswith(LEGACY_PREFIX):
            scope = _scope(token, LEGACY_PREFIX)
        else:
            return None
        user = (
            get_user_model()
            .objects.filter(
                is_active=True,
                is_installer_user=True,
                is_superuser=False,
                is_staff=False,
                role__isnull=True,
                block_dashboard_login=True,
            )
            .first()
        )
        if user is None:
            raise AuthenticationFailed("Enrollment unavailable.")
        return user, scope

    def authenticate_header(self, request):
        return "Token"
