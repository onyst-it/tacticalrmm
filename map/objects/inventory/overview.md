---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/agents/models.py
---

# Windows Overview

`WindowsOverview` stores a device report. The operator reads it through `SecurityOverview`.

## Why this shape

Agent submissions and operator access have different trust boundaries.

## Shape

The agent endpoint accepts reports. Session checks apply separately to protected data.

## Connected to

Joins one endpoint to report and recovery state. A rotation is a separate record.

## If you change this

- **Hits** Report validation, per-volume coverage and session-specific visibility.
- **Does not hit** A telemetry report alone cannot establish recoverability.

## Surfaces

The Windows agent submits. The dashboard requests operator-scoped state.

## See

- [api/tacticalrmm/agents/models.py:1332](../../../api/tacticalrmm/agents/models.py#L1332)
- [api/tacticalrmm/apiv3/windows_overview.py:70](../../../api/tacticalrmm/apiv3/windows_overview.py#L70)
- [api/tacticalrmm/agents/rotation.py:264](../../../api/tacticalrmm/agents/rotation.py#L264)
- [api/tacticalrmm/agents/overview_vault.py:99](../../../api/tacticalrmm/agents/overview_vault.py#L99)
