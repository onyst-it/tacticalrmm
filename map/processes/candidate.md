---
type: process
universe: live
status: verified
verified_on: 2027-01-02
revision: 87281de9592980bf97564ffbac4a32ba0a741c16
consumes: [../objects/delivery/pair.md]
produces: [../objects/delivery/pair.md]
---

# Prepare an application pair

## Input → Movement → Output

Successful backend and dashboard candidates → The reader verifies the candidates and computes a fingerprint → A time-limited readiness receipt.

## Why this shape

Cached packages alone must never authorize a deployment.

## Steps

1. Package the API subtree for the backend candidate. [.github/workflows/ci-tests.yml:103](../../.github/workflows/ci-tests.yml#L103)
2. Resolve and validate a component candidate. [ops/release/pull.py:143](../../ops/release/pull.py#L143)
3. Withdraw the old readiness marker before evaluating the pair. [ops/release/pull.py:208](../../ops/release/pull.py#L208)
4. Write a new receipt after validation. [ops/release/pull.py:229](../../ops/release/pull.py#L229)
5. Check the expected fingerprint and freshness when reading the receipt. [ops/release/stage.py:30](../../ops/release/stage.py#L30)
6. Check the pinned activator for application drift and identical bytes. [ops/release/activate.py:35](../../ops/release/activate.py#L35)
7. Recheck both GitHub masters before applying a changed pair. [ops/release/activate.py:18](../../ops/release/activate.py#L18)
8. Respect the site hold and the workload and deployment locks before starting a bounded switch. [ops/release/activate.py:72](../../ops/release/activate.py#L72)
9. Classify new migrations. Permit only the pinned role pair or a bounded chain of nullable field additions. [ops/release/compatible.py:97](../../ops/release/compatible.py#L97)
10. Rehearse the approved plan on a restored copy before arming recovery. [ops/release/promote.py:285](../../ops/release/promote.py#L285)
11. Through the separately installed site adapter, record pause intent and warm-drain the scheduler and worker using pinned container identities. [ops/release/drain.py:167](../../ops/release/drain.py#L167)
12. Apply the same plan transactionally through the previous Django environment. [ops/release/compatible.py:139](../../ops/release/compatible.py#L139)
13. Verify the migration receipt before swapping code and check health before accepting. [ops/release/promote.py:331](../../ops/release/promote.py#L331)
14. Resume only originally running containers after any pending warm stop finishes, then require the targeted worker's queue response. [ops/release/drain.py:259](../../ops/release/drain.py#L259) [ops/release/drain.py:220](../../ops/release/drain.py#L220)
15. On failure restore the previous application files and preserve any committed additive schema. The recovery hook warm-restarts the restored worker code even after a prior normal resume, preserving its original state and one shared deadline. [ops/release/promote.py:193](../../ops/release/promote.py#L193) [ops/release/drain.py:298](../../ops/release/drain.py#L298)

## If you change this

- **Hits** Release ZIP layout, paired metadata and staging tests.
- **Does not hit** The unprivileged reader cannot write application files. The separate activator independently checks the master pair.

## Surfaces

Build workflow, isolated reader and site activator. The master push authorizes activation after validation.

The optional pinned drain helper persists protected recovery state before container changes. A client timeout leaves the daemon's TERM shutdown pending rather than forcing a kill. The private adapter must preserve legacy recovery explicitly and mark intent before invoking the helper. Neither application ZIPs nor a master push can install this privileged helper.

## See

[Application release receipt](../objects/delivery/pair.md)

Start at [.github/workflows/ci-tests.yml:103](../../.github/workflows/ci-tests.yml#L103).
