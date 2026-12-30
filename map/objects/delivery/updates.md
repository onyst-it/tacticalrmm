---
type: object
cluster: delivery
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/agents/update_groups.py
---

# Agent update groups

Agent Updates resolves a matching group into a target and a possible next step.

## Why this shape

A mixed-version fleet can need an intermediate build, a hold or an explicit rollback.

## Shape

Priority, scope and ID break ties. The resolver uses platform, architecture and catalog. Apply checks the reviewed preview.

## Connected to

Joins policy to inventory and approved versions. A source version is only an input.

## If you change this

- **Hits** Group previews, conflicts, bridging and update dispatch.
- **Does not hit** Policy edits do not publish or sign runtime files.

## Surfaces

Operators propose groups. Reconciliation tasks consume the effective policy.

## See

- [api/tacticalrmm/agents/update_groups.py:28](../../../api/tacticalrmm/agents/update_groups.py#L28)
- [api/tacticalrmm/agents/update_groups.py:101](../../../api/tacticalrmm/agents/update_groups.py#L101)
- [api/tacticalrmm/agents/update_groups.py:122](../../../api/tacticalrmm/agents/update_groups.py#L122)
- [api/tacticalrmm/agents/update_groups.py:152](../../../api/tacticalrmm/agents/update_groups.py#L152)
- [api/tacticalrmm/agents/update_group_views.py:168](../../../api/tacticalrmm/agents/update_group_views.py#L168)
- [api/tacticalrmm/agents/update_group_views.py:200](../../../api/tacticalrmm/agents/update_group_views.py#L200)
