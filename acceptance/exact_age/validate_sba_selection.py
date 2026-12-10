"""Independent validation of the exact loan-age SBA benchmark selections (and the lender totals) against the
application (analysis.exact_tables). This script shares NO code with webapp/population.py or loan_age_exact.py: it
reads the FOIA CSV files itself, applies the population rule, the approval window, the industry choice and the N/A
option itself, and evaluates the workbook formulas literally, loan by loan and age by age:
  den(k) = sum GrossApproval where (AsOf - FD)/365.25 >= k;  prepay(k) adds (PIF - FD)/365.25 <= k; default(k) and
  gross charge-off(k) add (ChargeOff - FD)/365.25 <= k;  CPR/CDR = 1 - (1 - cum)^(1/k).
Usage: python acceptance/exact_age/validate_sba_selection.py PERIOD   (exit 1 on any difference above 1e-12)"""
import csv
import glob
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from webapp import analysis as AN, generator_bridge as GB     # noqa: E402  (application under test: results only)

SELECTIONS = [  # (lender name, state, horizon kind, (start, end) for custom, industries, include N/A)
    ("United Business Bank", "CA", "full", None, "matched", False),
    ("United Business Bank", "CA", "fy2000", None, "all", True),
    ("United Business Bank", "CA", "fy2000", None, "matched", False),
    ("United Business Bank", "CA", "fy2000", None, "matched", True),
    ("United Business Bank", "CA", "10y", None, "matched", True),
    ("United Business Bank", "CA", "custom", ("2005-01-01", "2015-12-31"), "all", False),
    ("Bank of Hope", "CA", "full", None, "matched", False),
    ("Bank of Hope", "CA", "5y", None, "all", True),
    ("FinWise Bank", "UT", "fy2000", None, "matched", True),
    ("FinWise Bank", "UT", "20y", None, "matched", False),
]
KMAX = 45


def pdate(t):
    t = t.strip()
    if not t:
        return None
    if "/" in t:
        m, d, y = t.split("/")
        return date(int(y), int(m), int(d))
    return date.fromisoformat(t[:10])


def load(folder):
    loans = []
    for f in sorted(glob.glob(str(Path(folder) / "*.csv"))):
        if "FOIA" not in Path(f).name:
            continue
        with open(f, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                st = r["LoanStatus"].strip()
                if st == "" or st == "CANCLD" or not r["FirstDisbursementDate"].strip():
                    continue
                try:
                    ad = pdate(r["ApprovalDate"])
                except ValueError:
                    ad = None
                loans.append((r["BankName"], r["BankState"], r["BankFDICNumber"].strip().lstrip("0"), ad,
                              r["NaicsDescription"].strip() or "N/A", pdate(r["FirstDisbursementDate"]),
                              pdate(r["PaidInFullDate"]), pdate(r["ChargeOffDate"]), float(r["GrossApproval"] or 0),
                              float(r["GrossChargeOffAmount"] or 0), r["AsOfDate"]))
    return loans


def measures(pop, as_of):
    den, n, p, d, a = ([0.0] * (KMAX + 1) for _ in range(5))
    for (_, _, _, _, _, fd, pf, co, g, amt, _) in pop:
        ba = (as_of - fd).days / 365.25
        az = (pf - fd).days / 365.25 if pf else None
        bc = (co - fd).days / 365.25 if co else None
        for k in range(1, KMAX + 1):
            if not ba >= k:
                break
            den[k] += g
            n[k] += 1
            if az is not None and az <= k:
                p[k] += g
            if bc is not None and bc <= k:
                d[k] += g
                a[k] += amt
    out = {}
    for k in range(1, KMAX + 1):
        if den[k]:
            cp, cd, ca = p[k] / den[k], d[k] / den[k], a[k] / den[k]
            out[k] = {"loans": n[k], "orig": den[k], "cum_prepay": cp, "cum_default": cd, "cum_gross_co": ca,
                      "cpr": 1 - (1 - cp) ** (1 / k), "cdr": 1 - (1 - cd) ** (1 / k)}
    return {"loans": len(pop), "orig": sum(x[8] for x in pop), "ages": out}


def compare(tag, mine, app):
    n = bad = 0
    app_ages = {a["age"]: a for a in app["ages"]}
    for key in ("loans", "orig"):
        n += 1
        if abs(mine[key] - app[key]) > 1e-6 * max(1, abs(mine[key])):
            bad += 1
            print(f"  DIFF {tag} {key}: independent {mine[key]} app {app[key]}")
    if set(mine["ages"]) != set(app_ages):
        bad += 1
        print(f"  DIFF {tag} ages: independent {sorted(mine['ages'])[-3:]} app {sorted(app_ages)[-3:]}")
    for k, m in mine["ages"].items():
        a = app_ages.get(k)
        if not a:
            continue
        for f, v in m.items():
            n += 1
            ref = max(1.0, abs(v)) if f == "orig" else 1.0
            if abs(v - a[f]) / ref > 1e-12:
                bad += 1
                if bad < 5:
                    print(f"  DIFF {tag} age {k} {f}: independent {v} app {a[f]}")
    return n, bad


def main(period):
    folder = GB.periods()[period]
    loans = load(folder)
    as_of = pdate(loans[0][10])
    print(f"{len(loans):,} eligible loans read independently; AsOfDate {as_of}")
    total_n = total_bad = 0
    for name, state, kind, cust, mode, inc in SELECTIONS:
        sel = GB.resolve(period, name, state, None, None)
        h = AN.horizon(period, kind, *(cust or (None, None)))
        lo = date.fromisoformat(h["start"]) if h["filter"] else None
        hi = date.fromisoformat(h["end"]) if h["filter"] else None
        inwin = (lambda x: True) if lo is None else (lambda x: x[3] is not None and lo <= x[3] <= hi)
        cert = (sel["cert"] or "").lstrip("0")
        lender = [x for x in loans if x[0] == sel["bank_name"] and x[1] == sel["bank_state"]
                  and (not cert or x[2] == cert) and inwin(x)]
        lender_inds = {x[4] for x in lender}
        if not inc:
            lender_inds.discard("N/A")
        sba = [x for x in loans if inwin(x) and (inc or x[4] != "N/A") and (mode == "all" or x[4] in lender_inds)]
        app = AN.exact_tables(period, sel, h, mode, inc)
        tag = f"{name} | {h['label']}{' ' + str(cust) if cust else ''} | {mode} | N/A {'incl' if inc else 'excl'}"
        n1, b1 = compare(tag + " | SBA", measures(sba, as_of), app["sba"]["total"])
        n2, b2 = compare(tag + " | lender", measures(lender, as_of), app["lender"]["total"])
        print(f"{tag}: SBA {len(sba):,} loans, lender {len(lender):,} loans; values compared {n1 + n2}, differences {b1 + b2}")
        total_n += n1 + n2
        total_bad += b1 + b2
    print(f"TOTAL values compared {total_n}, differences {total_bad}")
    return 1 if total_bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "20260930"))
