# Object records

## Inputs

- Working input is the selected cluster from `../AGENTS.md`.
- Reference inputs are `../_templates/object.md` and `../_meta/schema.md`.

## Process

1. Select the entity a maintainer would search for.
2. Check its source, caller and nearest boundary. Update the record in its owning cluster.
3. Regenerate the index using the [map contract](../CONTEXT.md).

## Outputs

One record per mapped object, grouped by question. Each cluster has a generated index.

## Check

A reviewer follows the source link and confirms one direct effect and one unaffected neighbor.
