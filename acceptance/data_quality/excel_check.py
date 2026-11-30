"""Desktop Excel compatibility record (run AFTER a person has recalculated and saved the workbook in Microsoft Excel).

Unattended Excel automation is blocked on this machine (macOS automation / file-access permission dialog), so the
recalculation is manual:
  1. In Microsoft Excel (desktop), open the generated workbook, e.g.
     acceptance/data_quality/checkpoints/step2/evidence/wellsfargo/step2_Wells_Fargo_..._20260930.xlsx
  2. Formulas > Calculation Options > Automatic; then Formulas > Calculate Now (Ctrl+Alt+F9 for a full recalculation).
  3. File > Save As > Excel Workbook (.xlsx) under a new name ending "_excel.xlsx" in acceptance/data_quality/excel/.
  4. python acceptance/data_quality/excel_check.py acceptance/data_quality/excel/<file>_excel.xlsx [--libreoffice <same
     workbook recalculated by LibreOffice>]
The report lists every Validation / Threshold_Analysis check outcome, the reconciliation status cells, every error
value outside the FOIA tab, and - when a LibreOffice recalculation exists - every computed value that differs between
the two applications (desktop Excel and LibreOffice compatibility are recorded separately).
Writes acceptance/data_quality/reports/excel_<file>.json.
"""
import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from capture import extract_workbook  # noqa: E402  (reads values; no application calculation)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("excel_file")
    ap.add_argument("--libreoffice")
    a = ap.parse_args()
    x = extract_workbook(a.excel_file, a.excel_file)
    rep = {"file": a.excel_file, "application": "Microsoft Excel (desktop) - recalculated and saved manually",
           "check_outcomes": dict(Counter(c["outcome"].split("(")[0] for c in x["checks"].values())),
           "non_pass": [c for c in x["checks"].values() if c["outcome"] != "PASS"],
           "summary": {"Validation": {k: x["values"].get("Validation", {}).get(k) for k in ("B3", "D3", "F3", "H3", "J3")},
                       "Threshold_Analysis": {k: x["values"].get("Threshold_Analysis", {}).get(k) for k in ("B5", "D5", "F5", "H5", "J5")}},
           "error_values": [(s, c, v) for s, vals in x["values"].items() for c, v in vals.items()
                            if isinstance(v, str) and v.startswith("#")][:200],
           "foia_helper_errors": x["foia_errors"]}
    if a.libreoffice:
        y = extract_workbook(a.libreoffice, a.libreoffice)
        diffs = []
        for s in set(x["values"]) & set(y["values"]):
            for c in set(x["values"][s]) | set(y["values"][s]):
                p, q = x["values"][s].get(c), y["values"][s].get(c)
                if isinstance(p, (int, float)) and isinstance(q, (int, float)):
                    if not math.isclose(p, q, rel_tol=1e-9, abs_tol=1e-9):
                        diffs.append((s, c, p, q))
                elif p != q and s != "Generation_Info":
                    diffs.append((s, c, p, q))
        rep["excel_vs_libreoffice"] = {"cells_differing": len(diffs), "first": diffs[:100]}
    out = HERE / "reports" / f"excel_{Path(a.excel_file).stem}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps({k: rep[k] for k in ("check_outcomes", "summary")}, default=str), "->", out)


if __name__ == "__main__":
    main()
