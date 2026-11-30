"""Independent oracle for the regression matrix and the data-quality exceptions.

Written from the documented definitions, straight from the release CSV files. It imports NOTHING from the application
(no webapp, no bank_workbook_generator module): its own CSV reading, date parsing, status mapping (read directly from
the template's Lookup table with openpyxl), eligibility, threshold rounding, benchmark aggregation and exception rules.

Definitions restated (sources: template formulas; acceptance/benchmark/BENCHMARK_METHODOLOGY.md):
  eligible     LoanStatus not blank and not CANCLD, FirstDisbursementDate present
  bank         status group from Lookup!J:K: defaulted = CHGOFF group, active = EXEMPT group, loans = not COMMIT;
               % Cum. Defaulted = original GrossApproval of defaulted loans / original GrossApproval of loans
               (AMOUNT-based); severity = GrossChargeOffAmount / original amount of defaulted loans; cum. loss =
               GrossChargeOffAmount / original amount; age = DATEDIF months FirstDisbursementDate -> AsOfDate, active
  FY2000 basis ApprovalFiscalYear >= 2000
  size         GrossApproval rounded half-to-even to whole dollars > threshold
  benchmark    FY >= 2000, eligible; defaulted = ChargeOffDate present; amounts rounded half-to-even; industry-matched
               to the lender's NaicsDescription values (case-insensitive, blank -> "N/A"); row 6 = template weighting
  exceptions   categories A-G (see CATEGORIES)
Usage: python acceptance/data_quality/oracle.py [--release 20260930 ...]
Output (git-ignored): acceptance/data_quality/oracle/<release>.json.gz
"""
import argparse
import csv
import glob
import gzip
import hashlib
import json
import os
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from openpyxl import load_workbook

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TEMPLATE = os.path.join(ROOT, "reference", "SBA_Historical Performance_FinWise Bank_2026Q2.xlsx")
THRESHOLDS = (350000, 1250000)
LENDERS = [  # slug, BankName, BankState, FDIC cert ("" = none)
    ("finwise", "FinWise Bank", "UT", "35323"), ("usmetro", "US Metro Bank", "CA", "58310"),
    ("shoreham", "Shoreham Bank", "RI", "27417"), ("wellsfargo", "Wells Fargo Bank National Association", "SD", "3511"),
    ("citizens_mo", "Citizens Bank", "MO", "22601"), ("lendistry", "Lendistry SBLC, LLC", "CA", ""),
    ("bankofhope", "Bank of Hope", "CA", "26610"), ("grasshopper", "Grasshopper Bank National Association", "NY", "59113"),
    ("abc_tx", "American Bank of Commerce", "TX", "18609"),
    ("centrust", "CenTrust Bank, A Division of SmartBiz Bank National Association", "IL", "58158"),
    ("preferred_bidco", "Preferred Capital BIDCO, Inc.", "CO", ""), ("citizens_wi", "Citizens Bank", "WI", "13055")]
CATEGORIES = {
    "A": "FirstDisbursementDate after the reporting date",
    "B": "FirstDisbursementDate before ApprovalDate",
    "C": "ChargeOffDate after the reporting date",
    "D": "ChargeOffDate before FirstDisbursementDate",
    "E": "PaidInFullDate before FirstDisbursementDate",
    "F": "Charged-off status (CHGOFF group) without ChargeOffDate",
    "G": "PaidInFullDate on an active (EXEMPT group) loan",
}


def d(text):
    t = text.strip()
    if not t:
        return None
    if "/" in t:
        m, dd, y = t.split("/")
        return date(int(y), int(m), int(dd))
    y, m, dd = t[:10].split("-")
    return date(int(y), int(m), int(dd))


def money(text):
    t = text.strip()
    return float(t) if t else 0.0


def whole(text):
    t = text.strip()
    return int(Decimal(t).quantize(Decimal(1), rounding=ROUND_HALF_EVEN)) if t else 0


def cert_norm(t):
    t = t.strip()
    return str(int(t)) if t.isdigit() else t


def months(d0, d1):
    n = (d1.year - d0.year) * 12 + d1.month - d0.month
    return n - 1 if d1.day < d0.day else n


def status_map():
    wb = load_workbook(TEMPLATE, read_only=True)
    out = {}
    for r, (j, k) in enumerate(wb["Lookup"].iter_rows(min_row=4, min_col=10, max_col=11, values_only=True), start=4):
        if j is not None:
            out[j] = j if isinstance(k, str) and k.strip() == f"=J{r}" else k
    wb.close()
    return out


def rkey(values):
    return hashlib.sha256("\x1f".join(values).encode("utf-8")).hexdigest()[:20]


def div(a, b):
    return a / b if b else "n/a"


