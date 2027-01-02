---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2027-01-01
revision: 7509483ff87fdb5ffb118b45e84f4fa76ea1596f
entity: api/tacticalrmm/agents/models.py
---

# Windows Overview

`WindowsOverview` stores a device report. The operator reads it through `SecurityOverview`.

## Why this shape

Agent submissions and operator access have different trust boundaries.

## Shape

The agent endpoint accepts reports. Two independent viewer permissions govern requests for local passwords and BitLocker records. Each permission follows Windows asset visibility. Both superuser forms inherit both permissions. The protected vault verifies the operator and two-factor session separately.

For a confirmed local password, the first successful audited reveal starts one 24-hour deadline. Repeated reveals keep that deadline. A password can remain unrevealed indefinitely. Offline devices retain pending work. See the deadline test at [api/tacticalrmm/agents/tests/test_overview_roles.py:270](../../../api/tacticalrmm/agents/tests/test_overview_roles.py#L270).

## Connected to

The role migration creates unassigned viewer roles and preserves existing names. Each protected read checks the current client binding. Audit records cover explicit authenticated requests, including denials and failures. Status polling does not count as a read of a secret.

Apply the accounts migrations through 0046 before resuming role edits. PostgreSQL supplies false for both new flags when the previous application inserts a role. Keep that schema in place during a code rollback. Reversing 0045 would remove the flags and retain the role names.

## If you change this

- **Hits** Report validation, per-volume coverage and session-specific visibility.
- **Does not hit** A telemetry report alone cannot establish recoverability.

## Surfaces

The Windows agent submits. The dashboard requests operator-scoped state.

## See

- [api/tacticalrmm/agents/models.py:1332](../../../api/tacticalrmm/agents/models.py#L1332)
- [api/tacticalrmm/apiv3/windows_overview.py:137](../../../api/tacticalrmm/apiv3/windows_overview.py#L137)
- [api/tacticalrmm/accounts/models.py:116](../../../api/tacticalrmm/accounts/models.py#L116)
- [api/tacticalrmm/accounts/migrations/0045_overview_view_roles.py:4](../../../api/tacticalrmm/accounts/migrations/0045_overview_view_roles.py#L4)
- [api/tacticalrmm/accounts/migrations/0046_overview_role_defaults.py:10](../../../api/tacticalrmm/accounts/migrations/0046_overview_role_defaults.py#L10)
- [api/tacticalrmm/agents/tests/test_overview_roles.py:92](../../../api/tacticalrmm/agents/tests/test_overview_roles.py#L92)
- [api/tacticalrmm/agents/rotation.py:100](../../../api/tacticalrmm/agents/rotation.py#L100)
- [api/tacticalrmm/agents/rotation.py:334](../../../api/tacticalrmm/agents/rotation.py#L334)
- [api/tacticalrmm/agents/rotation.py:444](../../../api/tacticalrmm/agents/rotation.py#L444)
- [api/tacticalrmm/agents/overview_vault.py:105](../../../api/tacticalrmm/agents/overview_vault.py#L105)
