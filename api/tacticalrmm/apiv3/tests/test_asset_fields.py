import base64
import json
from datetime import timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import User
from agents.models import Agent, AgentCustomField, ManagedRotation, WindowsOverview
from automation.models import AutomationGroup
from automation.test_automation_scope import setup  # noqa: F401
from core.models import CustomField
from core.serializers import CustomFieldSerializer
from logs.models import AuditLog

pytestmark = pytest.mark.django_db
URL = "/api/v3/asset-fields/"


@pytest.fixture
def endpoint(request):
    operator, agent = request.getfixturevalue("setup")
    source = User.objects.create(username="endpoint-only", agent=agent)
    api = APIClient()
    api.credentials(
        HTTP_AUTHORIZATION="Token " + Token.objects.get_or_create(user=source)[0].key
    )

    def send(body):
        return api.post(URL, body, format="json")

    return operator, agent, send


def update(operation="custom", **values):
    return dict(
        operation=operation, fields=[dict(name=k, value=v) for k, v in values.items()]
    )


def field(name, kind="text", **kwargs):
    return CustomField.objects.create(
        model="agent", name=name, type=kind, allow_agent_write=True, **kwargs
    )


def test_all_types_and_atomicity(endpoint):
    _, agent, send = endpoint
    other = Agent.objects.create(agent_id="second", hostname="Other", site=agent.site)
    field("Vendor")
    field("Versions", "multiple", options=["1,2", "3"])
    field("Ready", "checkbox", required=True)
    field("Disk", "number")
    field("Date", "datetime")
    field("Product", "single", options=["Office", "Browser"])
    data = dict(
        vendor="Zèbre\n東京",
        Versions=["1,2", "3"],
        Ready=False,
        Disk=0,
        Date="2027-02-04T10:00",
        Product="Office",
    )
    reply = send(update(**data))
    assert reply.status_code == 200 and reply.data == {"count": 6, "status": "updated"}
    assert send(update(**data)).data == {"count": 0, "status": "unchanged"}
    assert not other.custom_fields.exists()
    values = {r.field.name: r.value for r in agent.custom_fields.all()}
    assert values == {
        "Vendor": data["vendor"],
        "Versions": ["1,2", "3"],
        "Ready": False,
        "Disk": "0",
        "Date": data["Date"],
        "Product": "Office",
    }
    for key, value in (
        ("Product", "X"),
        ("Versions", ["X"]),
        ("Ready", "maybe"),
        ("Ready", None),
        ("Date", "2026-02-30T19:10"),
        ("Disk", "inf"),
        ("Disk", True),
    ):
        response = send(update(Vendor="overwrite", **{key: value}))
        assert response.status_code == 400
        assert agent.custom_fields.get(field__name="Vendor").value == data["vendor"]
    assert not AuditLog.objects.filter(message__contains="overwrite").exists()
    assert send(update(Ready="false")).data["count"] == 0
    assert send(update(Vendor=None, Versions=[])).data["count"] == 2
    assert not agent.custom_fields.get(field__name="Versions").value


def test_scope_and_model_permissions(endpoint):
    op, agent, send = endpoint
    api = APIClient()
    assert api.post(URL, update(X="hello"), format="json").status_code == 401
    api.credentials(
        HTTP_AUTHORIZATION="Token " + Token.objects.get_or_create(user=op)[0].key
    )
    assert api.post(URL, update(X="hello"), format="json").status_code == 403
    CustomField.objects.create(model="client", name="X")
    assert send(update(X="value")).status_code == 409
    x = CustomField.objects.create(model="agent", name="X")
    assert send(update(X="value")).status_code == 403
    x.allow_agent_write = True
    x.save()
    assert send(dict(update(X="value"), agent_id="other")).status_code == 400
    assert send(update(X="a", x="b")).status_code == 400
    assert send(update(X="a" * 16385)).status_code == 400
    assert send(update(X="a" * 131072)).status_code == 400
    assert send(update(X="a\x00b")).status_code == 400
    assert send(update("metadata", site=10)).status_code == 403
    assert send(update("metadata", default_shell="custom")).status_code == 403
    assert send({"operation": "reveal"}).status_code == 400
    AutomationGroup.objects.create(name="Group", rules={"field": x.pk}, enabled=True)
    assert send(update(X="match")).status_code == 403
    assert not AgentCustomField.objects.filter(agent=agent).exists()


