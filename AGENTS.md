# Tactical RMM backend

Django owns inventory, permissions, policy and operator APIs. The Go NATS service handles endpoint messages. Release tooling pairs tested application artifacts.

| Task | Start here | Stop at |
| --- | --- | --- |
| Understand a feature | [System map](map/AGENTS.md) | The cited source |
| Plan a change | [Change impact](map/effects/CONTEXT.md) | The affected objects and consumers |
| Change or test code | [Development contract](CONTEXT.md) | The relevant checks and review |
| Follow a workflow | [Process index](map/processes/_index.md) | Its output and limits |
| Maintain the map | [Map contract](map/CONTEXT.md) | [Latest map check](map/check.md) |

Use the current request to determine scope. For work spanning forks, check the corresponding consumer and producer contracts. Keep private deployment details outside this repository.
