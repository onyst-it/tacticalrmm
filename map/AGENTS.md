# Tactical RMM backend system map

A push or merge to master approves the tested application pair for production. Force pushes and deletion of master are blocked, including for admins. Use a revert commit to undo a change. Follow the [master release process](processes/candidate.md) before changing packaging or deployment.

An asset is an `Agent`. Its `agent_id`, database primary key and MeshCentral node ID have separate roles. Agent Updates selects runtime versions. Windows Updates describes OS patches.

| Question | Open |
| --- | --- |
| Inventory, access and history | [inventory](objects/inventory/_index.md) |
| Policies and releases | [delivery](objects/delivery/_index.md) |
| How does data move? | [Processes](processes/_index.md) |
| What changes with it? | [Impact routes](effects/CONTEXT.md) |
| What is verified? | [Map check](check.md) and the revision on the relevant card |
| How do I extend this? | [Map contract](CONTEXT.md) and [schema](_meta/schema.md) |

Start with one card, then follow its source link. For example, open [Asset identity](objects/inventory/asset.md). [Repository instructions](../AGENTS.md) cover code changes.
