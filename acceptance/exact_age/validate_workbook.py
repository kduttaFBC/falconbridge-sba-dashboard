"""Acceptance: webapp.loan_age_exact reproduces FalconBridge's workbook tabs CumPrepay_by_LoanAge / CumChgOff_by_LoanAge
cell by cell (every table: vintage and industry rows, Total, # Loans, Orig. Bal., cumulative %, average CPR / CDR).

Usage: python acceptance/exact_age/validate_workbook.py WORKBOOK.xlsx PERIOD BANK_NAME STATE CERT [HORIZON]
       HORIZON = the workbook's analysis horizon kind (fy2000 for an FY2000-onward workbook; full otherwise).
Reads the workbook's stored (calculated) values; writes nothing. Exit 1 on any difference above 1e-12."""
import math
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from openpyxl import load_workbook                                  # noqa: E402
from webapp import generator_bridge as GB, loan_age_exact as EX      # noqa: E402

MEASURE = (("implied cpr", "cpr"), ("cdr", "cdr"), ("default %", "cum_default"), ("gross charge-off", "cum_gross_co"),
           ("prepayments by", "cum_prepay"))


def tables(ws):
    rows = list(ws.iter_rows(values_only=True))
    out = []
    for i, r in enumerate(rows):
        if len(r) > 3 and r[3] == "Loan age (years) ->":
            title = str(r[0]).lower()
            measure = next((m for t, m in MEASURE if t in title), None)
            group = "vintage" if "by vintage" in title else "industry" if "by industry" in title else None
            ages = rows[i + 1]
            body = []
            for r2 in rows[i + 2:]:
                if r2[0] is None or r2[0] == "":
                    break
                body.append(r2)
            out.append((str(r[0]), measure, group, ages, body))
    return out


def main(argv):
    wbp, period, name, state, cert = argv[:5]
    kind = argv[5] if len(argv) > 5 else "full"
    folder = GB.periods()[period]
    rows = GB.S.extract_bank(name, state, folder, cert=cert)["rows"]
    as_of = GB.period_date(period)
    h = GB.HZ.resolve(kind, as_of)
    rows = GB.HZ.select(rows, h)
    res = EX.lender(rows, as_of, h, by=("total", "vintage", "industry"))
    wb = load_workbook(wbp, read_only=True, data_only=True)
    n = bad = 0
    worst = 0.0
    for sheet in ("CumPrepay_by_LoanAge", "CumChgOff_by_LoanAge"):
        for title, measure, group, ages, body in tables(wb[sheet]):
            if measure is None or group is None:
                print(f"  UNMAPPED TABLE in {sheet}: {title}")
                bad += 1
                continue
            tn = tb = 0
            for r in body:
                key = r[0]
                if key == "Total":
                    g = res["total"]
                else:
                    k2 = int(key) if group == "vintage" and str(key).isdigit() else key
                    g = res[group].get(k2)
                if g is None:
                    g = {"loans": 0, "orig": 0.0, "ages": []}
                by_age = {a["age"]: a for a in g["ages"]}
                checks = [(r[1], g["loans"], "# Loans"), (r[2], g["orig"], "Orig")]
                for j, a in enumerate(ages):
                    if j < 3 or a in (None, ""):
                        continue
                    mine = by_age.get(int(a), {}).get(measure)
                    checks.append((r[j], mine, f"age {a}"))
                for wv, mv, what in checks:
                    tn += 1
                    wnum = isinstance(wv, (int, float)) and not isinstance(wv, bool)
                    if wnum and mv is not None:
                        d = abs(wv - mv) / (1 if what != "Orig" else max(1.0, abs(wv)))
                        worst = max(worst, d)
                        if d > 1e-12:
                            tb += 1
                            if tb <= 3:
                                print(f"  DIFF {sheet} | {title[:50]} | {key} | {what}: workbook {wv} mine {mv}")
                    elif wnum or mv is not None:
                        if not (mv == 0 and wv in (None, "")):
                            tb += 1
                            if tb <= 3:
                                print(f"  DIFF {sheet} | {title[:50]} | {key} | {what}: workbook {wv!r} mine {mv!r}")
            print(f"{sheet} | {title} | rows {len(body)} | cells {tn} | differences {tb}")
            n += tn
            bad += tb
    print(f"TOTAL cells compared {n}, differences {bad}, largest relative difference {worst:.2e}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
