---
type: process
universe: live
status: verified
verified_on: 2027-01-01
revision: 3cd63e70906cd7491dea58a06e470d32b68ab1aa
consumes: [../objects/inventory/asset.md]
produces: [../objects/inventory/overview.md]
---

# Refresh Windows Overview

## Input → Movement → Output

An authenticated Windows report → Ingestion updates endpoint state and the operator view evaluates access → A report with session-specific permissions.

## Why this shape

Public reporting and private operator access need distinct checks.

## Steps

1. Resolve the reporting agent and validate its payload. [api/tacticalrmm/apiv3/windows_overview.py:137](../../api/tacticalrmm/apiv3/windows_overview.py#L137)
2. Lock or create the device report. [api/tacticalrmm/apiv3/windows_overview.py:145](../../api/tacticalrmm/apiv3/windows_overview.py#L145)
3. Evaluate the two viewer permissions for the requested agent. [api/tacticalrmm/agents/rotation.py:353](../../api/tacticalrmm/agents/rotation.py#L353)
4. Evaluate the session separately from the report. [api/tacticalrmm/agents/rotation.py:358](../../api/tacticalrmm/agents/rotation.py#L358)

## If you change this

- **Hits** Report schema and Overview display.
- **Does not hit** No generic field-write permission is granted by reporting.

## Surfaces

Agent reporter and operator dashboard.

## See

[Asset identity](../objects/inventory/asset.md), [Windows Overview](../objects/inventory/overview.md)

Start at [api/tacticalrmm/apiv3/windows_overview.py:137](../../api/tacticalrmm/apiv3/windows_overview.py#L137).
