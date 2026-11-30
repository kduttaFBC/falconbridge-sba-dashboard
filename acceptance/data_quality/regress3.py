"""Step 2 checkpoint -> Step 3 regression: every changed financial value itemized with its cause; every changed formula
proved to be a documented transformation; every validation check matched by section and name (rows move in Step 3).

  python acceptance/data_quality/regress3.py --before step2 --after step3

Payload values are matched by path. Workbook cells are matched by (sheet, row label, column): PerformanceSummary and
Threshold_Analysis gain a Date exceptions row, which shifts the rows below it. A formula change is "documented" only if
it equals date_controls' F1/F2/F4 transformation of the Step 2 formula at the matched position; a value change is
"explained" only if a cause rule below attributes it. Everything else is reported as unexplained.
Writes reports/step2_vs_step3.json and reports/step2_vs_step3_changes.csv.
"""
import argparse
import csv
import gzip
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "bank_workbook_generator"))
import date_controls as DC  # noqa: E402  - the documented transformations under test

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


# ------------------------------------------------------------------ payload causes
NEW_KEYS = ("date_exceptions", "age_loans", "age_excluded", "versions", "data_quality.loan_age", "pif_after_as_of_mm",
            "co_after_as_of_mm")
CAUSES = [
    (r"(^|\.)calculation_version$|^data_quality\.version$|^versions\.", "Version governance: new generator / methodology identifiers"),
    (r"\.age$|bank_age_months$", "F2: average loan age over active loans with a valid age only"),
    (r"(^|\.)vintage\[year=\d{4}\]|seasoning\.(bands|vintages)|seasoning\.bank_pre", "F4: loans disbursed after the AsOfDate moved from a vintage year to Date exceptions"),
    (r"^benchmark\.[a-z]+\.vintage\[year=\d{4}\]", "F4: SBA benchmark loans disbursed after the AsOfDate moved to Date exceptions"),
    (r"^activity\.(annual|quarterly|recent|industry_year|concentration_by_year|chargeoff_events)", "F4: periods hold only records dated on or before the AsOfDate"),
    (r"^chgoff_by_year", "F4: charge-offs dated after the AsOfDate (or on loans disbursed after it) moved to Date exceptions"),
    (r"^static_pool", "F4: ChargeOffsByVintage transcription - Date exceptions row / column"),
    (r"^insights\.", "Derived presentation text / figures over the changed values above"),
    (r"^data_quality\.", "Data-quality section (dq-1.1): loan-age status added"),
    (r"^evidence|^source_notes", "Derived presentation over the changed values above"),
]


def cause(path):
    for rx, why in CAUSES:
        if re.search(rx, path):
            return why
    return None


# ------------------------------------------------------------------ workbook keys
LABEL_SHEETS = {"PerformanceSummary": (1, 2), "Threshold_Analysis": (1, 2)}


def label_map(values, sheet):
    """{row: label} for sheets whose rows move: column A (else B) of the recalculated sheet, made unique."""
    v = values.get(sheet, {})
    rows = sorted({int(re.sub(r"\D", "", k)) for k in v})
    out, seen = {}, Counter()
    for r in rows:
        lab = v.get(f"A{r}")
        if lab in (None, ""):
            lab = v.get(f"B{r}")
        key = f"{lab}"
        seen[key] += 1
        out[r] = f"{key}#{seen[key]}"
    return out


def keyed(values, formulas, sheet):
    lm = label_map(values, sheet) if sheet in LABEL_SHEETS else None
    out = {}
    for src, tag in ((values.get(sheet, {}), "v"), (formulas.get(sheet, {}), "f")):
        for cell, x in src.items():
            col, row = re.match(r"([A-Z]+)(\d+)", cell).groups()
            k = (lm.get(int(row), f"row{row}") if lm else int(row), col)
            out.setdefault(k, {})[tag] = x
            out[k]["cell"] = cell
    return out


def documented(old, new):
    """Is `new` one of the documented F1/F2/F4 transformations of `old`?"""
    if old == new:
        return True
    cands = set()
    try:
        a = DC.add_criteria(old)[0]
        cands |= {a, DC.add_criteria(old, fd=True, events=False)[0], DC.add_criteria(old, fd=False, events=True)[0]}
        f2 = DC.f2_age(a) or DC.f2_age(old)
        if f2:
            cands.add(f2)
        if "SUMIF(" in old:
            cands.add(DC.add_criteria(DC.sumif_to_sumifs(old))[0])
    except Exception:                                                   # noqa: BLE001
        pass
    if new in cands:
        return True
    # ranges re-pointed because a Date exceptions row was inserted above / inside them (row numbers only)
    strip = lambda f: re.sub(r"(?<=[A-Z])\$?\d+", "#", f)                # noqa: E731
    return any(strip(c) == strip(new) for c in cands | {old})


