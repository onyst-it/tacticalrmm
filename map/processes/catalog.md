---
type: process
universe: live
status: verified
verified_on: 2027-01-02
revision: dd700ede51ff757414de7451022fff4cdce771b1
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
3. Fetch the same GitHub release's fixed `release-proof.p7m` asset and verify its metadata, size and digest, then check the pinned CMS signer, ledger, source tag and runtime hashes. [api/tacticalrmm/agents/owned_updates.py:246](../../api/tacticalrmm/agents/owned_updates.py#L246) [api/tacticalrmm/agents/owned_updates.py:286](../../api/tacticalrmm/agents/owned_updates.py#L286)
4. Save only a matching completion and preserve immutable historical pins. [api/tacticalrmm/agents/update_group_views.py:175](../../api/tacticalrmm/agents/update_group_views.py#L175)
5. Reconcile through the existing enabled update policy after success. [api/tacticalrmm/agents/tasks.py:148](../../api/tacticalrmm/agents/tasks.py#L148)
6. Merge the verified cache into later snapshots and update decisions. [api/tacticalrmm/agents/owned_updates.py:353](../../api/tacticalrmm/agents/owned_updates.py#L353)

## If you change this

- **Hits** Catalog trust, request status, audit history and automatic target selection.
- **Does not hit** The worker receives no signing key, host command or policy override.

## Surfaces

The private catalog-sync API, Celery worker and [dashboard refresh workflow](https://github.com/onyst-it/tacticalrmm-web/blob/master/src/utils/catalogSync.js). Receipt and runtime downloads use GitHub release assets rather than the application's public origin. Downloads remain bounded and are never executed. Failed verification retains the last successful catalog. Unsigned CI artifact expiry does not invalidate a signed release. Previously trusted versions do not require a newly added receipt asset.

## See

[Agent update groups](../objects/delivery/updates.md), [check-in reconciliation](reconcile.md), [catalog tests](../../api/tacticalrmm/agents/tests/test_catalog_verification.py) and [queue tests](../../api/tacticalrmm/agents/tests/test_catalog_sync.py).
