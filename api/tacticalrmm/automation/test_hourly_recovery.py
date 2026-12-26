import base64
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.utils import timezone

from accounts.models import User
from agents.models import WindowsOverview
from apiv3.windows_overview import WindowsReport

from .test_automation_scope import authorized_session  # noqa: F401
from .test_automation_scope import request as call_view
from .test_automation_scope import setup  # noqa: F401

pytestmark = pytest.mark.django_db


def guid(i):
    return f"{i:08X}-BE29-4BAC-8146-A2C9CEC00000"


@pytest.fixture
def recovery(request, tmp_path):
    operator, agent = request.getfixturevalue("setup")
    source = User.objects.create(username="agent", agent=agent)
    signer = Ed25519PrivateKey.generate()
    path = Path(tmp_path) / "policy.json"
    policy = json.loads(path.read_text())
    policy["recovery_signers"] = {
        agent.agent_id: base64.b64encode(
            signer.public_key().public_bytes_raw()
        ).decode()
    }
    path.write_text(json.dumps(policy))

    def signed(v, i, byte=1):
        sealed = base64.b64encode(bytes([byte]) * 384).decode()
        msg = "\n".join(("ONYST-escrow-v1", agent.agent_id, guid(v), guid(i), sealed))
        sig = base64.b64encode(signer.sign(msg.encode())).decode()
        return dict(volume=guid(v), id=guid(i), sealed=sealed, signature=sig)

    def send(volumes, items=None):
        data = dict(collected=timezone.now().isoformat(), volumes=volumes)
        if items is not None:
            data["sealed_recovery"] = items
        response = call_view(source, agent, data, WindowsReport)
        assert response.status_code == 204, response.data
        return WindowsOverview.objects.get(agent=agent)

    return operator, agent, signed, send


def volume(letter, number, *protectors):
    return dict(
        DriveLetter=letter,
        VolumeID=guid(number),
        RecoveryProtectors=[guid(p) for p in protectors],
    )


@pytest.mark.usefixtures("authorized_session")
def test_hourly_merge_and_retention(recovery):
    operator, agent, signed, send = recovery
    volumes = [volume("C:", 1, 20), volume("D:", 2, 21, 22), volume("", 3, 23)]
    items = [signed(1, 20), signed(2, 21), signed(2, 22), signed(3, 23)]
    saved = send(volumes, items)
    assert len(saved.recovery_records) == 4
    assert saved.report["escrow_status"] == "received"
    assert all(r["sealed"] not in str(saved.report) for r in items)
    summary = call_view(operator, agent).data
    assert "sealed" not in str(summary)
    assert summary["records"][-1]["volume"] == guid(3)
    assert summary["records"][-1]["drive"] == ""
    duplicate = send(volumes, items)
    assert duplicate.recovery_updated == saved.recovery_updated
    assert duplicate.recovery_records == saved.recovery_records
    changed = send([volume("E:", 2, 21, 22, 24)], [items[1], items[2], signed(2, 24)])
    assert len(changed.recovery_records) == 5
    assert changed.recovery_records[-1]["drive"] == "E:"
    assert changed.recovery_records[:4] == saved.recovery_records
    missing = send([])
    assert missing.recovery_records == changed.recovery_records
    assert missing.report["escrow_status"] == "no_source"


def test_reject_invalid_and_conflicting_records(recovery):
    operator, agent, signed, send = recovery
    good = signed(1, 20)
    volumes = [volume("C:", 1, 20)]
    for bad in [
        dict(good, signature="broken"),
        dict(good, sealed="not encrypted"),
        dict(good, extra="rejected"),
    ]:
        result = send(volumes, [bad])
        assert result.report["escrow_status"] == "invalid"
        assert not result.recovery_records
    unmatched = send(volumes, [signed(2, 20), signed(1, 21)])
    assert (
        unmatched.report["escrow_status"] == "unmatched"
        and not unmatched.recovery_records
    )
    saved = send(volumes, [good])
    conflict = send(volumes, [signed(1, 20, byte=9)])
    assert conflict.report["escrow_status"] == "conflict"
    assert saved.recovery_records == conflict.recovery_records
    assert saved.recovery_updated == conflict.recovery_updated


def test_unapproved_source_cannot_write_and_inventory_still_updates(
    recovery, monkeypatch
):
    _, _, signed, send = recovery
    monkeypatch.delenv("TRMM_MANAGED_ADMIN_FILE")
    result = send([volume("D:", 2, 21)], [signed(2, 21)])
    assert result.report["escrow_status"] == "not_approved"
    assert result.report["volumes"][0]["DriveLetter"] == "D:"
    assert not result.recovery_records