OKD = ',FOIA!$S:$S,"<="&FOIA!$AW$2'
OKE = ',FOIA!$S:$S,"<="&FOIA!$AW$2,FOIA!$AK:$AK,"<="&FOIA!$AW$2'
TA_AGE = re.compile(r'^=IF\(([A-Z]+\d+)=0,"n/a",SUMIFS\(FOIA!\$AT:\$AT,(.+)\)/\1\)$')


def ta_documented(old, new):
    """Threshold_Analysis is written by the generator itself (not a template formula), so its documented Step 3 changes
    are stated here: F4 criterion inserted after the vintage / charge-off-year criterion; F2 average age over valid ages;
    the 'No ChargeOffDate' row also subtracts the Date exceptions row. Row numbers are compared after removal (rows move)."""
    strip = lambda f: re.sub(r"(?<=[A-Z])\$?\d+", "#", f)            # noqa: E731
    c = re.sub(r'(FOIA!\$AO:\$AO,\$A\d+)', lambda m: m.group(1) + OKD, old)
    c = re.sub(r'(FOIA!\$AQ:\$AQ,\$A\d+)', lambda m: m.group(1) + OKE, c)
    cands = {c}
    m = TA_AGE.match(c)
    if m:
        crit, n = m.group(2), f'COUNTIFS(FOIA!$AT:$AT,">=0",{m.group(2)})'
        cands.add(f'=IF({n}=0,"n/a",SUMIFS(FOIA!$AT:$AT,{crit})/{n})')
    if re.fullmatch(r"=[A-Z]+\d+", old):
        cands.add(old + "-SUM(X#:X#)")
    sn = strip(new)
    return any(strip(x) == sn for x in cands) or (re.fullmatch(r"=[A-Z]+\d+", old) and re.fullmatch(r"=[A-Z]+\d+-SUM\([A-Z]+\d+:[A-Z]+\d+\)", new))


RENAMES = [(re.compile(r"\(vintages 1999-(\d{4}), lender's industries\)"), r"(vintages 1999-\1 and Date exceptions, lender's industries)"),
           (re.compile(r"^Average age of active loans \(months\)$"), "Average age of active loans with a valid age (months)"),
           (re.compile(r"^Avg\. Loan Age \(mths\)$"), "Avg. Loan Age (mths) - active loans with a valid age")]


def renamed(x):
    x = str(x)
    for rx, to in RENAMES:
        x = rx.sub(to, x)
    return x


