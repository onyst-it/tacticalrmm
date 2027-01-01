# Tactical RMM backend system map

A push or merge to master approves the tested application pair for production. Force pushes and deletion of master are blocked, including for admins. Use a revert commit to undo a change. Follow the [master release process](processes/candidate.md) before changing packaging or deployment.

An asset is an `Agent`. Its `agent_id`, database primary key and MeshCentral node ID have separate roles. Agent Updates selects runtime versions. Windows Updates describes OS patches.

| Question | Open |
| --- | --- |
| Inventory, access and history | [inventory](objects/inventory/_index.md) |
| Policies and releases | [delivery](objects/delivery/_index.md) |
| Why does the dashboard wait at sign-in? | [Session probe](objects/inventory/session.md) → [dashboard guard](https://github.com/onyst-it/tacticalrmm-web/blob/master/map/objects/fleet/session.md) |
| Who can read Windows records? | [Viewer roles and audit](objects/inventory/overview.md) → [Overview controls](https://github.com/onyst-it/tacticalrmm-web/blob/master/map/objects/fleet/overview.md) |
| Who confirms a credential change? | [Rotation state](objects/inventory/rotation.md) → [endpoint session checks](https://github.com/onyst-it/rmmagent/blob/master/map/objects/endpoint/guard.md) |
| Can a database change deploy automatically? | [Release receipt](objects/delivery/pair.md) → [migration rehearsal and recovery](processes/candidate.md) |
| How does data move? | [Processes](processes/_index.md) |
| What changes with it? | [Impact routes](effects/CONTEXT.md) |
| What is verified? | [Map check](check.md) and the revision on the relevant card |
| How do I extend this? | [Map contract](CONTEXT.md) and [schema](_meta/schema.md) |

Start with one card, then follow its source link. For example, open [Asset identity](objects/inventory/asset.md). [Repository instructions](../AGENTS.md) cover code changes.
