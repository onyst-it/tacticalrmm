---
type: process
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
consumes: [../objects/inventory/asset.md]
produces: [../objects/inventory/overview.md]
---

# Refresh Windows Overview

## Input → Movement → Output

An authenticated Windows report → Ingestion updates endpoint state and the operator view evaluates access → A report with session-specific permissions.

## Why this shape

Public reporting and private operator access need distinct checks.

## Steps

1. Resolve the reporting agent and validate its payload. [api/tacticalrmm/apiv3/windows_overview.py:70](../../api/tacticalrmm/apiv3/windows_overview.py#L70)
2. Lock or create the device report. [api/tacticalrmm/apiv3/windows_overview.py:78](../../api/tacticalrmm/apiv3/windows_overview.py#L78)
3. Load the operator view for the requested agent. [api/tacticalrmm/agents/rotation.py:283](../../api/tacticalrmm/agents/rotation.py#L283)
4. Evaluate the session separately from the report. [api/tacticalrmm/agents/rotation.py:286](../../api/tacticalrmm/agents/rotation.py#L286)

## If you change this

- **Hits** Report schema and Overview display.
- **Does not hit** No generic field-write permission is granted by reporting.

## Surfaces

Agent reporter and operator dashboard.

## See

[Asset identity](../objects/inventory/asset.md), [Windows Overview](../objects/inventory/overview.md)

Start at [api/tacticalrmm/apiv3/windows_overview.py:70](../../api/tacticalrmm/apiv3/windows_overview.py#L70).