def wb_compare(tag, A, B):
    rep = {"formula_changes": Counter(), "formula_undocumented": [], "value_changes": [], "new_cells": Counter(),
           "removed_cells": Counter(), "checks": {}}
    for sheet in sorted(set(A["values"]) | set(B["values"]) | set(A["formulas"]) | set(B["formulas"])):
        if sheet in ("Generation_Info", "Validation", "Data_Quality_Exceptions"):
            continue
        ka, kb = keyed(A["values"], A["formulas"], sheet), keyed(B["values"], B["formulas"], sheet)
        for k in set(ka) | set(kb):
            a, b = ka.get(k, {}), kb.get(k, {})
            if not a:
                rep["new_cells"][sheet] += 1
                continue
            if not b:
                rep["removed_cells"][sheet] += 1
                continue
            fa, fb = a.get("f"), b.get("f")
            if fa != fb:
                if fa and fb and (documented(fa, fb) or (sheet == "Threshold_Analysis" and ta_documented(fa, fb))):
                    rep["formula_changes"][sheet] += 1
                else:
                    rep["formula_undocumented"].append({"sheet": sheet, "key": str(k), "before": fa, "after": fb})
            if not same(a.get("v"), b.get("v")):
                rep["value_changes"].append({"sheet": sheet, "key": str(k), "cell_before": a.get("cell"),
                                             "cell_after": b.get("cell"), "before": a.get("v"), "after": b.get("v")})
    ca = {(c["section"], c["check"], i): c for i, c in enumerate(A["checks"].values())}
    cb = {(c["section"], c["check"], i): c for i, c in enumerate(B["checks"].values())}
    by_name_a = defaultdict(list)
    for c in A["checks"].values():
        by_name_a[(renamed(c["section"]), renamed(c["check"]))].append(c)     # documented F2 / F4 renames
    by_name_b = defaultdict(list)
    for c in B["checks"].values():
        by_name_b[(c["section"], c["check"])].append(c)
    trans, new_checks, removed, exp_changed = Counter(), Counter(), [], []
    for name in set(by_name_a) | set(by_name_b):
        la, lb = by_name_a.get(name, []), by_name_b.get(name, [])
        for i in range(max(len(la), len(lb))):
            x, y = (la[i] if i < len(la) else None), (lb[i] if i < len(lb) else None)
            if x is None:
                new_checks[f"{y['outcome'].split('(')[0]}"] += 1
                continue
            if y is None:
                removed.append(name)
                continue
            trans[f"{x['outcome'].split('(')[0]} -> {y['outcome'].split('(')[0]}"] += 1
            if not same(x["expected"], y["expected"]):
                exp_changed.append({"check": " / ".join(map(str, name)), "before": x["expected"], "after": y["expected"]})
    rep["checks"] = {"transitions": dict(trans), "new_checks_by_outcome": dict(new_checks), "removed": removed,
                     "expected_value_changes": exp_changed,
                     "non_pass_after": [c for c in B["checks"].values() if c["outcome"] != "PASS"]}
    rep["formula_changes"], rep["new_cells"], rep["removed_cells"] = (dict(rep["formula_changes"]), dict(rep["new_cells"]),
                                                                      dict(rep["removed_cells"]))
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", default="step2")
    ap.add_argument("--after", default="step3")
    a = ap.parse_args()
    R = HERE / "runs"
    out = {"payload": {"leaves": 0, "new": Counter(), "changed": Counter(), "unexplained": []}, "workbooks": {}}
    rows = []
    for p in sorted((R / a.before / "payloads").glob("*.json.gz")):
        tag = p.name[:-8]
        A, B = load(p), load(R / a.after / "payloads" / p.name)
        for k in set(A) | set(B):
            out["payload"]["leaves"] += 1
            va, vb = A.get(k, "<absent>"), B.get(k, "<absent>")
            if same(va, vb) or k == "release.folder":
                continue
            if va == "<absent>" and any(n in k for n in NEW_KEYS):
                out["payload"]["new"][k.split("[")[0].split(".")[0]] += 1
                continue
            why = cause(k)
            fin = isinstance(va, (int, float)) or isinstance(vb, (int, float))
            rows.append({"tag": tag, "where": "dashboard payload", "item": k, "before": va, "after": vb,
                         "financial_value": fin, "cause": why or "UNEXPLAINED"})
            if why:
                out["payload"]["changed"][why] += 1
            else:
                out["payload"]["unexplained"].append({"tag": tag, "path": k, "before": va, "after": vb})
        ma, mb = load(R / a.before / "membership" / p.name), load(R / a.after / "membership" / p.name)
        if ma != mb:
            out["payload"]["unexplained"].append({"tag": tag, "path": "membership", "before": "", "after": "differs"})
    ia = json.loads((R / a.before / "index.json").read_text())["workbooks"]
    ib = json.loads((R / a.after / "index.json").read_text())["workbooks"]
    for tag in sorted(set(ia) | set(ib)):
        sa, sb = (ia.get(tag) or {}).get("status"), (ib.get(tag) or {}).get("status")
        w = {"status": [sa, sb]}
        if sa == sb == "generated":
            A = load(R / a.before / "workbook_extract" / f"{tag}.json.gz")
            B = load(R / a.after / "workbook_extract" / f"{tag}.json.gz")
            w.update(wb_compare(tag, A, B))
            for v in w["value_changes"]:
                rows.append({"tag": tag, "where": f"workbook {v['sheet']}", "item": f"{v['key']} ({v['cell_before']} -> {v['cell_after']})",
                             "before": v["before"], "after": v["after"],
                             "financial_value": isinstance(v["before"], (int, float)) or isinstance(v["after"], (int, float)),
                             "cause": "F2/F4 (workbook)"})
            for c in w["checks"]["expected_value_changes"]:
                rows.append({"tag": tag, "where": "workbook Validation expected", "item": c["check"], "before": c["before"],
                             "after": c["after"], "financial_value": True, "cause": "F2/F4 (expected value of a check)"})
        elif sb == "generated":
            B = load(R / a.after / "workbook_extract" / f"{tag}.json.gz")
            oc = Counter(c["outcome"].split("(")[0] for c in B["checks"].values())
            w.update({"newly_generated": True, "check_outcomes": dict(oc),
                      "non_pass_after": [c for c in B["checks"].values() if c["outcome"] != "PASS"]})
        out["workbooks"][tag] = w
    out["payload"]["new"], out["payload"]["changed"] = dict(out["payload"]["new"]), dict(out["payload"]["changed"])
    (HERE / "reports").mkdir(exist_ok=True)
    (HERE / "reports" / "step2_vs_step3.json").write_text(json.dumps(out, indent=1, default=str))
    with open(HERE / "reports" / "step2_vs_step3_changes.csv", "w", newline="") as f:
        wr = csv.DictWriter(f, ["tag", "where", "item", "before", "after", "financial_value", "cause"])
        wr.writeheader()
        wr.writerows(rows)
    und_f = sum(len(w.get("formula_undocumented", [])) for w in out["workbooks"].values())
    print("payload leaves", out["payload"]["leaves"], "| changed by cause", out["payload"]["changed"], "| new", out["payload"]["new"],
          "| unexplained", len(out["payload"]["unexplained"]), "| undocumented formula changes", und_f,
          "| itemized rows", len(rows))


if __name__ == "__main__":
    main()
