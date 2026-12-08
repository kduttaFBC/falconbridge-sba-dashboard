"""Stream D acceptance: provisional bank CRE / Non-CRE split (pending client confirmation; flag off in production).

For each lender below, at CRE term thresholds of 120 and 180 months:
  * application: the dashboard payload with the pending-methodology flag on (webapp.analysis.compute ->
    analysis._extend_cre -> threshold_analysis.compute_term -> benchmark.is_cre), bank loans approved FY2000 onward;
  * independent: a separate loan-level recomputation from the raw FOIA CSV rows (csv module only; no application
    module): the lender's rows (BankName, BankState, FDIC certificate), the client-confirmed eligibility rule
    (LoanStatus not blank and not CANCLD, FirstDisbursementDate present), ApprovalFiscalYear >= 2000, CRE =
    TermInMonths > N (blank / unreadable = 0), loans = eligible rows, % Cum. Defaulted = GrossApproval of loans whose
    LoanStatus maps to CHGOFF in the template's Lookup table (CHGOFF, CLSLN) / GrossApproval of all.
Every loan count and % Cum. Defaulted must agree (0 differences). Non-CRE + CRE must equal the bank total.

SBA benchmark: US Metro's industry-matched Non-CRE / CRE groups at 120 must tie to the verification report's section 3
(705,417 / 10.5432% Non-CRE; 200,533 / 3.7761% CRE), and both thresholds are recomputed independently from the raw
rows (population: ApprovalFiscalYear >= 2000, LoanStatus not CANCLD, FirstDisbursementDate present; industries =
the lender's NaicsDescription values, case-insensitive; defaulted = ChargeOffDate present).

    FBX_APP_DATA=$(mktemp -d) .venv/bin/python acceptance/cre/validate_bank_cre.py [--out DIR]
"""
import argparse
import csv
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ["FBX_ENABLE_PENDING_METHODOLOGY"] = "1"

LENDERS = [("United Business Bank", "CA", "57716", "20260930"), ("Bank of Hope", "CA", "26610", "20260930"),
           ("US Metro Bank", "CA", "58310", "20260630"), ("FinWise Bank", "UT", "35323", "20260630"),
           ("US Metro Bank", "CA", "58310", "20260930")]
# verification report CRE_NonCRE_Verification_2026-12-07.md, section 4 (FY2000+ at 120 months). Its US Metro row
# (1,009 eligible, 185 at exactly 120 months) is the 2026-09-30 release; at 2026-06-30 US Metro has 937 FY2000+ loans,
# so the 2026-06-30 run (needed for the section 3 benchmark tie) is reported without a section 4 comparison.
REPORT_S4 = {("United Business Bank", "20260930"): ((1122, 0.0960), (994, 0.0274)),
             ("Bank of Hope", "20260930"): ((30658, 0.1800), (4609, 0.0571)),
             ("US Metro Bank", "20260930"): ((233, 0.0745), (776, 0.0102)),
             ("FinWise Bank", "20260630"): ((616, 0.0200), (298, 0.0036))}
REPORT_S3_USMETRO = {"noncre": (705417, 0.105432), "cre": (200533, 0.037761)}
DEFAULTED = {"CHGOFF", "CLSLN"}           # template Lookup!J:K statuses in the CHGOFF group


def _num(t):
    t = (t or "").strip()
    try:
        return float(t) if t else 0.0
    except ValueError:
        return 0.0


def raw_files(period):
    return sorted((ROOT / "source_data" / period).glob("FOIA*7a*.csv"))


def independent_bank(period, name, state, cert):
    """Raw rows of the lender -> {months: {group: [loans, orig, defaulted orig]}} for FY2000+ eligible loans."""
    out = {m: {g: [0, 0.0, 0.0] for g in ("noncre", "cre", "total")} for m in (120, 180)}
    terms = defaultdict(int)
    for path in raw_files(period):
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r["BankName"] != name or r["BankState"] != state:
                    continue
                c = r["BankFDICNumber"].strip()
                if (str(int(c)) if c.isdigit() else c) != cert:
                    continue
                st = r["LoanStatus"].strip()
                if not st or st == "CANCLD" or not r["FirstDisbursementDate"].strip():
                    continue
                if _num(r["ApprovalFiscalYear"]) < 2000:
                    continue
                term, g_amt = _num(r["TermInMonths"]), _num(r["GrossApproval"])
                terms["0 or blank" if term == 0 else "120" if term == 120 else "121-180" if 120 < term <= 180 else "other"] += 1
                for m in (120, 180):
                    for g in ("cre" if term > m else "noncre", "total"):
                        v = out[m][g]
                        v[0] += 1
                        v[1] += g_amt
                        v[2] += g_amt if st in DEFAULTED else 0.0
    return out, dict(terms)


