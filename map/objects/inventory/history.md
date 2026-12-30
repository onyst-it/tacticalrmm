---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/agents/models.py
---

# Activity archive

`AssetActivity` holds the endpoint event history used by Full Activity.

## Why this shape

Event kinds carry distinct access requirements and retained records can outlive a live endpoint query.

## Shape

The archive bounds the day range, filters permitted categories and accepts a cursor. The retention constant caps the window.

## Connected to

Belongs to an agent. Endpoint collection feeds the same archive as other event sources.

## If you change this

- **Hits** Activity kinds, ingestion and pagination.
- **Does not hit** Changing the retention window cannot reconstruct missing history.

## Surfaces

Collection jobs write events. Authorized dashboard views page through them.

## See

- [api/tacticalrmm/agents/models.py:1289](../../../api/tacticalrmm/agents/models.py#L1289)
- [api/tacticalrmm/agents/activity_archive.py:17](../../../api/tacticalrmm/agents/activity_archive.py#L17)
- [api/tacticalrmm/agents/activity_archive.py:92](../../../api/tacticalrmm/agents/activity_archive.py#L92)
- [api/tacticalrmm/agents/asset_views.py:101](../../../api/tacticalrmm/agents/asset_views.py#L101)
- [api/tacticalrmm/agents/asset_views.py:115](../../../api/tacticalrmm/agents/asset_views.py#L115)
