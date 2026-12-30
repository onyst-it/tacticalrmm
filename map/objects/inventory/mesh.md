---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/core/mesh_inventory.py
---

# MeshCentral inventory binding

A TRMM client maps to a Mesh group, while a verified binding connects an agent to one node.

## Why this shape

A matching display name alone cannot prove node ownership.

## Shape

Reconciliation checks client group, canonical node ID, collisions and prior bindings. A missing node can leave reconciliation waiting.

## Connected to

Joins an agent through its site to its client. Signals enqueue work after commit.

## If you change this

- **Hits** Client and site moves, node conflicts and group reconciliation.
- **Does not hit** A successful binding does not prove an interactive control session.

## Surfaces

Django signals schedule the inventory worker. It reads MeshCentral inventory.

## See

- [api/tacticalrmm/core/mesh_inventory.py:224](../../../api/tacticalrmm/core/mesh_inventory.py#L224)
- [api/tacticalrmm/core/mesh_inventory.py:234](../../../api/tacticalrmm/core/mesh_inventory.py#L234)
- [api/tacticalrmm/core/mesh_inventory.py:245](../../../api/tacticalrmm/core/mesh_inventory.py#L245)
- [api/tacticalrmm/core/mesh_inventory_signals.py:62](../../../api/tacticalrmm/core/mesh_inventory_signals.py#L62)
- [api/tacticalrmm/core/tasks.py:772](../../../api/tacticalrmm/core/tasks.py#L772)
