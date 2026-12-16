# FalconBridge SBA FOIA application: engineering principles

Established by the product owner on 16 December 2026. They apply to every development and validation session.
They sit alongside the governing rules in `MASTER_EXECUTION_PLAN.md` §1 and do not relax any of them.

## 1. Principles

1. **Derive values from the dataset and the governed methodology.** Reporting dates, available years, population
   boundaries and selection limits come from the selected FOIA release (its AsOfDate and its rows) and from the
   approved rules. Never use the computer's current date in an analytical result.
2. **No hardcoded results or selections in production logic.** This covers current years, maximum historical periods,
   lender names, loan counts, financial results and user selection values. Fixed values may appear in tests and
   fixtures. A governed constant, such as the 2006 reliability floor, is defined once (principle 3).
3. **Centralize approved rules.** Each business rule, financial methodology, data-quality policy and configuration
   parameter is defined in one place. Other modules import it; they do not restate it.
4. **One criteria model.** The lender analysis, SBA benchmark, charts, tables, saved analyses, audit downloads and
   Excel outputs all use the same criteria. The only exceptions are methodological exceptions that have been
   explicitly approved and are recorded in the master execution plan.
5. **Reuse calculated results for display parameters.** If a parameter does not change the loan population, changing
   it must not rescan loans, recalculate the benchmark or reload FOIA data. Example: N for the Average Implied CPR.
6. **No duplicated financial calculations, filters or data loaders** across components.
7. **New FOIA releases need no analytical rewrites.** A new release folder, and therefore a later reporting date,
   must work without code changes.
8. **Test what is not true today.** Automated tests include future reporting dates, alternative thresholds, unusual
   populations and unexpected combinations of criteria.
9. **Classify every parameter** as one of the three types in §2, and document which type it is.
10. **Reproducibility.** Every saved result records the dataset version, the selected criteria and the version of the
    methodology that produced it.

Do not start a broad refactoring to meet these principles. When normal development finds a hardcoded value or a
duplicated rule, record it in §4 and fix it as separately prioritised work. The exception is code that the current
change already touches.

## 2. Types of parameter

| Type | What it is | Who changes it | Examples |
|---|---|---|---|
| **User-configurable criteria** | Chosen on the page; recorded in links and saved analyses | The user | Lender, FOIA release, analysis horizon (preset or custom dates), threshold, loan segment, N/A option, N of the Average Implied CPR |
| **Governed methodology parameters** | Approved rules, each defined once in code with its decision reference | Client or owner decision, recorded in `MASTER_EXECUTION_PLAN.md` | Minimum N of 2 (`implied_cpr.N_MIN`); preset horizon lengths (`implied_cpr.HORIZON_YEARS`); FY2000 benchmark floor; F-006 date-order exclusion; geometric average formula (C-11) |
| **Pending decision (implemented provisionally)** | Applied in code, disclosed on the page, but NOT recorded as a client or owner decision | Needs an explicit decision recorded in `MASTER_EXECUTION_PLAN.md` | The 2006 floor for paid-in-full dates (`prepayment.PIF_DATES_RELIABLE_FROM`): introduced by the developer on 6 Dec 2026 as data-quality handling of open decision U-6 (no PaidInFullDate before May 2005); the owner directed its disclosure and verification on 15 Dec 2026; no client approval is recorded. It limits the Annual Implied CPR years and the maximum N (Full history / FY2000 onward: 2006 to the last completed year) |
| **Dataset-derived values** | Calculated from the selected release at run time; never typed in | Nobody: they follow the data | AsOfDate; whether the last year is partial; the last completed calendar year; the years with a rate; the maximum N; eligible loan counts |

## 3. Risk-based testing and test impact analysis (owner, 16 December 2026)

Do not run the entire regression suite automatically for every change. Choose tests by risk, and record why.

1. **Identify the impact.** List the modified files and functions, and the modules that import them, directly or
   through other modules (`git diff --name-only <base>`, then the import graph).
2. **Map the impact to tests.** Use the tests that import or exercise the affected modules, plus the tests named in
   §3.1 for the affected area.
3. **During development,** run the targeted tests for the change.
4. **When a shared component changes,** run the broader integration tests for it: the page routes (`tests/test_webapp.py`,
   `test_saved_*`), Compare Lenders, and the audit-download and workbook tests that use it.
