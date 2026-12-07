"""M3 acceptance: the prepayment engine vs a lender's GENERATED workbook, recalculated independently by LibreOffice.

The generated workbook's hidden sheets ChgOffs_byNAICs&ChgOffYr and CumPrepayments carry FalconBridge's data-room
formulas, with the approved template corrections (D-1) and the validated F4 Date-exception criteria. LibreOffice
calculates them from the FOIA tab. This script compares every industry row and the Grand Total with the engine run
on the same eligible loans (source_data.extract_bank):
  balance at year-end, paid-in-full $ and count, charge-off original $ / amount / count, paid-in-full rate,
  liquidation rate, severity (1990..2026), and the CumPrepayments vintage shares.
Template-blank Grand Total cells are skipped. Every other difference is a FAIL (exit code 1).

Usage: validate_lender_workbook.py WORKBOOK.xlsx RELEASE --cert C --name N --state S OUT.json [--workdir DIR]
"""
import argparse
import csv
import glob
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from webapp import prepayment as PP        # noqa: E402
from webapp import generator_bridge as GB  # noqa: E402

from openpyxl.utils import column_index_from_string as CI, get_column_letter as L  # noqa: E402

S = GB.S
YEARS = list(range(1990, 2027))
BLOCKS = (("C", "balance_end"), ("AP", "pif"), ("DR", "pif_n"), ("FG", "co"), ("GT", "co_amt"), ("IG", "co_n"),
          ("CC", "pif_rate"), ("JW", "liq_rate"), ("LM", "severity"))
ADDITIVE = {"balance_end", "pif", "pif_n", "co", "co_amt", "co_n"}


def recalc_csv(xlsx, work):
    prof = os.path.join(work, "lo_profile")
    subprocess.run(["soffice", f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to",
                    "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,false,false,false,-1", "--outdir",
                    os.path.join(work, "csv"), str(xlsx)], check=True, capture_output=True, timeout=3600)
    stem = Path(xlsx).stem
    return {f.rsplit("-", 1)[1][:-4]: list(csv.reader(open(f, encoding="utf-8", errors="replace")))
            for f in glob.glob(os.path.join(work, "csv", stem + "-*.csv"))}


def num(t):
    t = (t or "").strip()
    if t == "":
        return None
    pct = t.endswith("%")                              # percent-formatted cells export as "2.78%"
    try:
        v = float(t[:-1] if pct else t.replace(",", ""))
    except ValueError:
        return t
    return v / 100 if pct else v


def close(got, want):
    if want is None:
        return got in (None, 0, 0.0)
    if isinstance(want, str):
        return False
    return got is not None and abs(got - want) <= 1e-9 * max(1.0, abs(want))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workbook")
    ap.add_argument("release")
    ap.add_argument("out")
    ap.add_argument("--cert")
    ap.add_argument("--name", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--workdir")
    a = ap.parse_args()
    work = a.workdir or tempfile.mkdtemp(prefix="prepay_lender_")
    sheets = recalc_csv(a.workbook, work) if not os.path.isdir(os.path.join(work, "csv")) else {
        f.rsplit("-", 1)[1][:-4]: list(csv.reader(open(f, encoding="utf-8", errors="replace")))
        for f in glob.glob(os.path.join(work, "csv", Path(a.workbook).stem + "-*.csv"))}
    co = sheets["ChgOffs_byNAICs&ChgOffYr"]
    cp = sheets["CumPrepayments"]
    ext = S.extract_bank(a.name, a.state, a.release, cert=a.cert)
    rows = ext["rows"]
    as_of = S.parse_date(rows[0]["AsOfDate"])
    by = PP.grid(rows, as_of, key=PP.by_industry)
    compared, fails = 0, []

    def check(row_no, cells, res, grand):
        nonlocal compared
        yr = {r["year"]: r for r in res["rows"]}
        for col, key in BLOCKS:
            for i, y in enumerate(YEARS):
                if key in ("pif_rate", "liq_rate") and i == 0:
                    continue
                c = CI(col) - 1 + i
                want = num(cells[c]) if c < len(cells) else None
                got = yr[y][key] if y in yr else (0.0 if key in ADDITIVE else None)
                if grand and want is None:
                    continue                               # Grand Total cells the template leaves blank
                compared += 1
                if not close(got, want):
                    fails.append({"cell": f"{L(CI(col) + i)}{row_no}", "measure": key, "year": y,
                                  "workbook": want, "engine": got})

    industries = 0
    for k in range(3, len(co)):
        s = co[k][1] if len(co[k]) > 1 else ""
        if not s:
            continue
        industries += 1
        check(k + 1, co[k], PP.rates(by.get(s, PP.new_grid()), as_of, first_year=1990), False)
    check(2, co[1], PP.rates(PP.add(by), as_of, first_year=1990), True)
    missing = sorted(set(by) - {r[1] for r in co[3:] if len(r) > 1})
    # CumPrepayments: industry rows from row 5, vintage shares CE:DN (1991..2026), original $ AR:CA
    cum_compared = 0
    for k in range(4, len(cp)):
        s = cp[k][1] if len(cp[k]) > 1 else ""
        if not s:
            continue
        cum = {c["vintage"]: c for c in PP.cumulative(by.get(s, PP.new_grid()))}
        for i, v in enumerate(range(1991, 2027)):
            orig = num(cp[k][CI("AR") - 1 + i])
            share = num(cp[k][CI("CE") - 1 + i])
            if not orig:
                if v in cum:
                    fails.append({"cell": f"CumPrepayments {s} {v}", "measure": "orig", "workbook": orig,
                                  "engine": cum[v]["orig"]})
                continue
            cum_compared += 1
            if not (close(cum.get(v, {}).get("orig"), orig) and close(cum.get(v, {}).get("cum_pif"), share)):
                fails.append({"cell": f"CumPrepayments {s} {v}", "measure": "cum_pif", "workbook": share,
                              "engine": cum.get(v, {}).get("cum_pif")})
    out = {"workbook": str(a.workbook), "lender": a.name, "cert": a.cert, "as_of": as_of.isoformat(),
           "eligible_loans": len(rows), "industry_rows": industries, "industries_not_in_sheet": missing,
           "chgoffs_cells_compared": compared, "cumprepayments_cells_compared": cum_compared,
           "fails": len(fails), "first_fails": fails[:40]}
    Path(a.out).write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))
    return 1 if fails or missing else 0


if __name__ == "__main__":
    sys.exit(main())
