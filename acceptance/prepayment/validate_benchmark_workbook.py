"""M3 acceptance: the prepayment engine vs FalconBridge's benchmark workbook ("SBA 1991-2026Q2 Loan Performance
Metrics", built from the 2026-06-30 release by Power Query), with every difference explained by recomputation.

The engine runs through the application's own path (webapp.prepayment.release_grid: all eligible loans, every
industry). The benchmark workbook is all-SBA, not industry-matched, so the comparison is with the engine's
all-industry totals and with each industry row.

Each compared cell is classified by the first variant that reproduces the workbook's value to 1e-9 (relative):
  identical    the application engine itself
  M            the same engine fed the workbook's population conventions:
               M-1: the workbook's balance starts in 1991 and omits originations of loans disbursed before 1991,
                    while still subtracting their payoffs and charge-offs;
               M-2: the workbook has no Date-exception rule: every dated event counts in its calendar year and only
                    the 1991-2026 columns limit it (e.g. a loan disbursed in 2028 whose 2005 payoff is counted while
                    its origination is not); the application applies the validated F4 rule
  M+F-13       the same, plus the workbook's import: Power Query types amounts as Int64 (round half to even, whole
               dollars) and reads the CSV files with QuoteStyle.None, so the records with a line break inside a text
               field (identified in the original SBA files given with --original) do not enter the pivot as loans
  F-07         workbook defect: 2026 charge-off columns not summed (the cells are 0, or #DIV/0! for severity)
  F-08         workbook defect: PIF% AL9 (2026 opening balance) sums through 2023, i.e. the 2024 opening balance
  F-09         workbook defect: Liquidated% / LossSeverity AI9:AL9 sum one year short, i.e. the prior year's opening
  F-09b        workbook defect: Liquidated% / LossSeverity row 7 (paid-in-full original $) is 0 for 2025-2026
  F-10         workbook label defect: the pooled AM column sums a different window from its label (on Liquidated% /
               LossSeverity its opening-balance sum also includes the F-09 lagging balances: F-10+F-09)
  derived      a rate cell equal to the workbook's own numerator cell / denominator cell, where those inputs are
               classified above
Anything else is UNEXPLAINED (exit code 1). Defects are confirmed by recomputing the defective formula from the
engine's components; the application never reproduces them.

Usage: validate_benchmark_workbook.py RELEASE BENCHMARK_XLSX OUT.json --original CSV [--original CSV ...]
       [--lender-cert C --lender-name N --lender-state S]
BENCHMARK_XLSX may be a copy without the pivot-cache records (only cached cell values are read).
"""
import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from webapp import prepayment as PP        # noqa: E402
from webapp import generator_bridge as GB  # noqa: E402

S, C = GB.S, GB.GC
YEARS = list(range(1991, 2027))
TOL = 1e-9
KEY_FIELDS = ("LoanStatus", "GrossApproval", "FirstDisbursementDate", "PaidInFullDate", "ChargeOffDate",
              "NaicsDescription")


def rel(a, b):
    return abs(a - b) / max(1.0, abs(b))


def same(a, b):
    return a is not None and b is not None and not isinstance(b, str) and rel(a, b) <= TOL


def _norm_date(t):
    d = PP._date(t)
    return d.isoformat() if d else ""


def split_records(paths):
    """Records of the original SBA files with a line break inside a field. QuoteStyle.None ends the row at the break,
    so the workbook keeps only the fields before it (later fields null); the remainder lines carry no
    FirstDisbursementDate in its column and are filtered out. Returns {record key: [names of the fields kept]}."""
    out = defaultdict(list)
    for p in paths:
        with open(p, encoding="utf-8", errors="replace", newline="") as fh:
            rd = csv.reader(fh)
            h = next(rd)
            ix = {k: i for i, k in enumerate(h)}
            for r in rd:
                br = [i for i, x in enumerate(r) if "\n" in x or "\r" in x]
                if br:
                    key = tuple(_norm_date(r[ix[k]]) if k.endswith("Date") else
                                (str(PP._num(r[ix[k]])) if k == "GrossApproval" else r[ix[k]].strip())
                                for k in KEY_FIELDS)
                    out[key].append({k for k, i in ix.items() if i < br[0]})
    return out