def test_dashboard_permission_roundtrip(endpoint):
    owner, agent, send = endpoint
    admin = APIClient()
    admin.force_authenticate(user=owner)
    url = "/core/customfields/"
    assert (
        admin.post(
            url,
            {"name": "Backup verified", "model": "agent", "type": "checkbox"},
            format="json",
        ).status_code
        == 200
    )
    row = CustomField.objects.get(name="Backup verified")
    target = f"{url}{row.pk}/"
    change = update(**{"Backup verified": True})
    assert not admin.get(target).data["allow_agent_write"]
    assert send(change).status_code == 403
    assert (
        admin.put(target, {"allow_agent_write": True}, format="json").status_code == 200
    )
    assert admin.get(target).data["allow_agent_write"]
    assert send(change).data == {"status": "updated", "count": 1}
    assert (
        admin.put(target, {"name": "BitLocker Keys"}, format="json").status_code == 400
    )
    assert (
        admin.put(target, {"allow_agent_write": False}, format="json").status_code
        == 200
    )
    assert send(change).status_code == 403
    assert agent.custom_fields.get(field=row).bool_value


def test_reject_duplicate_definitions_and_disallow_unscoped_use(endpoint):
    _, agent, send = endpoint
    field("Sample")
    field("SAMPLE")
    assert send(update(Sample="x")).status_code == 409
    assert send(update(**{str(i): "x" for i in range(33)})).status_code == 400
    field("Host")
    assert send(update(Host="unlogged-example")).status_code == 200
    assert not AuditLog.objects.filter(message__contains="unlogged-example").exists()
    agent.plat = "linux"
    agent.save(update_fields=["plat"])
    assert send(update(Host="denied")).status_code == 403
    assert agent.custom_fields.get().value == "unlogged-example"


def test_asset_metadata(endpoint):
    _, agent, send = endpoint
    assert (
        send(update("metadata", tag="B", leased=True, lease_term_months=3)).status_code
        == 400
    )
    agent.refresh_from_db()
    assert agent.description == "Blue" and not agent.leased
    data = {
        "Tag": "New",
        "Warranty Expiration Date": "2028-01-02",
        "Leased": True,
        "Lease End Date": "2028-01-03",
        "Lease Term Months": 12,
    }
    assert send(update("metadata", **data)).data["count"] == 5
    agent.refresh_from_db()
    assert agent.description == "New" and str(agent.warranty_expiration) == "2028-01-02"
    assert agent.lease_term_months == 12
    assert (
        send(
            update("metadata", lease_end_date=None, lease_term_months=None)
        ).status_code
        == 200
    )
    agent.refresh_from_db()
    assert (
        agent.leased
        and agent.lease_end_date is None
        and agent.lease_term_months is None
    )
    AutomationGroup.objects.create(name="Filter", rules={"tag": "group"}, enabled=True)
    assert send(update("metadata", tag="group")).status_code == 403


def test_protected_names_and_tenants(endpoint):
    _, _, send = endpoint
    for name in (
        "ONYST Local Admin PW",
        "onyst_admin.la",
        "BitLocker Keys",
        "BitLocker C: Drive",
        "TPM Status",
        "API KEY",
    ):
        field(name)
        assert send(update(**{name: "denied"})).status_code == 403
        assert not CustomFieldSerializer(
            data={"name": name, "model": "agent", "allow_agent_write": True}
        ).is_valid()
    for target in ("client", "site"):
        assert not CustomFieldSerializer(
            data={"name": "Normal", "model": target, "allow_agent_write": True}
        ).is_valid()
    assert CustomFieldSerializer(
        data={"name": "Normal", "model": "agent", "allow_agent_write": True}
    ).is_valid()


