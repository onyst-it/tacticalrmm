---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2027-01-01
revision: 89e103d769f9cf2a559f8a1845ac6dd67b453f41
entity: api/tacticalrmm/agents/models.py
---

# Windows Overview

`WindowsOverview` stores a device report. The operator reads it through `SecurityOverview`.

## Why this shape

Agent submissions and operator access have different trust boundaries.

## Shape

The agent endpoint accepts reports. Two independent viewer permissions govern requests for local passwords and BitLocker records. Each permission follows Windows asset visibility. Both superuser forms inherit both permissions. The protected vault verifies the operator and two-factor session separately.

## Connected to

The role migration creates unassigned viewer roles and preserves existing names. Each protected read checks the current client binding. Audit records cover explicit authenticated requests, including denials and failures. Status polling does not count as a read of a secret.

## If you change this

- **Hits** Report validation, per-volume coverage and session-specific visibility.
- **Does not hit** A telemetry report alone cannot establish recoverability.

## Surfaces

The Windows agent submits. The dashboard requests operator-scoped state.

## See

- [api/tacticalrmm/agents/models.py:1332](../../../api/tacticalrmm/agents/models.py#L1332)
- [api/tacticalrmm/apiv3/windows_overview.py:70](../../../api/tacticalrmm/apiv3/windows_overview.py#L70)
- [api/tacticalrmm/accounts/models.py:116](../../../api/tacticalrmm/accounts/models.py#L116)
- [api/tacticalrmm/accounts/migrations/0045_overview_view_roles.py:4](../../../api/tacticalrmm/accounts/migrations/0045_overview_view_roles.py#L4)
- [api/tacticalrmm/agents/rotation.py:61](../../../api/tacticalrmm/agents/rotation.py#L61)
- [api/tacticalrmm/agents/rotation.py:290](../../../api/tacticalrmm/agents/rotation.py#L290)
- [api/tacticalrmm/agents/rotation.py:400](../../../api/tacticalrmm/agents/rotation.py#L400)
- [api/tacticalrmm/agents/overview_vault.py:105](../../../api/tacticalrmm/agents/overview_vault.py#L105)
