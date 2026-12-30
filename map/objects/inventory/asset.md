---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/agents/models.py
---

# Asset identity

The dashboard asset is a Django `Agent`.

## Why this shape

Site membership connects an endpoint to its client and access scope. Hostnames can change.

## Shape

The external agent ID is unique. The site is a foreign key. Enrollment validates intake separately.

## Connected to

Joins the site and the agent account. Bulk edits resolve the external IDs before locking rows.

## If you change this

- **Hits** Enrollment, scoped lists and site moves.
- **Does not hit** A MeshCentral node ID cannot replace an agent ID.

## Surfaces

Installer registration writes the record. Operators and API clients read it.

## See

- [api/tacticalrmm/agents/models.py:75](../../../api/tacticalrmm/agents/models.py#L75)
- [api/tacticalrmm/agents/models.py:92](../../../api/tacticalrmm/agents/models.py#L92)
- [api/tacticalrmm/agents/models.py:134](../../../api/tacticalrmm/agents/models.py#L134)
- [api/tacticalrmm/apiv3/views.py:571](../../../api/tacticalrmm/apiv3/views.py#L571)
