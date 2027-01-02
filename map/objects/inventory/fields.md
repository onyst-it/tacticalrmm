---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2027-01-01
revision: 7509483ff87fdb5ffb118b45e84f4fa76ea1596f
entity: api/tacticalrmm/apiv3/asset_fields.py
---

# Field writeback

`AssetFields` dispatches requests from the authenticated Windows endpoint.

## Why this shape

The server must enforce field permissions even when a caller skips the dashboard form.

## Shape

The handler locks the endpoint. Custom values require per-field opt-in and protected names are rejected. Dedicated operations have separate payloads.

The legacy rotation request at [api/tacticalrmm/apiv3/asset_fields.py:240](../../../api/tacticalrmm/apiv3/asset_fields.py#L240) can report a pending change to an authorized caller. It returns HTTP 409 when no work is pending. It cannot set or change a deadline.

## Connected to

Joins field definitions to per-agent values. The operator form owns the opt-in setting.

## If you change this

- **Hits** Agent module requests, validation and field permissions.
- **Does not hit** Generic updates do not grant access to protected records.

## Surfaces

Endpoint transport submits requests. The API returns a result and count for ordinary changes.

## See

- [api/tacticalrmm/apiv3/asset_fields.py:275](../../../api/tacticalrmm/apiv3/asset_fields.py#L275)
- [api/tacticalrmm/apiv3/asset_fields.py:282](../../../api/tacticalrmm/apiv3/asset_fields.py#L282)
- [api/tacticalrmm/apiv3/asset_fields.py:129](../../../api/tacticalrmm/apiv3/asset_fields.py#L129)
- [api/tacticalrmm/apiv3/asset_fields.py:298](../../../api/tacticalrmm/apiv3/asset_fields.py#L298)
- [api/tacticalrmm/agents/models.py:1360](../../../api/tacticalrmm/agents/models.py#L1360)
