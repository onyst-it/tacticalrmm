---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2027-01-01
revision: 89e103d769f9cf2a559f8a1845ac6dd67b453f41
entity: api/tacticalrmm/agents/models.py
---

# Managed rotation state

`ManagedRotation` tracks one rotation per agent and credential kind.

## Why this shape

A pending change can outlive the request that initiated it.

## Shape

Separate active and pending identifiers support confirmation, retry and operator authorization.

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
- [api/tacticalrmm/agents/rotation.py:102](../../../api/tacticalrmm/agents/rotation.py#L102)
- [api/tacticalrmm/agents/rotation.py:177](../../../api/tacticalrmm/agents/rotation.py#L177)
- [api/tacticalrmm/agents/rotation.py:280](../../../api/tacticalrmm/agents/rotation.py#L280)
