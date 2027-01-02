---
type: process
universe: live
status: verified
verified_on: 2027-01-02
revision: cf08b6b75949777e7668d5173b1603e04bb19a1f
consumes: [../objects/inventory/asset.md, ../objects/delivery/updates.md]
produces: [../objects/delivery/updates.md]
---

# Reconcile an agent check-in

## Input → Movement → Output

An online or version notification → The worker re-reads eligibility and resolves the next step → A hold, a delayed recheck or a dispatch decision.

## Why this shape

A reported version can arrive before the previous hop finishes its health checks.

## Steps

1. Convert the database notification into a task. [api/tacticalrmm/agents/update_listener.py:38](../../api/tacticalrmm/agents/update_listener.py#L38)
2. Re-read policy and check online state and expected version. [api/tacticalrmm/agents/tasks.py:103](../../api/tacticalrmm/agents/tasks.py#L103)
3. Finish matching pending actions before planning another hop. [api/tacticalrmm/agents/tasks.py:118](../../api/tacticalrmm/agents/tasks.py#L118)
4. Delay version events until the candidate can settle. [api/tacticalrmm/agents/tasks.py:127](../../api/tacticalrmm/agents/tasks.py#L127)
5. Dispatch for eligible events only. [api/tacticalrmm/agents/tasks.py:136](../../api/tacticalrmm/agents/tasks.py#L136)

## If you change this

- **Hits** Update groups, bridge progression and pending actions.
- **Does not hit** The listener cannot sign a release or confirm native rollback by itself.

## Surfaces

Notification listener, task worker and endpoint update handler.

## See

[Asset identity](../objects/inventory/asset.md), [Agent update groups](../objects/delivery/updates.md)

Start at [api/tacticalrmm/agents/update_listener.py:38](../../api/tacticalrmm/agents/update_listener.py#L38).
