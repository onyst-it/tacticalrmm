---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2027-01-01
revision: 6b215adb4d17347a33667f86b0fa87f6440fafa8
entity: api/tacticalrmm/agents/models.py
---

# Managed rotation state

`ManagedRotation` tracks one rotation per agent and credential kind.

## Why this shape

A pending change can outlive the request that initiated it.

## Shape

Separate active and pending identifiers support confirmation, retry and operator authorization. The backend derives the weekly limit from the last confirmed local password change. A reveal can shorten that deadline. RustDesk uses only its own reveal timer.

A session deferral retains the pending ID and any staged envelope. A five-second backend check looks for a newer heartbeat before retrying. The general sweep handles due work and reconnects. Only a matching receipt advances the confirmed value.

## Connected to

Shares endpoint identity with Overview. Credential kinds have independent state. A view-only operator can start the password timer without inheriting rotation authority. The existing rotation manager must remain authorized. A failed release rolls back its deadline.

## If you change this

- **Hits** Confirmation, retries and session authorization.
- **Does not hit** A pending request does not establish successful credential replacement.

## Surfaces

The backend coordinates endpoint receipts. Test only with synthetic records.

## See

- [api/tacticalrmm/agents/models.py:1342](../../../api/tacticalrmm/agents/models.py#L1342)
- [api/tacticalrmm/agents/models.py:1357](../../../api/tacticalrmm/agents/models.py#L1357)
- [api/tacticalrmm/agents/rotation.py:161](../../../api/tacticalrmm/agents/rotation.py#L161)
- [api/tacticalrmm/agents/rotation.py:238](../../../api/tacticalrmm/agents/rotation.py#L238)
- [api/tacticalrmm/agents/rotation.py:366](../../../api/tacticalrmm/agents/rotation.py#L366)
- [api/tacticalrmm/agents/rotation.py:146](../../../api/tacticalrmm/agents/rotation.py#L146)
- [api/tacticalrmm/automation/tasks.py:53](../../../api/tacticalrmm/automation/tasks.py#L53)
- [api/tacticalrmm/tacticalrmm/celery.py:85](../../../api/tacticalrmm/tacticalrmm/celery.py#L85)
- [api/tacticalrmm/agents/tests/test_overview_roles.py:342](../../../api/tacticalrmm/agents/tests/test_overview_roles.py#L342)
