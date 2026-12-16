# CLAUDE.md: FalconBridge SBA FOIA application

Read `ENGINEERING_PRINCIPLES.md` and §1 of `MASTER_EXECUTION_PLAN.md` before changing code. Both apply to every
development and validation session.

## Engineering principles (summary; full text in ENGINEERING_PRINCIPLES.md)

- Use dynamic, configurable, reusable code instead of hardcoded values and narrowly scoped implementations.
- Derive reporting dates, available years, population boundaries and selection limits from the selected dataset (its
  AsOfDate and rows) and the governed methodology. Never use the computer's date in an analytical result.
- Never hardcode current years, maximum periods, lender names, loan counts, financial results or selection values in
  production logic.
- Define each approved rule, methodology, data-quality policy and configuration parameter once, and import it
  everywhere else.
- Keep one criteria model across the lender analysis, benchmark, charts, tables, saved analyses, audit downloads and
  Excel. The only exceptions are approved ones recorded in the master plan.
- When a display parameter does not change the population, reuse the calculated results: no rescan, no benchmark
  recalculation and no data reload.
- Do not duplicate calculations, filters or data loaders.
- New FOIA releases must work without rewriting analytical logic.
- Tests cover future reporting dates, alternative thresholds, unusual populations and unexpected combinations.
- Classify each parameter as user-configurable, governed methodology or dataset-derived (ENGINEERING_PRINCIPLES.md
  §2).
- Saved results record the dataset version, the criteria and the methodology version.
- Do not refactor broadly. Record each hardcoded value or duplicated rule you find in ENGINEERING_PRINCIPLES.md §4,
  and fix it separately unless the current change already touches that code.

## Operating rules

- **No GitHub push, Render change or deployment** without the owner's separate authorization for that step.
- Do not change Render settings, data files or methodology switches. Do not add feature flags. Never modify the
  original FOIA source files.
- Do not weaken assertions, and do not update expected financial values unless the reason for each difference has
  been independently established.
- Implement no business rule that the client or owner has not decided. List open decisions instead.
- Work in a git worktree on its own branch. Never run ad-hoc scripts in a worktree while its test suite runs: the
  isolation tripwire watches `app_data/`.

## Tests (risk-based; ENGINEERING_PRINCIPLES.md §3)

- Do not run the full suite for every change. Identify the changed files and their dependents, run the targeted
  tests, and broaden to integration tests when shared components change.
- Run the full ON and OFF suites only for tier-1 changes: methodology or calculation engines, data integrity,
  persistence, or critical infrastructure.
- Skip full runs for cosmetic or documentation changes. Reuse passing evidence when the tested code and its
  dependencies are unchanged.
- Record what ran, what was excluded and why.


```
TMPDIR=<own dir> FBX_APP_DATA=$(mktemp -d) caffeinate -is <venv>/bin/python -m pytest -q -p no:cacheprovider tests
```

Run the full suite in two configurations, each in its own TMPDIR:
- ON: `FBX_APPROVED_METHODOLOGY=1 FBX_ENABLE_PENDING_METHODOLOGY=1 FBX_CONSOLIDATED_CRITERIA=1`
- OFF: `FBX_APPROVED_METHODOLOGY=0`

Each run takes about 40–45 minutes.