RULES = "baseline"     # "step3": F2 valid-age average (n/a when none), F4 Date exceptions vintage key


def bank_measures(loans, as_of, sm):
    K = M = L = P = R = age = co_orig = co_amt = pif = purch = 0
    K = L = R = n_age = 0
    M = P = co_orig = co_amt = pif = purch = 0.0
    for r in loans:
        grp = sm[r["LoanStatus"].strip()]
        g = money(r["GrossApproval"])
        if r["LoanStatus"].strip() == "PURCH(NOT C/O)":
            purch += g
        if grp == "COMMIT":
            continue
        K += 1
        M += g
        if grp == "EXEMPT":
            L += 1
            P += g
            fdd = d(r["FirstDisbursementDate"])
            if RULES == "step3":
                if fdd is not None and fdd <= as_of:              # valid age only (F1 / F2)
                    age += months(fdd, as_of)
                    n_age += 1
            else:
                age += months(fdd, as_of)
                n_age += 1
        elif grp == "CHGOFF":
            R += 1
            co_orig += g
            co_amt += money(r["GrossChargeOffAmount"])
        elif grp == "P I F":
            pif += g
    return {"loans": K, "orig": M, "avg": div(M, K), "active": L, "active_orig": P, "age": div(age, n_age), "chgoff": R,
            "chgoff_orig": co_orig, "chgoff_amt": co_amt, "pif_orig": pif, "cum_def": div(co_orig, M),
            "severity": div(co_amt, co_orig), "cum_loss": div(co_amt, M), "purch_pct": div(purch, M)}


