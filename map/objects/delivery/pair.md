---
type: object
cluster: delivery
universe: live
status: verified
verified_on: 2026-12-29
revision: ee1090416b186eb01fc18ec8dc12e7ef7af9c1cb
entity: ops/release/pull.py
---

# Application release receipt

The release reader records a pair of tested application candidates in `ready.json`.

## Why this shape

The backend and dashboard can change independently. A review must identify exactly which pair was evaluated.

## Shape

The reader fingerprints the pair. Staging checks that fingerprint and receipt age. The backend payload is restricted to the API tree.

## Connected to

Joins two candidate archives to their reviewed metadata.

## If you change this

- **Hits** Candidate packaging, freshness and staging validation.
- **Does not hit** An accepted pair does not promote endpoint agents.

## Surfaces

The release reader writes a receipt. The site activator verifies it and skips unchanged runtime files.

## See

- [ops/release/pull.py:208](../../../ops/release/pull.py#L208)
- [ops/release/pull.py:228](../../../ops/release/pull.py#L228)
- [ops/release/stage.py:30](../../../ops/release/stage.py#L30)
- [ops/release/stage.py:38](../../../ops/release/stage.py#L38)
- [.github/workflows/ci-tests.yml:103](../../../.github/workflows/ci-tests.yml#L103)
