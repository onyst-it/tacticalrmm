---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/agents/models.py
---

# Managed rotation state

`ManagedRotation` tracks one rotation per agent and credential kind.

## Why this shape

A pending change can outlive the request that initiated it.

## Shape

Separate active and pending identifiers support confirmation, retry and operator authorization.

## Connected to

Shares endpoint identity with Overview. Credential kinds have independent state.

## If you change this

- **Hits** Confirmation, retries and session authorization.
- **Does not hit** A pending request does not establish successful credential replacement.

## Surfaces

The backend coordinates endpoint receipts. Test only with synthetic records.

## See

- [api/tacticalrmm/agents/models.py:1342](../../../api/tacticalrmm/agents/models.py#L1342)
- [api/tacticalrmm/agents/models.py:1357](../../../api/tacticalrmm/agents/models.py#L1357)
- [api/tacticalrmm/agents/rotation.py:151](../../../api/tacticalrmm/agents/rotation.py#L151)
- [api/tacticalrmm/agents/rotation.py:254](../../../api/tacticalrmm/agents/rotation.py#L254)
- [api/tacticalrmm/agents/rotation.py:334](../../../api/tacticalrmm/agents/rotation.py#L334)
