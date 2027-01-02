---
type: process
universe: live
status: verified
verified_on: 2027-01-02
revision: cf08b6b75949777e7668d5173b1603e04bb19a1f
consumes: [../objects/delivery/updates.md]
produces: [../objects/delivery/updates.md]
---

# Verify the agent release catalog

## Input → Movement → Output

An administrator refresh request → One audited Celery job verifies public signed releases → A retained old catalog or an atomically saved verified catalog and status.

## Why this shape

Reloading the policy snapshot cannot discover a new release. Verification runs in the existing application worker with public trust material.

## Steps

1. Authorize an empty request and coalesce outstanding work. [api/tacticalrmm/agents/update_group_views.py:474](../../api/tacticalrmm/agents/update_group_views.py#L474)
2. Claim only the matching queued request. [api/tacticalrmm/agents/update_group_views.py:140](../../api/tacticalrmm/agents/update_group_views.py#L140)
3. Verify the signing certificate, CMS proof, ledger, tag and downloaded runtime hashes. [api/tacticalrmm/agents/owned_updates.py:257](../../api/tacticalrmm/agents/owned_updates.py#L257)
4. Save only a matching completion and preserve immutable historical pins. [api/tacticalrmm/agents/update_group_views.py:175](../../api/tacticalrmm/agents/update_group_views.py#L175)
5. Reconcile through the existing enabled update policy after success. [api/tacticalrmm/agents/tasks.py:148](../../api/tacticalrmm/agents/tasks.py#L148)
6. Merge the verified cache into later snapshots and update decisions. [api/tacticalrmm/agents/owned_updates.py:324](../../api/tacticalrmm/agents/owned_updates.py#L324)

## If you change this

- **Hits** Catalog trust, request status, audit history and automatic target selection.
- **Does not hit** The worker receives no signing key, host command or policy override.

## Surfaces

The private catalog-sync API, Celery worker and [dashboard refresh workflow](https://github.com/onyst-it/tacticalrmm-web/blob/master/src/utils/catalogSync.js). Downloads remain bounded and are never executed. Failed verification retains the last successful catalog. Unsigned CI artifact expiry does not invalidate a signed release.

## See

[Agent update groups](../objects/delivery/updates.md), [check-in reconciliation](reconcile.md), [catalog tests](../../api/tacticalrmm/agents/tests/test_catalog_verification.py) and [queue tests](../../api/tacticalrmm/agents/tests/test_catalog_sync.py).
