---
type: object
cluster: delivery
universe: live
status: verified
verified_on: 2027-01-01
revision: fbd89ffeb6df679dc5521bafa7438fbf99fa9700
entity: ops/release/pull.py
---

# Application release receipt

The release reader records a pair of tested application candidates in `ready.json`.

## Why this shape

The backend and dashboard can change independently. A review must identify exactly which pair was evaluated.

## Shape

The reader fingerprints the pair. Staging checks that fingerprint and receipt age. The backend payload is restricted to the API tree.

For compatible additions, the controller records a separate digest of the migration sources in the protected attempt directory. Both rehearsal and live execution must return that digest. The previous application stays compatible with the committed columns if the code rolls back.

## Connected to

A successful pull starts a separate, pinned site activator. It validates the pair and local baseline, skips unchanged files and stops on drift or an attempted fingerprint. Changing the privileged controller in source still requires an independent site review and installation.

## If you change this

- **Hits** Candidate packaging, freshness and staging validation.
- **Does not hit** An accepted pair does not promote endpoint agents.

## Surfaces

The release reader writes a receipt. The site activator verifies it and skips unchanged runtime files.

## See

- [ops/release/compatible.py:97](../../../ops/release/compatible.py#L97)
- [ops/release/promote.py:285](../../../ops/release/promote.py#L285)

- [.github/workflows/ci-tests.yml:137](../../../.github/workflows/ci-tests.yml#L137)
- [ops/release/activate.py:28](../../../ops/release/activate.py#L28)
- [ops/release/pull.py:208](../../../ops/release/pull.py#L208)
- [ops/release/pull.py:228](../../../ops/release/pull.py#L228)
- [ops/release/stage.py:30](../../../ops/release/stage.py#L30)
- [ops/release/stage.py:38](../../../ops/release/stage.py#L38)
- [.github/workflows/ci-tests.yml:103](../../../.github/workflows/ci-tests.yml#L103)
