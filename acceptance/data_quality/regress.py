"""Regression report: captured runs against the independent oracle, and one run against another.

  python acceptance/data_quality/regress.py --oracle baseline           # app (baseline) vs independent oracle
  python acceptance/data_quality/regress.py --oracle step2 --dq         # app (step 2) vs oracle, incl. data quality
  python acceptance/data_quality/regress.py --before baseline --after step2

Levels compared: financial values (payload leaves; recalculated workbook cells), formulas (every non-FOIA cell, FOIA
helper patterns), population membership (row-content keys per block) and reconciliation results (every Validation /
Threshold_Analysis check, by outcome). Expected differences are declared in EXPECTED and each one is listed; anything
else is a regression. Writes acceptance/data_quality/reports/<name>.json and prints a summary.
"""
import argparse
import gzip
import json
import math
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOL = 1e-9


def load(p):
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=TOL, abs_tol=1e-9)
    return a == b


# ------------------------------------------------------------------ app vs oracle
BANK_KEYS = ("loans", "orig", "avg", "active", "active_orig", "age", "chgoff", "chgoff_orig", "chgoff_amt", "pif_orig",
             "cum_def", "severity", "cum_loss", "purch_pct")
BENCH_KEYS = ("loans", "orig", "chgoff", "cum_def", "severity", "cum_loss")


def vs_oracle(run, with_dq, oracle_dir="oracle"):
    rep = {"compared": 0, "differences": [], "membership_blocks": 0, "membership_differences": []}
    oracles = {rel: load(HERE / oracle_dir / f"{rel}.json.gz") for rel in ("20260630", "20260930")}
    for p in sorted((HERE / "runs" / run / "payloads").glob("*.json.gz")):
        tag = p.name[:-8]
        rel, rest = tag.split("_", 1)
        slug, t = rest.rsplit("_", 1)
        o = oracles[rel]["lenders"][f"{slug}_{t}"]
        pay, mem = load(p), load(HERE / "runs" / run / "membership" / p.name)

        def chk(path, ov):
            rep["compared"] += 1
            av = pay.get(path, "<missing>")
            if not same(av, ov):
                rep["differences"].append({"tag": tag, "path": path, "app": av, "oracle": ov})
        for blk, m in o["blocks"].items():
            h, g = blk.split(".")
            for k in BANK_KEYS:
                chk(f"bank.{h}.{g}.total.{k}", m[k])
        for y, m in o["vintage"].items():
            for k in ("loans", "orig", "chgoff", "active", "cum_def", "cum_loss", "age"):
                if y == "Date exceptions":
                    chk(f"bank.full.total.date_exceptions.{k}", m[k])
                else:
                    chk(f"bank.full.total.vintage[year={y}].{k}", m[k])
        for g, m in o["benchmark"].items():
            for k in BENCH_KEYS:
                chk(f"benchmark.{g}.total.{k}", m[k])
        for blk, keys in o["membership"].items():
            rep["membership_blocks"] += 1
            a, b = set(mem[blk]), set(keys)
            if a != b or len(mem[blk]) != len(keys):
                rep["membership_differences"].append({"tag": tag, "block": blk, "app_only": len(a - b),
                                                      "oracle_only": len(b - a), "app_n": len(mem[blk]), "oracle_n": len(keys)})
        if with_dq:
            dq_check(rep, tag, rel, slug, pay, oracles[rel])
    return rep


SLUG_BANK = {"finwise": "FinWise Bank|UT|35323", "usmetro": "US Metro Bank|CA|58310", "shoreham": "Shoreham Bank|RI|27417",
             "wellsfargo": "Wells Fargo Bank National Association|SD|3511", "citizens_mo": "Citizens Bank|MO|22601",
             "lendistry": "Lendistry SBLC, LLC|CA|", "bankofhope": "Bank of Hope|CA|26610",
             "grasshopper": "Grasshopper Bank National Association|NY|59113", "abc_tx": "American Bank of Commerce|TX|18609",
             "centrust": "CenTrust Bank, A Division of SmartBiz Bank National Association|IL|58158",
             "preferred_bidco": "Preferred Capital BIDCO, Inc.|CO|", "citizens_wi": "Citizens Bank|WI|13055"}


