# Workstream Registry

Single source of truth for active workstream threads. Replace the two example rows below with your real workstreams.
Every row needs a unique `Prefix` (used in that workstream's IDs: `ST-01`, `ST-D01`, `ST-Q1`, `ST-REG-001`) and a folder
holding all seven workstream files. `check_records.sh` fails on a missing file, a duplicate slug or prefix, or a
`records/workstreams/` folder that is not listed here.

| Slug | Prefix | Workstream | Status | Thread ID | Controlling Baseline | Repo Folder | External Media Folder |
|---|---|---|---|---|---|---|---|
| `example-store` | `ST` | Example Online Store | Template | `TBD (create on launch)` | `UNVERIFIED (extract via Template B)` | `records/workstreams/example-store/` | `CloudDrive/Project-Chat-Records/example-store/` |
| `example-podcast` | `POD` | Example Podcast | Template | `TBD (create on launch)` | `UNVERIFIED (extract via Template B)` | `records/workstreams/example-podcast/` | `CloudDrive/Project-Chat-Records/example-podcast/` |
