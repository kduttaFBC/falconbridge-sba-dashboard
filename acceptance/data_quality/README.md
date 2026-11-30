# Data-quality controls: baseline, independent oracle and regression evidence

Steps 1 and 2 of the Horizon Analysis plan. Scripts are tracked in Git. Their outputs are derived from FOIA data, so they stay git-ignored on disk in this folder:

- `runs/`
- `oracle/`
- `reports/`
- `dev/`
- logs

| Script | Role | Uses application code? |
| --- | --- | --- |
| `oracle.py` | Recomputes the bank blocks, vintages, industry-matched benchmark totals, block membership, data-quality categories and classification discrepancies straight from the release CSVs | **No.** It has its own CSV reading, date parsing, status mapping (template Lookup read with openpyxl), rounding and aggregation |
| `capture.py` | Records the application's results for the matrix: payload leaves, block membership, workbook outcome, formulas, recalculated values, every validation check with its outcome, and provenance | Yes. It captures what the application produces |
| `regress.py` | Compares a run with the oracle, and one run with another, on values, formulas, membership and check outcomes. Expected differences are declared; anything else is reported as unexpected | No |
| `f3_semantics.py` | Evaluates the generator's Validation result and reason formulas in LibreOffice on synthetic cases | Imports only the two formula builders under test |

## Matrix

- **Lenders:** FinWise, US Metro, Shoreham, Wells Fargo SD, Citizens Bank MO, Lendistry, Bank of Hope, Grasshopper, American Bank of Commerce, CenTrust, Preferred Capital BIDCO, Citizens Bank WI.
- **Releases:** 2026-06-30 and 2026-09-30.
- **Thresholds:** $350,000 and $1,250,000.
- **Workbooks:**
    - every lender at 2026-09-30 / $350K;
    - all four combinations for the lenders in `capture.WB_ALL_COMBOS`;
    - Wells Fargo once, to bound run time.

## Baseline defects (preserved, not treated as passes)

- **Generation refused:** Bank of Hope (disbursement year 2028) and American Bank of Commerce (2027) are refused by the generator guard for years after 2026.
- **Silent loan-age errors:** active loans disbursed after the reporting date make Avg. Loan Age a `#VALUE!` (DATEDIF) in Grasshopper and CenTrust at 2026-09-30. In the baseline those checks were reported as neither PASS nor FAIL.

## Reproduce

```
python acceptance/data_quality/oracle.py
python acceptance/data_quality/capture.py --label baseline --workbooks      # on the unmodified commit
python acceptance/data_quality/capture.py --label step2 --workbooks         # after the change
python acceptance/data_quality/regress.py --oracle baseline
python acceptance/data_quality/regress.py --oracle step2 --dq
python acceptance/data_quality/regress.py --before baseline --after step2
python acceptance/data_quality/f3_semantics.py
```
