---
type: object
cluster: delivery
universe: live
status: verified
verified_on: 2027-01-02
revision: cf08b6b75949777e7668d5173b1603e04bb19a1f
entity: api/tacticalrmm/agents/update_groups.py
---

# Agent update groups

Agent Updates resolves a matching group into a target and a possible next step.

## Why this shape

A mixed-version fleet can need an intermediate build, a hold or an explicit rollback.

## Shape

Priority, scope and ID break ties. The resolver uses platform, architecture and catalog. Apply checks the reviewed preview. The catalog combines existing trusted pins with the last verified database cache. An administrator can [request catalog verification](../../processes/catalog.md) without changing a group.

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
- [api/tacticalrmm/agents/update_group_views.py:361](../../../api/tacticalrmm/agents/update_group_views.py#L361)
- [api/tacticalrmm/agents/update_group_views.py:407](../../../api/tacticalrmm/agents/update_group_views.py#L407)
- [api/tacticalrmm/agents/owned_updates.py:324](../../../api/tacticalrmm/agents/owned_updates.py#L324)