5. **Run the full regression suite, ON and OFF configurations, when any tier-1 area changes:**
   - a financial methodology or a shared calculation engine (prepayment, benchmark, population, static pool,
     implied CPR, eligibility, data quality, horizon/criteria, the generator);
   - data integrity (exclusion rules, source reading, F-006, caches and cache versions);
   - persistence (saved analyses, the job and workbook pipeline, audit downloads);
   - critical infrastructure (app start-up, authentication, the memory guard, locking, settings and switches).
6. **Do not rerun the full suite for isolated changes:** cosmetic changes (CSS, wording with no logic change) or
   documentation. Run the tests that check that text, or none, and say so.
7. **Reuse evidence.** If neither the tested code nor its dependencies changed since a passing run (the same git
   blobs for those files), cite that run instead of repeating it. State the commit and the files compared.
8. **Record the rationale** in the readiness report: what changed, which tier it is, which tests ran, which were
   excluded and why, and which evidence was reused.

### 3.1 Starting map of areas to tests (extend it as it is used)

| Area (modules) | Tier | Targeted tests |
|---|---|---|
| Implied CPR, Annual Implied CPR (`implied_cpr.py`) | 1 | test_annual_cpr, test_average_n_input, test_implied_cpr |
| Prepayment engine (`prepayment.py`, `sba_sources.py`) | 1 | test_prepayment*, test_annual_cpr, test_date_order_exclusion |
| Population, criteria, horizon (`population.py`, `horizon.py`, `analysis.py`) | 1 | test_saved_horizon, test_saved_criteria_basis, test_consolidated*, test_lock_order |
| Static pool and loan age (`static_pool.py`, `loan_age*.py`, `benchmark_*`) | 1 | test_webapp (static pool), test_loan_age*, test_benchmark_analysis |
| Saved analyses (`saved.py`) | 1 | test_saved_*, test_methodology_release |
| Dashboard template and page script (`dashboard.html`) | 2 | test_webapp page tests, test_loan_age_dashboard, plus the tests of the cards touched |
| CSS and static assets; documentation | 3 | none, or a text check; give the reason |

### 3.2 Automating it (incremental; nothing built yet)

1. A script (`tests/select_tests.py`) that takes `git diff` against the base, follows the import graph with `ast`, and
   prints the selected test files, the tier and the reason, using §3.1 as overrides.
2. A record of evidence: for each suite run, the commit, configuration, result and the blob hashes of the files it
   covered, so step 7 can be checked mechanically.
3. Later, function-level mapping from coverage contexts (`pytest --cov --cov-context=test`, refreshed periodically).
4. **CI.** About 38 of the 44 test files need the FOIA release data or the confidential template, which must never be
   in Git or on GitHub-hosted runners. GitHub Actions can run the data-independent tests on every push. Running the
   full suites in CI needs a self-hosted runner with the protected data, which is an owner decision on security and
   cost.

## 4. Register of hardcoded values and duplicated logic (found during development; fix separately)

| # | Found | Where | Issue | Status |
|---|---|---|---|---|
| H-1 | 2026-12-16 | `webapp/implied_cpr.py` `FIRST_RELIABLE_YEAR = 2006` | Restated `prepayment.PIF_DATES_RELIABLE_FROM` | Fixed in the N-input release: it now imports that constant |
| H-2 | 2026-12-16 | `webapp/static_pool.py` and `webapp/loan_age_exact.py`, both `PIF_DATES_FROM = 2005` | The same governed date is defined twice | Open |
| H-3 | 2026-12-16 | Threshold chips: `webapp/app.py` `CHIPS` (5 values) and `dashboard.html` (4 values, written into the template) | Two different lists of the same user choices | Open |
| H-4 | 2026-12-16 | FY2000 floor `"1999-10-01"` in `traceability.py`, `audit_export.py`, `insights.py`, `compare.py` and `dashboard.html` | One governed date written in several places | Open |
| H-5 | 2026-12-16 | `implied_cpr.HORIZON_YEARS` against `bank_workbook_generator/horizon.py` | Preset horizon lengths are defined in two places | Open |
| H-6 | 2026-12-16 | `analysis.static_pool` `default_vintages` / `band_labels` | Existed only for the removed Static Pool charts | Removed in the N-input release |
| H-7 | 2026-12-16 | `webapp/implied_cpr.py` / `prepayment.py` 2006 floor | Documented above as governed although U-6 is still open; corrected to "pending decision" | Wording corrected; decision open |
