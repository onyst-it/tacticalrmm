# Change impact for the Tactical RMM backend

## Inputs

- Working input is the proposed change and the matching row below.
- Reference inputs are `../AGENTS.md` and `../processes/_index.md`.

## Process

1. Open the most relevant row. Read its first card and check its source before expanding to neighbors.
2. Compare **Hits** with **Does not hit**. Check callers in both directions and test the relevant boundary. The last column is a starting point, including suggested cases where UI or integration coverage is needed.

| Change | Cards to open | Focused check |
| --- | --- | --- |
| Validate a browser session | [Dashboard session](../objects/inventory/session.md) | [test_dashboard_session.py](../../api/tacticalrmm/accounts/test_dashboard_session.py) and the dashboard restore tests |
| Register an endpoint | [Asset identity](../objects/inventory/asset.md) | [test_enrollment.py](../../api/tacticalrmm/apiv3/test_enrollment.py) |
| Change an asset's site | [Asset identity](../objects/inventory/asset.md) → [Move selected assets](../processes/move.md) → [MeshCentral inventory binding](../objects/inventory/mesh.md) | [test_bulk_asset_edit.py](../../api/tacticalrmm/agents/tests/test_bulk_asset_edit.py) |
| Reconcile client groups | [MeshCentral inventory binding](../objects/inventory/mesh.md) → [Move selected assets](../processes/move.md) | [test_mesh_inventory.py](../../api/tacticalrmm/core/tests/test_mesh_inventory.py) |
| Display online state or battery | [Live device status](../objects/inventory/presence.md) | [test_agent_battery.py](../../api/tacticalrmm/agents/tests/test_agent_battery.py) |
| Change event history | [Activity archive](../objects/inventory/history.md) | [test_asset_overview.py](../../api/tacticalrmm/agents/tests/test_asset_overview.py) |
| Refresh a device report | [Windows Overview](../objects/inventory/overview.md) → [Refresh Windows Overview](../processes/report.md) | [test_overview_vault.py](../../api/tacticalrmm/agents/tests/test_overview_vault.py) |
| Change Windows Overview roles and audit | [Windows Overview](../objects/inventory/overview.md) → [Managed rotation state](../objects/inventory/rotation.md) | [test_overview_roles.py](../../api/tacticalrmm/agents/tests/test_overview_roles.py) and a client transfer |
| Change field permissions | [Field writeback](../objects/inventory/fields.md) | [test_asset_fields.py](../../api/tacticalrmm/apiv3/tests/test_asset_fields.py) |
| Change managed state handling | [Managed rotation state](../objects/inventory/rotation.md) → [Windows Overview](../objects/inventory/overview.md) | [test_overview_vault.py](../../api/tacticalrmm/agents/tests/test_overview_vault.py) |
| Change group precedence | [Agent update groups](../objects/delivery/updates.md) | [test_update_groups.py](../../api/tacticalrmm/agents/tests/test_update_groups.py) |
| Refresh signed agent releases | [Verify the release catalog](../processes/catalog.md) → [Agent update groups](../objects/delivery/updates.md) | [Catalog verification](../../api/tacticalrmm/agents/tests/test_catalog_verification.py), [queue](../../api/tacticalrmm/agents/tests/test_catalog_sync.py) and [worker](../../api/tacticalrmm/agents/tests/test_catalog_sync_task.py) tests |
| Schedule a bridge step | [Reconcile an agent check-in](../processes/reconcile.md) → [Agent update groups](../objects/delivery/updates.md) | [test_update_checkin.py](../../api/tacticalrmm/agents/tests/test_update_checkin.py) |
| Assign CortenDesk settings | [CortenDesk assignment](../objects/delivery/cortendesk.md) | [test_cortendesk_deployment.py](../../api/tacticalrmm/automation/test_cortendesk_deployment.py) |
| Review an application candidate or schema change | [Application release receipt](../objects/delivery/pair.md) → [Prepare an application pair](../processes/candidate.md) | [test_pull.py](../../ops/release/test_pull.py), [test_activate.py](../../ops/release/test_activate.py), [test_compatible.py](../../ops/release/test_compatible.py) and [test_drain.py](../../ops/release/test_drain.py) |

## Outputs

A scoped list of files, affected consumers, tests and any unresolved dependencies. Keep private environment-specific paths outside the fork.

## Check

A reviewer can trace the proposed change back to source, name a directly affected consumer and explain one neighboring behavior that should stay unchanged.
