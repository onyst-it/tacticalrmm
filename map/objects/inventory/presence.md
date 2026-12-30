---
type: object
cluster: inventory
universe: live
status: verified
verified_on: 2026-12-29
revision: b2f24a7f6b13c10c8aa3644a30eff2b1c35c130f
entity: api/tacticalrmm/agents/models.py
---

# Live device status

Live status combines `Agent.status` with separately reported power data.

## Why this shape

A new heartbeat and a new battery reading can arrive independently.

## Shape

The Go receiver handles hello and agent info. Django stores battery status and projects it into the live response.

## Connected to

Joins the stored agent row to its dashboard projection.

## If you change this

- **Hits** Last-seen, online state and battery display.
- **Does not hit** Refreshing live rows does not fetch the activity archive.

## Surfaces

The NATS receiver and reporting API write data. Visible dashboard rows read it.

## See

- [api/tacticalrmm/agents/models.py:293](../../../api/tacticalrmm/agents/models.py#L293)
- [api/tacticalrmm/apiv3/views.py:110](../../../api/tacticalrmm/apiv3/views.py#L110)
- [api/tacticalrmm/agents/asset_views.py:32](../../../api/tacticalrmm/agents/asset_views.py#L32)
- [natsapi/svc.go:69](../../../natsapi/svc.go#L69)
- [natsapi/svc.go:108](../../../natsapi/svc.go#L108)
