---
type: object
cluster: delivery
universe: live
status: verified
verified_on: 2027-01-01
revision: 3ff328ec6f28480bebafd3e0c68b682788b70683
entity: ops/release/pull.py
---

# Application release receipt

The release reader records a pair of tested application candidates in `ready.json`.

## Why this shape

The backend and dashboard can change independently. A review must identify exactly which pair was evaluated.

## Shape

The reader fingerprints the pair. Each component records its commit, workflow run, archive digest and build identifier. The API build identifier is its four-part version. The dashboard identifier is the entry script named in the packaged HTML. Compare that filename with the script the browser actually loaded when investigating an outdated dashboard.

Staging requires a matching fingerprint and a receipt less than 30 minutes old. The backend payload is restricted to the API tree.

The migration policy accepts one linear chain in a single app with at most eight new migration files and sixteen nullable scalar fields. The separate exception for accounts 0045 and 0046 requires both reviewed files and their exact hashes. The controller checks the same migration digest at rehearsal and live execution. A later code rollback preserves committed additions and subsequent writes.

## Connected to

A successful pull starts a separate, pinned site activator. It validates the pair and local baseline, skips unchanged files and stops on drift or an attempted fingerprint. Changing the privileged controller in source still requires an independent site review and installation.

## If you change this

- **Hits** Candidate packaging, freshness and staging validation.
- **Does not hit** An accepted pair does not promote endpoint agents.

## Surfaces

Follow the [activation process](../../processes/candidate.md) from readiness through verification. A ready pair can still be waiting for site checks. The controller records acceptance only after verifying the switched files and application health. An unchanged pair needs no switch.

## See

- [ops/release/compatible.py:97](../../../ops/release/compatible.py#L97)
- [ops/release/compatible.py:135](../../../ops/release/compatible.py#L135)
- [ops/release/promote.py:285](../../../ops/release/promote.py#L285)
- [ops/release/promote.py:346](../../../ops/release/promote.py#L346)
- [ops/release/promote.py:358](../../../ops/release/promote.py#L358)
- [ops/release/pull.py:138](../../../ops/release/pull.py#L138)
- [.github/workflows/ci-tests.yml:137](../../../.github/workflows/ci-tests.yml#L137)
- [ops/release/activate.py:28](../../../ops/release/activate.py#L28)
- [ops/release/pull.py:208](../../../ops/release/pull.py#L208)
- [ops/release/pull.py:228](../../../ops/release/pull.py#L228)
- [ops/release/stage.py:30](../../../ops/release/stage.py#L30)
- [ops/release/stage.py:38](../../../ops/release/stage.py#L38)
- [.github/workflows/ci-tests.yml:103](../../../.github/workflows/ci-tests.yml#L103)
