import re
import shlex
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from knox.models import AuthToken
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from accounts.models import User
from clients.models import Site
from tacticalrmm.permissions import _has_perm_on_site

SUPPORTED = {
    "linux": {"amd64", "arm64", "386", "arm"},
    "darwin": {"amd64", "arm64"},
}


class SelfHostedInstallerRequest(serializers.Serializer):
    client = serializers.IntegerField(min_value=1)
    site = serializers.IntegerField(min_value=1)
    expires = serializers.IntegerField(min_value=1, max_value=24)
    agenttype = serializers.ChoiceField(choices=("server", "workstation"))
    plat = serializers.ChoiceField(choices=tuple(SUPPORTED))
    goarch = serializers.CharField(max_length=5)


def https_url(value):
    try:
        url = urlsplit(value)
        return (
            url.scheme == "https"
            and bool(url.hostname)
            and not url.username
            and not url.password
            and not url.query
            and not url.fragment
            and not any(ch.isspace() for ch in value)
        )
    except (AttributeError, TypeError, ValueError):
        return False


def release_artifact(release, version, platform, architecture):
    if architecture not in SUPPORTED.get(platform, ()):
        return None
    if release.get("version") != version or not re.fullmatch(
        r"[0-9]+\.[0-9]+\.[0-9]+", version
    ):
        return None
    base_url = release.get("artifacts_url", "")
    if not https_url(base_url):
        return None
    name = f"tacticalagent-v{version}-{platform}-{architecture}"
    digest = release.get("sha256", {}).get(name, "")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        return None
    return name, f"{base_url.rstrip('/')}/{name}", digest


def install_command(name, url, digest, api_url, data, token):
    verify = "sha256sum -c -" if data["plat"] == "linux" else "shasum -a 256 -c -"
    quoted_name = shlex.quote(name)
    install = shlex.join(
        [
            "sudo",
            f"./{name}",
            "-m",
            "install",
            "--api",
            api_url,
            "--client-id",
            str(data["client"]),
            "--site-id",
            str(data["site"]),
            "--agent-type",
            data["agenttype"],
            "--auth",
            token,
            "--nomesh",
        ]
    )
    return (
        "( workdir=$(mktemp -d) && trap 'rm -rf -- \"$workdir\"' EXIT && "
        'cd -- "$workdir" && '
        f"curl --fail --silent --show-error --proto '=https' "
        f"--output {quoted_name} {shlex.quote(url)} && "
        f"printf '%s  %s\\n' {digest} {quoted_name} | {verify} && "
        f"chmod 0700 {quoted_name} && {install} )"
    )


def self_hosted_installer(request):
    serializer = SelfHostedInstallerRequest(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    if not _has_perm_on_site(request.user, data["site"]):
        raise PermissionDenied()
    if not Site.objects.filter(pk=data["site"], client_id=data["client"]).exists():
        raise serializers.ValidationError({"site": "Select a site for this client."})
    release = getattr(settings, "SELF_HOSTED_AGENT_RELEASE", {})
    api_url = release.get("api_url", "")
    artifact = release_artifact(
        release, settings.LATEST_AGENT_VER, data["plat"], data["goarch"]
    )
    installer_user = User.objects.filter(is_installer_user=True, is_active=True).first()
    if not artifact or not https_url(api_url) or not installer_user:
        raise serializers.ValidationError(
            "No self-hosted agent release is configured for this platform."
        )
    name, url, digest = artifact
    _, token = AuthToken.objects.create(
        user=installer_user, expiry=timedelta(hours=data["expires"])
    )
    return Response(
        {
            "self_hosted": True,
            "url": url,
            "sha256": digest,
            "cmd": install_command(name, url, digest, api_url, data, token),
        },
        headers={"Cache-Control": "no-store"},
    )