def dq_check(rep, tag, rel, slug, pay, orc):
    rep.setdefault("dq_compared", 0)
    rep.setdefault("dq_differences", [])

    def chk(what, av, ov):
        rep["dq_compared"] += 1
        if not same(av, ov):
            rep["dq_differences"].append({"tag": tag, "check": what, "app": av, "oracle": ov})
    D = orc["dq"]
    chk("release flags", pay.get("data_quality.scopes.release.flags"), D["flags"])
    chk("release unique loans", pay.get("data_quality.scopes.release.unique_loans"), D["unique_loans"])
    chk("release unique original amount", pay.get("data_quality.scopes.release.unique_orig"), D["unique_orig"])
    for c, v in D["categories"].items():
        chk(f"release category {c} loans", pay.get(f"data_quality.scopes.release.categories.{c}.loans"), v["loans"])
        chk(f"release category {c} amount", pay.get(f"data_quality.scopes.release.categories.{c}.orig"), v["orig"])
    for scope in ("all", "fy2000"):
        for k in ("loans", "status_def", "date_def", "default_discrepancy", "any_discrepancy", "outstanding_discrepancy"):
            ak = {"status_def": "status_defaulted", "date_def": "date_defaulted"}.get(k, k)
            chk(f"release classification {scope} {k}", pay.get(f"data_quality.classification.release.{scope}.{ak}"),
                D["classification"][scope].get(k, 0))
    bank = SLUG_BANK[slug]
    mine = [x for x in D["loans"] if x["bank"] == bank or (bank.endswith("|") and x["bank"].startswith(bank))]
    app_src = sorted(v.replace(" line ", ":") for k, v in pay.items() if k.startswith("data_quality.evidence[") and k.endswith("].source"))
    chk("lender evidence loans (file:line)", app_src, sorted(x["id"] for x in mine))
    chk("lender unique loans", pay.get("data_quality.scopes.lender.unique_loans"), len(mine))
    chk("lender flags", pay.get("data_quality.scopes.lender.flags"), sum(len(x["cats"]) for x in mine))
    chk("selected = lender (no horizon yet)", pay.get("data_quality.scopes.selected.unique_loans"), len(mine))
    pubs = {x["id"]: x["published"] for x in mine}
    for k, v in pay.items():
        m = re.match(r"data_quality\.evidence\[(\d+)\]\.source$", k)
        if m:
            i = m.group(1)
            ident = v.replace(" line ", ":")
            for f in ("FirstDisbursementDate", "ApprovalDate", "ChargeOffDate", "PaidInFullDate", "LoanStatus", "GrossApproval"):
                chk(f"published {f} retained {ident}", pay.get(f"data_quality.evidence[{i}].published.{f}"), pubs.get(ident, {}).get(f))


# ------------------------------------------------------------------ run vs run
EXPECTED_PAYLOAD_PREFIXES = ("data_quality",)                  # new section (disclosure only)
EXPECTED_PAYLOAD_PATHS = ("calculation_version",)               # declared in case the calculation version changes
# Environment, not calculation: the absolute path of the release folder includes the worktree the run used (both runs
# read the same linked files; their SHA-256 values are in each run's provenance.json).
ENVIRONMENT_PATHS = ("release.folder",)
F3_SHEETS = ("Validation", "Threshold_Analysis")
NEW_SHEETS = ("Data_Quality_Exceptions",)