def run(release):
    folder = os.path.join(ROOT, "source_data", release)
    as_of = date(int(release[:4]), int(release[4:6]), int(release[6:]))
    sm = status_map()
    want = {(n, s): (slug, c) for slug, n, s, c in LENDERS}
    lender_rows = defaultdict(list)
    bench = []                 # (industry casefold, display, gross whole, chg, co whole) for FY2000+ eligible
    dq_loans = []
    dq_flags = defaultdict(lambda: {"flags": 0, "loans": set(), "orig": 0.0})
    cls = defaultdict(lambda: defaultdict(int))
    counts = defaultdict(int)
    files = sorted(glob.glob(os.path.join(folder, "FOIA*7a*.csv")))
    for path in files:
        with open(path, encoding="utf-8", newline="") as f:
            rd = csv.reader(f)
            h = next(rd)
            for line, vals in enumerate(rd, start=2):
                r = dict(zip(h, vals))
                counts["records"] += 1
                st = r["LoanStatus"].strip()
                if st == "" or st == "CANCLD" or not r["FirstDisbursementDate"].strip():
                    continue
                counts["eligible"] += 1
                key = (r["BankName"], r["BankState"])
                if key in want:
                    slug, c = want[key]
                    if not c or cert_norm(r["BankFDICNumber"]) == c:
                        r["_key"] = rkey(vals)
                        lender_rows[slug].append(r)
                fy_t = r["ApprovalFiscalYear"].strip()
                fy2000 = bool(fy_t) and float(fy_t) >= 2000
                fd, ad = d(r["FirstDisbursementDate"]), d(r["ApprovalDate"])
                co, pif = d(r["ChargeOffDate"]), d(r["PaidInFullDate"])
                grp = sm[st]
                if fy2000:
                    ind = r["NaicsDescription"] or "N/A"
                    bench.append((ind.casefold(), whole(r["GrossApproval"]), co is not None,
                                  whole(r["GrossChargeOffAmount"]), whole(r["GrossApproval"])))
                cats = []
                if fd > as_of: cats.append("A")
                if ad and fd < ad: cats.append("B")
                if co and co > as_of: cats.append("C")
                if co and co < fd: cats.append("D")
                if pif and pif < fd: cats.append("E")
                if grp == "CHGOFF" and co is None: cats.append("F")
                if grp == "EXEMPT" and pif is not None: cats.append("G")
                g = money(r["GrossApproval"])
                ident = f"{os.path.basename(path)}:{line}"
                if cats:
                    dq_loans.append({"id": ident, "key": rkey(vals), "cats": cats, "bank": f"{r['BankName']}|{r['BankState']}|{cert_norm(r['BankFDICNumber'])}",
                                     "fy2000": fy2000, "orig": g,
                                     "published": {k: r[k] for k in ("ApprovalDate", "FirstDisbursementDate", "LoanStatus", "PaidInFullDate", "ChargeOffDate", "GrossApproval")}})
                    for cat in cats:
                        x = dq_flags[cat]
                        x["flags"] += 1
                        x["loans"].add(ident)
                        x["orig"] += g
                # classification discrepancies: bank status vs benchmark dates
                s_def, d_def = grp == "CHGOFF", co is not None
                s_out, d_out = grp == "EXEMPT", co is None and pif is None
                for scope in (["all"] + (["fy2000"] if fy2000 else [])):
                    c_ = cls[scope]
                    c_["loans"] += 1
                    c_["orig"] += g
                    if s_def: c_["status_def"] += 1; c_["status_def_orig"] += g
                    if d_def: c_["date_def"] += 1; c_["date_def_orig"] += g
                    if s_def != d_def: c_["default_discrepancy"] += 1
                    if s_def != d_def or s_out != d_out: c_["any_discrepancy"] += 1
                    if s_out != d_out: c_["outstanding_discrepancy"] += 1
    # --- bank blocks
    res = {"release": release, "as_of": as_of.isoformat(), "files": [os.path.basename(p) for p in files],
           "counts": dict(counts), "lenders": {}}
    for slug, n, s, c in LENDERS:
        rows = lender_rows.get(slug, [])
        inds = {(r["NaicsDescription"] or "N/A").casefold() for r in rows}
        for t in THRESHOLDS:
            out = {"blocks": {}, "membership": {}, "vintage": {}, "benchmark": {}}
            for hname in ("full", "fy2000"):
                hrows = [r for r in rows if hname == "full" or (r["ApprovalFiscalYear"].strip() and float(r["ApprovalFiscalYear"]) >= 2000)]
                for gname in ("total", "above", "below"):
                    sel = [r for r in hrows if gname == "total" or (whole(r["GrossApproval"]) > t) == (gname == "above")]
                    out["blocks"][f"{hname}.{gname}"] = bank_measures(sel, as_of, sm)
                    out["membership"][f"{hname}.{gname}"] = sorted(r["_key"] for r in sel)
            byv = defaultdict(list)
            for r in rows:
                fdd = d(r["FirstDisbursementDate"])
                byv["Date exceptions" if RULES == "step3" and fdd > as_of else fdd.year].append(r)
            out["vintage"] = {str(y): bank_measures(v, as_of, sm) for y, v in sorted(byv.items(), key=lambda kv: str(kv[0]))}
            # benchmark row 6 per group, template weighting over the lender's industries
            for gname in ("total", "above", "below"):
                sec = defaultdict(lambda: [0, 0, 0, 0, 0])            # H, K(defaulted), N, Q, T
                for ind, gross, chg, co_amt, _ in bench:
                    if ind not in inds:
                        continue
                    if gname != "total" and (gross > t) != (gname == "above"):
                        continue
                    v = sec[ind]
                    v[0] += 1; v[1] += chg; v[2] += gross; v[3] += gross if chg else 0; v[4] += co_amt
                N = sum(v[2] for v in sec.values())
                D = sum(v[1] for v in sec.values())
                H = sum(v[0] for v in sec.values())
                sev_w = 0.0
                for v in sec.values():
                    cd, cl = (v[3] / v[2], v[4] / v[2]) if v[2] else (None, None)
                    if v[2] and cl != 0 and cd:
                        sev_w += (cl / cd) * v[1]
                cum_def = sum(v[3] for v in sec.values()) / N if N else "n/a"
                sev = sev_w / D if D else "n/a"
                out["benchmark"][gname] = {"loans": H, "orig": N, "chgoff": D, "cum_def": cum_def, "severity": sev,
                                           "cum_loss": cum_def * sev if "n/a" not in (cum_def, sev) else "n/a"}
            res["lenders"][f"{slug}_{t}"] = out
        res["lenders"][slug] = {"eligible": len(rows), "industries": len(inds)}
    res["dq"] = {"categories": {k: {"title": CATEGORIES[k], "flags": v["flags"], "loans": len(v["loans"]), "orig": v["orig"]}
                                for k, v in sorted(dq_flags.items())},
                 "flags": sum(v["flags"] for v in dq_flags.values()), "unique_loans": len(dq_loans),
                 "unique_orig": sum(x["orig"] for x in dq_loans), "loans": dq_loans,
                 "classification": {k: dict(v) for k, v in cls.items()}}
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", nargs="*", default=["20260630", "20260930"])
    ap.add_argument("--rules", choices=("baseline", "step3"), default="baseline")
    a = ap.parse_args()
    global RULES
    RULES = a.rules
    outdir = "oracle" if RULES == "baseline" else "oracle_step3"
    os.makedirs(os.path.join(HERE, outdir), exist_ok=True)
    for rel in a.release:
        res = run(rel)
        with gzip.open(os.path.join(HERE, outdir, f"{rel}.json.gz"), "wt", encoding="utf-8") as f:
            json.dump(res, f, default=str)
        print(rel, res["counts"], "dq flags", res["dq"]["flags"], "unique", res["dq"]["unique_loans"], flush=True)


if __name__ == "__main__":
    main()