def variant_grids(folder, as_of, splits):
    """Per-industry grids of the two workbook-convention variants, from one pass with the engine's own _add.
    Workbook conventions: no Date-exception rule (every dated event counts in its calendar year; only the sheet's
    1991-2026 columns limit it), and no origination before 1991 in the balance (M-1)."""
    m_grid, w_grid = {}, {}
    pending = {k: list(v) for k, v in splits.items()}
    found = []
    far = date(9999, 12, 31)
    for path in S.source_files(folder):
        f, rd, h = S._reader(path)
        ix = {n: h.index(n) for n in KEY_FIELDS + ("GrossChargeOffAmount",)}
        with f:
            for r in rd:
                if S.exclusion_reason(r[ix["LoanStatus"]], r[ix["FirstDisbursementDate"]]):
                    continue
                n = r[ix["NaicsDescription"]]
                fd = S.parse_date(r[ix["FirstDisbursementDate"]])
                ga, amt = PP._num(r[ix["GrossApproval"]]), PP._num(r[ix["GrossChargeOffAmount"]])
                p, c = PP._date(r[ix["PaidInFullDate"]]), PP._date(r[ix["ChargeOffDate"]])
                st = r[ix["LoanStatus"]].strip()
                for grids in (m_grid, w_grid):
                    gross, coamt, pp, cc, nn = ga, amt, p, c, n
                    if grids is w_grid:
                        gross, coamt = float(round(ga)), float(round(amt))
                        k = tuple(_norm_date(r[ix[x]]) if x.endswith("Date") else
                                  (str(ga) if x == "GrossApproval" else r[ix[x]].strip()) for x in KEY_FIELDS)
                        if pending.get(k):
                            kept = pending[k].pop()
                            found.append((k, sorted(kept & set(KEY_FIELDS + ("GrossChargeOffAmount",)))))
                            if "FirstDisbursementDate" not in kept or "GrossApproval" not in kept:
                                continue                       # row dropped by the workbook's filter
                            pp = p if "PaidInFullDate" in kept else None
                            cc = c if "ChargeOffDate" in kept else None
                            coamt = coamt if "GrossChargeOffAmount" in kept else 0.0
                            nn = n if "NaicsDescription" in kept else "(blank)"
                    g = grids.setdefault(nn, PP.new_grid())
                    PP._add(g, far, fd, gross, pp, cc, coamt, st)
                    if fd.year < 1991:                         # M-1: origination not in the workbook's balance
                        g["orig"][fd.year] -= gross
    return m_grid, w_grid, found


