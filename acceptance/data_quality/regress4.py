"""Step 4 regression.

  python acceptance/data_quality/regress4.py --horizon u_hz      # horizon payloads vs the independent horizon oracle
  python acceptance/data_quality/regress4.py --full u_full       # Full history (default) vs the Step 3 checkpoint run

Full history must reproduce Step 3 exactly: every financial value, every population membership. The only permitted
differences are declared in FULL_EXPECTED (new horizon fields, version identifiers, the relabelled selected scope).
"""
import argparse
import gzip
import json
import math
import re
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOL = 1e-9
KEYS = ("loans", "orig", "avg", "active", "active_orig", "age", "chgoff", "chgoff_orig", "chgoff_amt", "pif_orig",
        "cum_def", "severity", "cum_loss", "purch_pct")
BKEYS = ("loans", "orig", "chgoff", "cum_def", "severity", "cum_loss")
SLUG_BANK = {"finwise": "FinWise Bank|UT|35323", "usmetro": "US Metro Bank|CA|58310", "shoreham": "Shoreham Bank|RI|27417",
             "wellsfargo": "Wells Fargo Bank National Association|SD|3511", "citizens_mo": "Citizens Bank|MO|22601",
             "lendistry": "Lendistry SBLC, LLC|CA|", "bankofhope": "Bank of Hope|CA|26610",
             "grasshopper": "Grasshopper Bank National Association|NY|59113", "abc_tx": "American Bank of Commerce|TX|18609",
             "centrust": "CenTrust Bank, A Division of SmartBiz Bank National Association|IL|58158",
             "preferred_bidco": "Preferred Capital BIDCO, Inc.|CO|", "citizens_wi": "Citizens Bank|WI|13055"}


def load(p):
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(a, b, rel_tol=TOL, abs_tol=1e-9)
    return a == b


def horizon(run):
    rep = {"compared": 0, "differences": [], "membership_blocks": 0, "membership_differences": [], "dq_compared": 0,
           "windows_checked": {}}
    orc = {rel: load(HERE / "oracle_horizon" / f"{rel}.json.gz") for rel in ("20260630", "20260930")}
    dq = {rel: load(HERE / "oracle" / f"{rel}.json.gz")["dq"]["loans"] for rel in ("20260630", "20260930")}
    for p in sorted((HERE / "runs" / run / "payloads").glob("*.json.gz")):
        tag = p.name[:-8]
        rel, rest = tag.split("_", 1)
        m = re.match(r"(.+)_(\d+)_(5y|10y|20y|fy2000|custom_2006_2012|boundary_day|pre_fy2000)$", rest)
        slug, t, wk = m.groups()
        o = orc[rel]["lenders"][f"{slug}_{t}_{wk}"]
        pay, mem = load(p), load(HERE / "runs" / run / "membership" / p.name)
        s, e = orc[rel]["windows"][wk]

        def chk(path, ov):
            rep["compared"] += 1
            av = pay.get(path, "<missing>")
            if not same(av, ov):
                rep["differences"].append({"tag": tag, "path": path, "app": av, "oracle": ov})
        chk("criteria.horizon.start", s)
        chk("criteria.horizon.end", e)
        chk("criteria.horizon.as_of", orc[rel]["as_of"])
        rep["windows_checked"][f"{rel} {wk}"] = [s, e]
        if o["in_horizon"] == 0:
            chk("empty", True)
            continue
        chk("identity.in_horizon", o["in_horizon"])
        for blk, mm in o["blocks"].items():
            h, g = blk.split(".")
            for k in KEYS:
                chk(f"bank.{h}.{g}.total.{k}", mm[k])
        for g, mm in o["benchmark"].items():
            for k in BKEYS:
                chk(f"benchmark.{g}.total.{k}", mm[k])
        for blk, keys in o["membership"].items():
            rep["membership_blocks"] += 1
            if sorted(mem.get(blk, [])) != keys:
                rep["membership_differences"].append({"tag": tag, "block": blk})
        if "coverage" in o:                                            # Step 5 disclosures
            chk("horizon_disclosure.undisbursed.loans", o["undisbursed"][0])
            chk("horizon_disclosure.undisbursed.orig", o["undisbursed"][1])
            chk("horizon_disclosure.excluded.lender.loans", o["excluded"])
            chk("horizon_disclosure.benchmark.industries_in_horizon", o["industries"])
            appc = {}
            for k, v in pay.items():
                mm = re.match(r"horizon_disclosure\.coverage\.vintages\[(\d+)\]\.(vintage|in_horizon|all)$", k)
                if mm:
                    appc.setdefault(mm.group(1), {})[mm.group(2)] = v
            got = {str(v["vintage"]): [v.get("in_horizon"), v.get("all")] for v in appc.values()}
            rep["compared"] += 1
            if got != o["coverage"]:
                rep["differences"].append({"tag": tag, "path": "horizon_disclosure.coverage", "app": got, "oracle": o["coverage"]})
        bank = SLUG_BANK[slug]
        mine = [x for x in dq[rel] if (x["bank"] == bank or (bank.endswith("|") and x["bank"].startswith(bank)))
                and s <= x["published"]["ApprovalDate"][:10] <= e]
        rep["dq_compared"] += 1
        if pay.get("data_quality.scopes.selected.unique_loans") != len(mine):
            rep["differences"].append({"tag": tag, "path": "data_quality.scopes.selected.unique_loans",
                                       "app": pay.get("data_quality.scopes.selected.unique_loans"), "oracle": len(mine)})
    return rep


