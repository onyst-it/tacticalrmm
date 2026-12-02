# TacticalRMM inventory and native battery telemetry

TacticalRMM owns client names, device placement, and linked device names and descriptions. MeshCentral supplies Take Control and independent recovery. Use **Remote Background → Terminal** in TacticalRMM for day-to-day shell access. Keep the existing MeshCentral recovery accounts and verify direct sign-in before switching inventory ownership.

## Inventory

- Creating a client creates its MeshCentral agent group, including empty clients.
- Renaming a client updates its bound group in place. A same-name collision is held for review.
- Moving an enrolled device to a new client moves its verified MeshCentral node to that client's group. Site moves within a client keep the same group.
- TacticalRMM saves stable group and node bindings and treats MeshCentral as a destination. The sync leaves MeshCentral-only recovery devices, accounts, permissions, and group policies alone. It retains remote groups and nodes after local deletions so they can still be used for recovery.
- Committed Django model changes dispatch a Celery task promptly. A two-minute reconciliation covers missed events, database-level writes, and devices that report a Mesh node after enrollment.

The feature is off by default. Enable `MESH_INVENTORY_SYNC = True` on the web and Celery services after migrating the schema. Use the existing authenticated MeshCentral service account in the default domain. Stop any external inventory mover when switching to this implementation. The separate legacy MeshCentral user-permission sync is not required for inventory. Keep `TRMM_DISABLE_MESH_SYNC_TASK = True` if existing MeshCentral accounts and permissions are managed independently.

Groups marked `Linked to TacticalRMM client ID <ID>` are adopted by stable ID. For an existing unmarked group, bind the numeric TacticalRMM client ID and the verified MeshCentral group ID once using `python manage.py mesh_inventory --bind-client CLIENT_PK GROUP_ID`. Use `--bind-agent AGENT_PK NODE_ID` for a verified existing node when the agent cannot report one. Run `python manage.py mesh_inventory --sync` for a manual reconciliation.

New devices can be linked automatically when the agent reports its node and the MeshCentral inventory confirms the device in the client's bound group. To use a trusted, access-restricted enrollment group with the standard Mesh installer, set `MESH_INVENTORY_ENROLLMENT_GROUP` to its exact `mesh//…` ID and configure the standard installer to use that group. A missing or ambiguous identity is held for review. This sync does not install or replace an existing Mesh agent. Use the standard deployment or the existing Mesh agent recovery flow when a device genuinely needs its Mesh agent installed.

## Native battery column

An updated TacticalRMM agent reports power and charge directly using the Windows power API, Linux power-supply data, or macOS `pmset`. The authenticated `POST /api/v3/battery/` endpoint accepts only the reporting agent's state and percentage. An agent-only reverse proxy must allow that exact path.

Deploy the migrated backend and compatible dashboard before releasing the new agent builds. Previous agents will display an unavailable status. The Battery column uses one icon with an overlaid percentage and a tooltip showing the power state and last report. MeshCentral supplies no telemetry for this feature.

## Verification before production

Exercise a new client, rename, site change, cross-client move, and a temporary MeshCentral API failure on a private test instance. Confirm that a failed or duplicate identity stays held, that existing recovery access still works, and that both Remote Background and Take Control open from TacticalRMM. Check each platform's native power reporting before fleet-wide rollout.
