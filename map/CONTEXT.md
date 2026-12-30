# Maintain the Tactical RMM backend map

## Inputs

- Working inputs are the affected source files and `effects/CONTEXT.md`.
- Reference inputs are `_meta/schema.md`, `_templates/object.md` and `_templates/process.md`.

## Process

1. Select one change route and inspect the cited implementation. Keep the working set to one card and the necessary source excerpts.
2. Review objects before processes. Copy the appropriate template. Record a verified date and a full source commit only after examining the code and its direct consumers.
3. Check the impact route in both directions. Keep source in the existing application layout because build and import paths depend on it. Record only confirmed external interfaces.
4. From the repository root, run `python -I map/_tools/check.py --reindex` after editing cards. To check without rebuilding indexes, omit the flag.

## Outputs

Source-linked cards, generated indexes, change routes and the latest [map verdict](check.md). The map covers the areas in [the catalog](AGENTS.md).

## Check

Run `python -I map/_tools/check.py` from the repository root. Stop on a failed verdict. Recheck affected claims against the code before updating a stale citation.