FULL_NEW = ("criteria.horizon.", "identity.in_horizon", "versions.horizon_methodology", "horizon_disclosure.")
FULL_CHANGED = ("calculation_version", "data_quality.comparison.version", "versions.generator", "versions.dashboard", "data_quality.scopes.selected.label",
                "data_quality.scopes.selected.horizon", "versions.workbook_layout", "versions.validation_methodology")


def full(run, ref="step3"):
    rep = {"leaves": 0, "unexpected": [], "expected": {}, "membership_blocks": 0, "membership_differences": []}
    for p in sorted((HERE / "runs" / ref / "payloads").glob("*.json.gz")):
        q = HERE / "runs" / run / "payloads" / p.name
        a, b = load(p), load(q)
        for k in set(a) | set(b):
            rep["leaves"] += 1
            if same(a.get(k, "<absent>"), b.get(k, "<absent>")) or k == "release.folder":
                continue
            if k not in a and k.startswith(FULL_NEW):
                rep["expected"]["new horizon fields"] = rep["expected"].get("new horizon fields", 0) + 1
            elif k in FULL_CHANGED:
                rep["expected"][k] = [a.get(k), b.get(k)]
            else:
                rep["unexpected"].append({"tag": p.name, "path": k, "step3": a.get(k, "<absent>"), "step4": b.get(k, "<absent>")})
        ma, mb = load(HERE / "runs" / ref / "membership" / p.name), load(HERE / "runs" / run / "membership" / p.name)
        rep["membership_blocks"] += len(ma)
        if ma != mb:
            rep["membership_differences"].append(p.name)
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon")
    ap.add_argument("--full")
    a = ap.parse_args()
    (HERE / "reports").mkdir(exist_ok=True)
    if a.horizon:
        r = horizon(a.horizon)
        (HERE / "reports" / f"oracle_horizon_vs_{a.horizon}.json").write_text(json.dumps(r, indent=1, default=str))
        print("horizon vs oracle: values", r["compared"], "differences", len(r["differences"]), "| membership blocks",
              r["membership_blocks"], "differences", len(r["membership_differences"]), "| dq", r["dq_compared"])
    if a.full:
        r = full(a.full)
        (HERE / "reports" / f"step3_vs_{a.full}.json").write_text(json.dumps(r, indent=1, default=str))
        print("full history vs step3: leaves", r["leaves"], "unexpected", len(r["unexpected"]), "expected", r["expected"],
              "| membership blocks", r["membership_blocks"], "differences", len(r["membership_differences"]))


if __name__ == "__main__":
    main()
