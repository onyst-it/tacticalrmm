"""Receive signed recovery envelopes, never plaintext secrets or private keys."""

import base64
import json
import os
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.utils import timezone

from agents.rotation import log


def approved_signer(agent):
    try:
        policy = json.loads(
            Path(os.environ["TRMM_MANAGED_ADMIN_FILE"]).read_text(encoding="utf-8")
        )
        if policy["agents"].get(agent.agent_id) != agent.site.client_id:
            return None
        value = policy["recovery_signers"][agent.agent_id]
        return Ed25519PublicKey.from_public_bytes(
            base64.b64decode(value, validate=True)
        )
    except (AttributeError, KeyError, OSError, ValueError, TypeError):
        return None


def valid(item, signer, agent_id):
    if not isinstance(item, dict) or set(item) != {
        "id",
        "volume",
        "sealed",
        "signature",
    }:
        return False
    if not all(isinstance(s, str) and len(s) <= 684 for s in item.values()):
        return False
    try:
        box = base64.b64decode(item["sealed"], validate=True)
        signature = base64.b64decode(item["signature"], validate=True)
        if (
            len(box) not in (384, 512)
            or base64.b64encode(box).decode("ascii") != item["sealed"]
        ):
            return False
        payload = "\n".join(
            ("ONYST-escrow-v1", agent_id, item["volume"], item["id"], item["sealed"])
        )
        signer.verify(signature, payload.encode())
        return True
    except (InvalidSignature, TypeError, ValueError):
        return False


def sync_records(agent, operator, info, report, items):
    """Caller locks agent and overview. An absent drive never deletes an old record."""
    if items is None:
        return "no_source"
    if info.recovery_client and info.recovery_client != agent.site.client_id:
        return "client_changed"
    signer = approved_signer(agent)
    if not signer:
        return "not_approved"
    if not isinstance(items, list) or len(items) > 1024:
        return "invalid"
    volumes = {
        (v["VolumeID"], p): v.get("DriveLetter", "")
        for v in report.get("volumes", [])
        if v.get("VolumeID")
        for p in v.get("RecoveryProtectors", [])
    }
    known = {r["id"]: r for r in info.recovery_records}
    added = 0
    issues = set()
    for item in items:
        if not valid(item, signer, agent.agent_id):
            issues.add("invalid")
            continue
        pair = item["volume"], item["id"]
        if pair not in volumes:
            issues.add("unmatched")
            continue
        old = known.get(item["id"])
        if old:
            if (
                old["sealed"] != item["sealed"]
                or old.get("volume", item["volume"]) != item["volume"]
            ):
                issues.add("conflict")
            continue
        known[item["id"]] = {
            "drive": volumes[pair],
            "id": item["id"],
            "volume": item["volume"],
            "sealed": item["sealed"],
            "received": timezone.now().isoformat(),
        }
        added += 1
    if added:
        info.recovery_client = agent.site.client_id
        info.recovery_records = list(known.values())
        info.recovery_updated = timezone.now()
        log(operator, agent, f"Accepted {added} signed, encrypted recovery record(s).")
    if issues:
        return "conflict" if "conflict" in issues else sorted(issues)[0]
    return "received" if items else "no_records"