def view(g, as_of):
    return {x["year"]: x for x in PP.rates(g, as_of)["rows"]} if g else {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("release")
    ap.add_argument("workbook")
    ap.add_argument("out")
    ap.add_argument("--original", action="append", default=[])
    ap.add_argument("--lender-cert")
    ap.add_argument("--lender-name")
    ap.add_argument("--lender-state")
    a = ap.parse_args()
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter as L
    release = PP.release_grid(a.release, progress=lambda *_: None)
    as_of = release["as_of_date"]
    ind = release["industries"]
    splits = split_records(a.original)
    m_grid, w_grid, found = variant_grids(a.release, as_of, splits)
    E, M, W = view(PP.add(ind), as_of), view(PP.add(m_grid), as_of), view(PP.add(w_grid), as_of)
    wb = load_workbook(a.workbook, data_only=True, read_only=True)
    cells, counts = [], defaultdict(Counter)

    def put(sheet, ref, key, y, cls, want, e, m, w, note=None):
        counts[sheet][cls] += 1
        if cls != "identical":
            cells.append({"sheet": sheet, "cell": ref, "measure": key, "year": y, "class": cls, "note": note,
                          "workbook": want, "engine": e, "workbook_convention": m, "with_import": w})

    def basic(want, e, m, w):
        if want in (None, "") and e in (None, 0, 0.0):
            return "identical"
        if same(e, want):
            return "identical"
        if same(m, want):
            return "M"
        if same(w, want):
            return "M+F-13"
        return None

    measures = {4: "co_n", 5: "co_amt", 6: "co", 7: "pif", 8: "orig", 9: "opening", 10: "severity",
                11: "liq_rate", 12: "pif_rate"}
    rate_inputs = {10: (5, 6), 11: (6, 9), 12: (7, 9)}
    for sheet in ("PIF%_byNAICS", "Liquidated%_byNAICS", "LossSeverity_byNAICS"):
        ws = wb[sheet]
        block = {4 + i: list(r) for i, r in enumerate(ws.iter_rows(min_row=4, max_row=12, max_col=40, values_only=True))}
        cls_of = {}
        for row, key in measures.items():
            for j, y in enumerate(YEARS):
                col = 3 + j
                want = block[row][col - 1]
                if want is None:
                    continue
                e, m, w = (V.get(y, {}).get(key) for V in (E, M, W))
                cls = basic(want, e, m, w)
                note = None
                if cls is None:
                    if y == 2026 and key in ("co_n", "co_amt", "co") and want == 0:
                        cls, note = "F-07", f"correct value {w}"
                    elif y == 2026 and key == "severity" and want == "#DIV/0!":
                        cls, note = "F-07", f"correct value {w}"
                    elif key == "opening" and sheet.startswith("PIF") and y == 2026 and same(W[2024]["opening"], want):
                        cls, note = "F-08", f"= opening 2024; correct {w}"
                    elif key == "opening" and not sheet.startswith("PIF") and y >= 2023 \
                            and same(W[y - 1]["opening"], want):
                        cls, note = "F-09", f"= opening {y - 1}; correct {w}"
                    elif key == "pif" and not sheet.startswith("PIF") and y >= 2025 and want == 0:
                        cls, note = "F-09b", f"correct value {w}"
                    elif row in rate_inputs:
                        nr, dr = rate_inputs[row]
                        num, den = block[nr][col - 1], block[dr][col - 1]
                        if isinstance(num, (int, float)) and isinstance(den, (int, float)) and den \
                                and same(num / den, want):
                            ins = [cls_of.get((nr, y)), cls_of.get((dr, y))]
                            if all(i is not None and i != "UNEXPLAINED" for i in ins):
                                cls, note = "derived", f"inputs {ins}; correct value {w}"
                if cls is None:
                    cls = "UNEXPLAINED"
                cls_of[(row, y)] = cls
                put(sheet, f"{L(col)}{row}", key, y, cls, want, e, m, w, note)
        # pooled AM column: the window the formula actually sums
        hdr = [c for c in next(ws.iter_rows(min_row=3, max_row=3, max_col=40, values_only=True))]
        last = 2023 if sheet.startswith("PIF") else 2024
        win = range(2000, last + 1)
        sums = {k: sum(W[y][k] for y in win) for k in ("co_n", "co_amt", "co", "pif", "orig", "opening")}
        lagged = not sheet.startswith("PIF")           # F-09: these sheets' row 9 lags from 2023, and AM9 sums it
        if lagged:
            sums["opening"] = sum(W[y - 1]["opening"] if y >= 2023 else W[y]["opening"] for y in win)
        pooled = {4: sums["co_n"], 5: sums["co_amt"], 6: sums["co"], 7: sums["pif"], 8: sums["orig"],
                  9: sums["opening"], 10: sums["co_amt"] / sums["co"], 11: sums["co"] / sums["opening"],
                  12: sums["pif"] / sums["opening"]}
        for row, v in pooled.items():
            want = block[row][38]                      # column AM
            if want is None or isinstance(want, str):
                continue
            label = hdr[38]
            cls = ("F-10+F-09" if lagged and row in (9, 11, 12) else "F-10") if same(v, want) else "UNEXPLAINED"
            put(sheet, f"AM{row}", measures[row], f"pooled {label}", cls, want, v, None, v,
                f"label {label!r}; sums 2000-{last} (workbook conventions"
                + ("; includes the lagging 2023-2024 opening balances)" if lagged and row in (9, 11, 12) else ")"))

    # industry rows (rates; severity from 1991)
    for sheet, key, first_row, last_row in (("PIF%_byNAICS", "pif_rate", 15, 167),
                                            ("Liquidated%_byNAICS", "liq_rate", 15, 167),
                                            ("LossSeverity_byNAICS", "severity", 15, 1174)):
        ws = wb[sheet]
        for r in ws.iter_rows(min_row=first_row, max_row=last_row, max_col=38, values_only=True):
            n = r[0]
            if not n:
                continue
            Ei, Mi, Wi = view(ind.get(n), as_of), view(m_grid.get(n), as_of), view(w_grid.get(n), as_of)
            for j, y in enumerate(YEARS):
                if key != "severity" and y == 1991:
                    continue
                want = r[2 + j]
                e, m, w = (V.get(y, {}).get(key) for V in (Ei, Mi, Wi))
                cls = basic(want, e, m, w)
                if cls is None and y == 2026 and key == "liq_rate" and want == 0:
                    cls = "F-07"
                put(sheet + " industries", f"{n} {y}", key, y, cls or "UNEXPLAINED", want, e, m, w)

    out = {"release": str(a.release), "as_of": as_of.isoformat(), "engine": PP.ENGINE_VERSION,
           "eligible_loans": PP.add(ind)["loans"], "split_records_in_originals": len(splits),
           "split_records_matched_in_release": len(found),
           "counts": {k: dict(v) for k, v in counts.items()}, "differences": cells}
    if a.lender_cert:
        ext = S.extract_bank(a.lender_name, a.lender_state, a.release, cert=a.lender_cert)
        mine = {r[C.F_SECTOR] for r in ext["rows"]}
        sub = defaultdict(Counter)
        for sheet in ("PIF%_byNAICS industries", "Liquidated%_byNAICS industries", "LossSeverity_byNAICS industries"):
            sub[sheet]["compared"] = 0
        rows_in_wb = set()
        for sheet, first_row, last_row in (("PIF%_byNAICS", 15, 167), ("Liquidated%_byNAICS", 15, 167),
                                           ("LossSeverity_byNAICS", 15, 1174)):
            for r in wb[sheet].iter_rows(min_row=first_row, max_row=last_row, max_col=1, values_only=True):
                if r[0] in mine:
                    rows_in_wb.add((sheet, r[0]))
        for c in cells:
            if c["sheet"].endswith("industries") and c["cell"].rsplit(" ", 1)[0] in mine:
                sub[c["sheet"]][c["class"]] += 1
        out["lender"] = {"name": a.lender_name, "cert": a.lender_cert, "eligible_loans": len(ext["rows"]),
                         "industries": len(mine),
                         "industry_rows_in_workbook": {s: sum(1 for x in rows_in_wb if x[0] == s)
                                                       for s in ("PIF%_byNAICS", "Liquidated%_byNAICS",
                                                                 "LossSeverity_byNAICS")},
                         "non_identical_cells_in_lender_industries": {k: dict(v) for k, v in sub.items()}}
    Path(a.out).write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps({k: v for k, v in out.items() if k != "differences"}, indent=1, default=str))
    bad = [c for c in cells if c["class"] == "UNEXPLAINED"]
    for c in bad[:40]:
        print("UNEXPLAINED", c)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