def test_admin_request_never_sets_password_or_advances_deadline(endpoint, tmp_path):
    owner, a, send = endpoint
    req = {"operation": "rotate_admin"}
    assert send({**req, "value": "denied"}).status_code == 400
    assert send(req).status_code == 403
    assert not ManagedRotation.objects.exists()
    row = ManagedRotation.objects.create(
        agent=a,
        client=a.site.client_id,
        kind="admin",
        operator=owner,
        active_id="a" * 32,
        current_envelope=b"prior",
    )
    assert send(req).status_code == 403
    row.due = timezone.now()
    row.save()
    assert send(req).status_code == 403
    row.due = None
    row.save()
    policy = tmp_path / "policy.json"
    config = json.loads(policy.read_text())
    config["script_rotation_agents"] = config["agents"]
    policy.write_text(json.dumps(config))
    assert send(req).status_code == 409
    WindowsOverview.objects.create(
        agent=a, reported_at=timezone.now(), report={"admin_rotation_enabled": True}
    )
    row.last_confirmed = timezone.now()
    row.save()
    assert send(req).status_code == 409
    row.last_confirmed = timezone.now() - timedelta(hours=25)
    deadline = timezone.now() + timedelta(hours=20)
    row.due = deadline
    row.save()
    assert send(req).data["status"] == "pending"
    row.refresh_from_db()
    assert row.due == deadline
    row.due = None
    row.save()
    # A legacy timer or script cannot substitute password age for a reveal.
    for age in [timedelta(days=365), None]:
        row.last_confirmed = timezone.now() - age if age else None
        row.save()
        assert send(req).status_code == 409
        row.refresh_from_db()
        assert row.due is None
    row.phase = "apply"
    row.save()
    assert send(req).data == {"status": "pending", "count": 0}
    row.refresh_from_db()
    assert (
        not row.due and row.phase == "apply" and bytes(row.current_envelope) == b"prior"
    )


def test_signed_recovery_batch_rollback_and_replay(endpoint, tmp_path):
    _, a, send = endpoint
    ids = [f"{n:08X}-ABCD-ABCD-ABCD-ABCD00000000" for n in range(4)]
    signer = Ed25519PrivateKey.generate()

    def item(v, i):
        sealed = base64.b64encode(bytes([i]) * 512).decode()
        content = "\n".join(["ONYST-escrow-v1", a.agent_id, v, ids[i], sealed]).encode()
        return dict(
            volume=v,
            id=ids[i],
            sealed=sealed,
            signature=base64.b64encode(signer.sign(content)).decode(),
        )

    items = [item(ids[0], 1), item(ids[2], 3)]
    info = WindowsOverview.objects.create(
        agent=a,
        reported_at=timezone.now(),
        report={
            "volumes": [
                {
                    "DriveLetter": "C:",
                    "VolumeID": ids[0],
                    "RecoveryProtectors": [ids[1]],
                },
                {
                    "DriveLetter": "D:",
                    "VolumeID": ids[2],
                    "RecoveryProtectors": [ids[3]],
                },
            ]
        },
    )

    def submit(records):
        return send(dict(operation="bitlocker", records=records))

    assert submit(items).status_code == 403
    policy = tmp_path / "policy.json"
    conf = json.loads(policy.read_text())
    conf["recovery_signers"] = {
        a.agent_id: base64.b64encode(signer.public_key().public_bytes_raw()).decode()
    }
    policy.write_text(json.dumps(conf))
    assert submit([items[0], dict(items[1], signature="invalid")]).status_code == 409
    assert submit([dict(items[0], password="denied")]).status_code == 409
    info.refresh_from_db()
    assert not info.recovery_records
    assert submit(items).data == {"status": "updated", "count": 2}
    assert submit(items).data == {"status": "unchanged", "count": 0}
    info.refresh_from_db()
    assert {r["drive"] for r in info.recovery_records} == {"C:", "D:"}
    info.reported_at = timezone.now() - timedelta(hours=3)
    info.save()
    assert submit(items).status_code == 409
    info.reported_at = timezone.now()
    info.recovery_client = a.site.client_id + 1
    info.save()
    assert submit(items).status_code == 403
