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
duplicated rule, record it in §3 and fix it as separately prioritised work. The exception is code that the current
change already touches.

## 2. Types of parameter

| Type | What it is | Who changes it | Examples |
|---|---|---|---|
| **User-configurable criteria** | Chosen on the page; recorded in links and saved analyses | The user | Lender, FOIA release, analysis horizon (preset or custom dates), threshold, loan segment, N/A option, N of the Average Implied CPR |
| **Governed methodology parameters** | Approved rules, each defined once in code with its decision reference | Client or owner decision, recorded in `MASTER_EXECUTION_PLAN.md` | Reliability floor for paid-in-full dates (`prepayment.PIF_DATES_RELIABLE_FROM`, 2006); minimum N of 2 (`implied_cpr.N_MIN`); preset horizon lengths (`implied_cpr.HORIZON_YEARS`); FY2000 benchmark floor; F-006 date-order exclusion; geometric average formula (C-11) |
| **Dataset-derived values** | Calculated from the selected release at run time; never typed in | Nobody: they follow the data | AsOfDate; whether the last year is partial; the last completed calendar year; the years with a rate; the maximum N; eligible loan counts |

## 3. Register of hardcoded values and duplicated logic (found during development; fix separately)

| # | Found | Where | Issue | Status |
|---|---|---|---|---|
| H-1 | 2026-12-16 | `webapp/implied_cpr.py` `FIRST_RELIABLE_YEAR = 2006` | Restated `prepayment.PIF_DATES_RELIABLE_FROM` | Fixed in the N-input release: it now imports that constant |
| H-2 | 2026-12-16 | `webapp/static_pool.py` and `webapp/loan_age_exact.py`, both `PIF_DATES_FROM = 2005` | The same governed date is defined twice | Open |
| H-3 | 2026-12-16 | Threshold chips: `webapp/app.py` `CHIPS` (5 values) and `dashboard.html` (4 values, written into the template) | Two different lists of the same user choices | Open |
| H-4 | 2026-12-16 | FY2000 floor `"1999-10-01"` in `traceability.py`, `audit_export.py`, `insights.py`, `compare.py` and `dashboard.html` | One governed date written in several places | Open |
| H-5 | 2026-12-16 | `implied_cpr.HORIZON_YEARS` against `bank_workbook_generator/horizon.py` | Preset horizon lengths are defined in two places | Open |
| H-6 | 2026-12-16 | `analysis.static_pool` `default_vintages` / `band_labels` | Existed only for the removed Static Pool charts | Removed in the N-input release |