def runs(before, after):
    rep = {"payload_leaves": 0, "payload_unexpected": [], "payload_expected": {}, "membership_blocks": 0,
           "membership_differences": [], "workbooks": {}}
    for p in sorted((HERE / "runs" / before / "payloads").glob("*.json.gz")):
        q = HERE / "runs" / after / "payloads" / p.name
        if not q.exists():
            rep["payload_unexpected"].append({"tag": p.name, "problem": "missing in after"})
            continue
        a, b = load(p), load(q)
        for k in set(a) | set(b):
            rep["payload_leaves"] += 1
            if same(a.get(k, "<absent>"), b.get(k, "<absent>")):
                continue
            if k.startswith(EXPECTED_PAYLOAD_PREFIXES) and k not in a:
                rep["payload_expected"]["new data_quality leaves"] = rep["payload_expected"].get("new data_quality leaves", 0) + 1
            elif k in ENVIRONMENT_PATHS:
                rep["payload_expected"][f"{k} (worktree path; same files)"] = rep["payload_expected"].get(f"{k} (worktree path; same files)", 0) + 1
            elif k in EXPECTED_PAYLOAD_PATHS:
                rep["payload_expected"][k] = [a.get(k), b.get(k)]
            else:
                rep["payload_unexpected"].append({"tag": p.name, "path": k, "before": a.get(k, "<absent>"), "after": b.get(k, "<absent>")})
        ma, mb = load(HERE / "runs" / before / "membership" / p.name), load(HERE / "runs" / after / "membership" / p.name)
        for blk in set(ma) | set(mb):
            rep["membership_blocks"] += 1
            if ma.get(blk) != mb.get(blk):
                rep["membership_differences"].append({"tag": p.name, "block": blk})
    ia = json.loads((HERE / "runs" / before / "index.json").read_text())["workbooks"]
    ib = json.loads((HERE / "runs" / after / "index.json").read_text())["workbooks"]
    for tag in sorted(set(ia) | set(ib)):
        rep["workbooks"][tag] = wb_compare(tag, ia.get(tag), ib.get(tag), before, after)
    return rep


