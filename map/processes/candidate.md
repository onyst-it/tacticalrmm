---
type: process
universe: live
status: verified
verified_on: 2026-12-29
revision: ee1090416b186eb01fc18ec8dc12e7ef7af9c1cb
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

## If you change this

- **Hits** Release ZIP layout, paired metadata and staging tests.
- **Does not hit** The unprivileged reader cannot write application files. The separate activator independently checks the master pair.

## Surfaces

Build workflow, isolated reader and site activator. The master push authorizes activation after validation.

## See

[Application release receipt](../objects/delivery/pair.md)

Start at [.github/workflows/ci-tests.yml:103](../../.github/workflows/ci-tests.yml#L103).
