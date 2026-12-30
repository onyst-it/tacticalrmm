---
type: object
cluster: delivery
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/automation/cortendesk.py
---

# CortenDesk assignment

CortenDesk deployment settings bind a client configuration to automation policies.

## Why this shape

Keeping settings separate from assignment allows an unassigned configuration.

## Shape

The payload revision depends on the policy IDs. The agent endpoint checks the enabled deployment and applicable active policies.

## Connected to

Joins deployment settings with automation policy membership.

## If you change this

- **Hits** Settings editor, policy resolution and endpoint configuration.
- **Does not hit** A saved configuration does not establish a remote desktop session.

## Surfaces

The operator settings API writes. The agent policy view evaluates eligibility.

## See

- [api/tacticalrmm/automation/cortendesk.py:46](../../../api/tacticalrmm/automation/cortendesk.py#L46)
- [api/tacticalrmm/automation/cortendesk.py:126](../../../api/tacticalrmm/automation/cortendesk.py#L126)
- [api/tacticalrmm/automation/cortendesk.py:219](../../../api/tacticalrmm/automation/cortendesk.py#L219)
- [api/tacticalrmm/automation/cortendesk.py:244](../../../api/tacticalrmm/automation/cortendesk.py#L244)
