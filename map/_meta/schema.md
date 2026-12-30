# System map record format

Use lower-case kebab-case filenames. Each card has YAML front matter, one descriptive heading and a direct source link. Relative Markdown links start at the card. Citation labels use repository-relative path and line number. An object’s `entity` also starts at the repository root.

- `type` is `object` or `process`. An object belongs to one cluster. Processes list `consumes` and `produces` as relative paths to object cards.
- `universe` is `live` for wired source, `leftover` for a retained alternate path or `ghost` for an unwired reference. Live describes source wiring only.
- `status` starts as `stub`. Mark changed claims `stale` until reviewed. A `verified` card needs `verified_on` (ISO date), `revision` (full Git commit) and source citations. The checker flags changed cited files. Use a clone containing the recorded revisions.
- **Hits** gives direct effects. **Does not hit** identifies a tempting but incorrect inference. Keep links to the implementation instead of copying it. Store private host configuration outside the map.

The [ICM Architect system map](https://github.com/RinDig/icm-architect/blob/8bc2f5610d3843b3ffa31a142effe6b6337fef3c/references/system-map.md) supplies this structure. The adapted templates, index and link tools retain their [MIT notice](../_tools/LICENSE). The local tools check both entry files and support index comparisons. The check covers map structure and source references. Test results and operational approvals live separately.