def independent_sba(period, industries):
    """Raw rows -> {months: {group: [loans, orig, chargeoff orig]}} of the industry-matched SBA benchmark."""
    want = {s.casefold() for s in industries}
    out = {m: {g: [0, 0, 0] for g in ("noncre", "cre")} for m in (120, 180)}
    for path in raw_files(period):
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                fy = r["ApprovalFiscalYear"].strip()
                if not fy or float(fy) < 2000 or r["LoanStatus"].strip() == "CANCLD" \
                        or not r["FirstDisbursementDate"].strip():
                    continue
                if (r["NaicsDescription"] or "N/A").casefold() not in want:
                    continue
                term, g_amt = _num(r["TermInMonths"]), round(_num(r["GrossApproval"]))
                chg = bool(r["ChargeOffDate"].strip())
                for m in (120, 180):
                    v = out[m]["cre" if term > m else "noncre"]
                    v[0] += 1
                    v[1] += g_amt
                    v[2] += g_amt if chg else 0
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "acceptance" / "cre" / "results"))
    a = ap.parse_args()
    from webapp import analysis as AN
    from webapp import generator_bridge as GB
    from webapp import settings
    results, diffs = [], 0
    for name, state, cert, period in LENDERS:
        sel = GB.resolve(period, name, state, cert, None)
        t0 = time.time()
        ind, terms = independent_bank(period, name, state, cert)
        entry = {"lender": name, "cert": cert, "release": period, "terms_fy2000": terms, "thresholds": {}}
        for months in (120, 180):
            settings.CRE_TERM_MONTHS = months
            p = AN.compute(period, sel, 350000)
            assert p["provisional_cre"]["term_months"] == months
            rows = {}
            for g in ("noncre", "cre", "total"):
                app = p["bank"]["fy2000"][g]["total"]
                i = ind[months][g]
                i_cd = i[2] / i[1] if i[1] else "n/a"
                d_loans = app["loans"] - i[0]
                d_cd = (app["cum_def"] - i_cd) if isinstance(i_cd, float) else (0 if app["cum_def"] == i_cd else 1)
                bad = d_loans != 0 or abs(d_cd) > 1e-12
                diffs += bad
                rows[g] = {"app_loans": app["loans"], "app_cum_def": app["cum_def"], "independent_loans": i[0],
                           "independent_cum_def": i_cd, "difference": "none" if not bad else
                           {"loans": d_loans, "cum_def": d_cd}}
            for h in ("full", "fy2000"):                     # Non-CRE + CRE = total (additive measures)
                for k in ("loans", "orig", "guar", "active", "active_orig", "chgoff", "chgoff_orig", "chgoff_amt",
                          "pif_orig", "purch_orig"):
                    s_ = p["bank"][h]["noncre"]["total"][k] + p["bank"][h]["cre"]["total"][k]
                    if abs(s_ - p["bank"][h]["total"]["total"][k]) > 1e-6:
                        diffs += 1
                        rows.setdefault("sum_errors", []).append((h, k))
            sba = {g: (p["benchmark"][g]["total"]["loans"], p["benchmark"][g]["total"]["cum_def"]) for g in ("noncre", "cre")}
            entry["thresholds"][months] = {"bank_fy2000": rows, "sba": sba}
        exp = REPORT_S4.get((name, period))
        got = entry["thresholds"][120]["bank_fy2000"]
        entry["report_s4"] = "not applicable: the report's section 4 row for this lender is from another release" \
            if exp is None else {g: {"report": exp[i], "app": (got[g]["app_loans"], round(got[g]["app_cum_def"], 4)),
                                  "match": (got[g]["app_loans"], round(got[g]["app_cum_def"], 4)) == exp[i]}
                              for i, g in enumerate(("noncre", "cre"))}
        if name == "US Metro Bank" and period == "20260630":
            inds = [r["name"] for r in p["bank"]["full"]["total"]["industry"]]
            isba = independent_sba(period, inds)
            chk = {}
            for months in (120, 180):
                for g in ("noncre", "cre"):
                    app_l, app_cd = entry["thresholds"][months]["sba"][g]
                    il, io, ic = isba[months][g]
                    ok = app_l == il and abs(app_cd - ic / io) < 1e-12
                    diffs += not ok
                    chk[f"{months}:{g}"] = {"app": (app_l, app_cd), "independent": (il, ic / io), "match": ok}
            entry["sba_independent"] = chk
            entry["sba_s3_tie_120"] = {g: {"report": REPORT_S3_USMETRO[g], "app": entry["thresholds"][120]["sba"][g],
                                           "match": entry["thresholds"][120]["sba"][g][0] == REPORT_S3_USMETRO[g][0]
                                           and round(entry["thresholds"][120]["sba"][g][1], 6) == REPORT_S3_USMETRO[g][1]}
                                       for g in ("noncre", "cre")}
        entry["seconds"] = round(time.time() - t0, 1)
        results.append(entry)
        print(json.dumps(entry, indent=1, default=str))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "validate_bank_cre.json").write_text(json.dumps({"differences": diffs, "lenders": results}, indent=1,
                                                           default=str))
    print(f"\nDIFFERENCES (application vs independent, sums): {diffs}")
    s4 = [(e["lender"], e["release"], all(v["match"] for v in e["report_s4"].values())) for e in results
          if isinstance(e["report_s4"], dict)]
    print("Report section 4 (FY2000+ at 120 months): " + "; ".join(f"{n} {r}: {'match' if ok else 'DIFFERENT'}"
                                                                   for n, r, ok in s4))
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
