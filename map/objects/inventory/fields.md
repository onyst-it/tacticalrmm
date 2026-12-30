---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/apiv3/asset_fields.py
---

# Field writeback

`AssetFields` dispatches requests from the authenticated Windows endpoint.

## Why this shape

The server must enforce field permissions even when a caller skips the dashboard form.

## Shape

The handler locks the endpoint. Custom values require per-field opt-in and protected names are rejected. Dedicated operations have separate payloads.

## Connected to

Joins field definitions to per-agent values. The operator form owns the opt-in setting.

## If you change this

- **Hits** Agent module requests, validation and field permissions.
- **Does not hit** Generic updates do not grant access to protected records.

## Surfaces

Endpoint transport submits requests. The API returns a result and count for ordinary changes.

## See

- [api/tacticalrmm/apiv3/asset_fields.py:281](../../../api/tacticalrmm/apiv3/asset_fields.py#L281)
- [api/tacticalrmm/apiv3/asset_fields.py:288](../../../api/tacticalrmm/apiv3/asset_fields.py#L288)
- [api/tacticalrmm/apiv3/asset_fields.py:129](../../../api/tacticalrmm/apiv3/asset_fields.py#L129)
- [api/tacticalrmm/apiv3/asset_fields.py:304](../../../api/tacticalrmm/apiv3/asset_fields.py#L304)
- [api/tacticalrmm/agents/models.py:1360](../../../api/tacticalrmm/agents/models.py#L1360)
