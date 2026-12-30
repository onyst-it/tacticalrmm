---
type: process
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
consumes: [../objects/inventory/asset.md]
produces: [../objects/inventory/asset.md, ../objects/inventory/mesh.md]
---

# Move selected assets

## Input → Movement → Output

Selected agent IDs and a destination site → Scoped rows are locked and saved in a transaction → Updated membership and queued reconciliation.

## Why this shape

A queued job must see committed membership.

## Steps

1. Validate the request and check the destination against the operator role. [api/tacticalrmm/agents/bulk_edit.py:32](../../api/tacticalrmm/agents/bulk_edit.py#L32)
2. Lock authorized agents and reject partial matches. [api/tacticalrmm/agents/bulk_edit.py:53](../../api/tacticalrmm/agents/bulk_edit.py#L53)
3. Save the destination through the model and schedule permissions after commit. [api/tacticalrmm/agents/bulk_edit.py:70](../../api/tacticalrmm/agents/bulk_edit.py#L70)
4. Queue inventory reconciliation after commit. [api/tacticalrmm/core/mesh_inventory_signals.py:62](../../api/tacticalrmm/core/mesh_inventory_signals.py#L62)
5. Compare the reported node and target group before changing a binding. [api/tacticalrmm/core/mesh_inventory.py:224](../../api/tacticalrmm/core/mesh_inventory.py#L224)

## If you change this

- **Hits** Bulk edit, permissions and group reconciliation.
- **Does not hit** This action does not transfer ownership of unrelated nodes.

## Surfaces

Dashboard, Django transaction and inventory worker.

## See

[Asset identity](../objects/inventory/asset.md), [MeshCentral inventory binding](../objects/inventory/mesh.md)

Start at [api/tacticalrmm/agents/bulk_edit.py:32](../../api/tacticalrmm/agents/bulk_edit.py#L32).