def wb_compare(tag, ra, rb, before, after):
    out = {"status": [ra and ra.get("status"), rb and rb.get("status")], "unexpected": [], "expected": {}}
    if not ra or not rb or ra.get("status") != "generated" or rb.get("status") != "generated":
        if (ra or {}).get("status") != (rb or {}).get("status") or (ra or {}).get("message") != (rb or {}).get("message"):
            out["unexpected"].append({"problem": "generation outcome changed", "before": ra, "after": rb})
        else:
            out["expected"]["generation outcome unchanged (baseline defect preserved)"] = (ra or {}).get("message", "")[:160]
        return out
    A = load(HERE / "runs" / before / "workbook_extract" / f"{tag}.json.gz")
    B = load(HERE / "runs" / after / "workbook_extract" / f"{tag}.json.gz")
    exp = out["expected"]

    def note(k):
        exp[k] = exp.get(k, 0) + 1
    # formulas
    if A["foia_patterns"] != B["foia_patterns"]:
        out["unexpected"].append({"problem": "FOIA helper formula patterns changed"})
    for sheet in set(A["formulas"]) | set(B["formulas"]):
        fa, fb = A["formulas"].get(sheet, {}), B["formulas"].get(sheet, {})
        for cell in set(fa) | set(fb):
            if fa.get(cell) == fb.get(cell):
                continue
            col = re.sub(r"\d", "", cell)
            row = int(re.sub(r"\D", "", cell))
            if sheet in NEW_SHEETS:
                note(f"formula in new sheet {sheet}")
            elif sheet == "Validation" and (row in (3, 4) or col in ("H", "I", "J")):
                note("F3 formula change: Validation")
            elif sheet == "Threshold_Analysis" and (row == 5 or col in ("F", "G", "H")):
                note("F3 formula change: Threshold_Analysis")
            else:
                out["unexpected"].append({"problem": "formula changed", "sheet": sheet, "cell": cell,
                                          "before": fa.get(cell), "after": fb.get(cell)})
    # values
    for sheet in set(A["values"]) | set(B["values"]):
        va, vb = A["values"].get(sheet, {}), B["values"].get(sheet, {})
        if sheet in NEW_SHEETS:
            note(f"values in new sheet {sheet}")
            continue
        if sheet == "Generation_Info":
            if va != vb:
                note("Generation_Info text (timestamp, generator version, new rows)")
            continue
        for cell in set(va) | set(vb):
            if same(va.get(cell), vb.get(cell)):
                continue
            col = re.sub(r"\d", "", cell)
            row = int(re.sub(r"\D", "", cell))
            if sheet == "Validation" and (row in (3, 4, 5) or col in ("H", "I", "J")):
                note("F3 value change: Validation (summary / result / reason)")
            elif sheet == "Threshold_Analysis" and (row == 5 or col in ("F", "G", "H")) and row >= 5:
                note("F3 value change: Threshold_Analysis (summary / result / reason)")
            else:
                out["unexpected"].append({"problem": "value changed", "sheet": sheet, "cell": cell,
                                          "before": va.get(cell), "after": vb.get(cell)})
    if A["foia_errors"] != B["foia_errors"]:
        out["unexpected"].append({"problem": "FOIA helper error counts changed", "before": A["foia_errors"], "after": B["foia_errors"]})
    else:
        exp["FOIA helper errors (unchanged)"] = A["foia_errors"]
    # reconciliation results, check by check
    trans = {}
    for k in set(A["checks"]) | set(B["checks"]):
        ca, cb = A["checks"].get(k), B["checks"].get(k)
        if not ca or not cb:
            out["unexpected"].append({"problem": "check added or removed", "check": k})
            continue
        if not same(ca["expected"], cb["expected"]):
            out["unexpected"].append({"problem": "expected value changed", "check": k})
        t = f"{ca['outcome'].split('(')[0]} -> {cb['outcome'].split('(')[0]}"
        trans[t] = trans.get(t, 0) + 1
        if t not in ("PASS -> PASS", "ERROR -> FAIL", "MISSING -> FAIL", "OTHER -> FAIL"):
            out["unexpected"].append({"problem": "check outcome transition", "check": k, "transition": t})
    out["check_transitions"] = trans
    sv, st = B["values"].get("Validation", {}), B["values"].get("Threshold_Analysis", {})   # every recalculated cell
    n_val = sum(1 for k in B["checks"] if k.startswith("Validation!"))
    n_ta = sum(1 for k in B["checks"] if k.startswith("Threshold_Analysis!"))
    out["after_reconciliation"] = {"Validation": {"checks": sv.get("B3"), "rows": n_val, "PASS": sv.get("D3"), "FAIL": sv.get("F3"),
                                                  "errors": sv.get("H3"), "status": sv.get("J3")},
                                   "Threshold_Analysis": {"checks": st.get("B5"), "rows": n_ta, "PASS": st.get("D5"),
                                                          "FAIL": st.get("F5"), "errors": st.get("H5"), "status": st.get("J5")}}
    for name, r in out["after_reconciliation"].items():
        if r["status"] != "RECONCILED" or r["checks"] != r["rows"] or (r["PASS"] or 0) + (r["FAIL"] or 0) != r["checks"]:
            out["unexpected"].append({"problem": "validation totals do not reconcile", "sheet": name, **r})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--oracle")
    ap.add_argument("--oracle-dir", default="oracle")
    ap.add_argument("--dq", action="store_true")
    ap.add_argument("--before")
    ap.add_argument("--after")
    a = ap.parse_args()
    (HERE / "reports").mkdir(exist_ok=True)
    if a.oracle:
        rep = vs_oracle(a.oracle, a.dq, a.oracle_dir)
        name = f"{a.oracle_dir}_vs_{a.oracle}"
        print(name, "values compared", rep["compared"], "differences", len(rep["differences"]),
              "| membership blocks", rep["membership_blocks"], "differences", len(rep["membership_differences"]),
              "| dq compared", rep.get("dq_compared"), "differences", len(rep.get("dq_differences", [])))
    else:
        rep = runs(a.before, a.after)
        name = f"{a.before}_vs_{a.after}"
        unexpected = sum(len(w["unexpected"]) for w in rep["workbooks"].values())
        print(name, "payload leaves", rep["payload_leaves"], "unexpected", len(rep["payload_unexpected"]),
              "expected", rep["payload_expected"], "| membership blocks", rep["membership_blocks"],
              "differences", len(rep["membership_differences"]), "| workbooks", len(rep["workbooks"]),
              "unexpected workbook differences", unexpected)
    (HERE / "reports" / f"{name}.json").write_text(json.dumps(rep, indent=1, default=str))


if __name__ == "__main__":
    main()
