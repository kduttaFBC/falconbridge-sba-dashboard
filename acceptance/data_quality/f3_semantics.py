"""F3 evidence: evaluate the generator's own Validation result / reason formulas in LibreOffice on synthetic cases.

Every case must come out as documented: only a matching value is PASS; an error in either cell, a missing workbook
value or a different value is FAIL with its reason; PASS + FAIL reconciles to the number of cases.
Usage: python acceptance/data_quality/f3_semantics.py   (writes acceptance/data_quality/reports/f3_semantics.json)
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bank_workbook_generator"))
from openpyxl import Workbook, load_workbook  # noqa: E402

from template_populator import reason_formula, result_formula  # noqa: E402 - the formulas under test

CASES = [  # label, expected cell, workbook cell, documented result, documented reason
    ("equal numbers", 17.19, 17.19, "PASS", None),
    ("within 1E-9 relative", 1000000, "=1000000*(1+1E-12)", "PASS", None),
    ("different numbers", 17.19, 17.2, "FAIL", "value differs"),
    ("workbook #VALUE! (DATEDIF start after end)", 17.19, '=DATEDIF(DATE(2026,10,1),DATE(2026,9,30),"m")', "FAIL", "calculation error"),
    ("workbook #DIV/0!", 0.05, "=1/0", "FAIL", "calculation error"),
    ("expected value is an error", "=NA()", 1, "FAIL", "calculation error"),
    ("workbook value missing", 459, '=""', "FAIL", "missing workbook value"),
    ("both blank (expected blank)", "", '=""', "PASS", None),
    ("equal text", "n/a", "n/a", "PASS", None),
    ("different text", "n/a", "0", "FAIL", "value differs"),
]


def main():
    tmp = Path(tempfile.mkdtemp(prefix="f3_"))
    wb = Workbook()
    ws = wb.active
    ws.title = "Validation"
    for i, (label, exp, got, _, _) in enumerate(CASES, start=2):
        ws.cell(i, 1, label)
        ws.cell(i, 6, exp)
        ws.cell(i, 7, got)
        ws.cell(i, 9, result_formula(f"F{i}", f"G{i}"))
        ws.cell(i, 10, reason_formula(f"F{i}", f"G{i}", f"I{i}"))
    last = 1 + len(CASES)
    ws["L1"], ws["M1"] = len(CASES), f'=COUNTIF(I2:I{last},"PASS")'
    ws["N1"], ws["O1"] = "=L1-M1", f'=COUNTIF(I2:I{last},"PASS")+COUNTIF(I2:I{last},"FAIL")'
    src = tmp / "f3.xlsx"
    wb.save(src)
    subprocess.run(["/opt/homebrew/bin/soffice", f"-env:UserInstallation=file://{tmp}/lo", "--headless", "--calc",
                    "--convert-to", "xlsx", "--outdir", str(tmp / "out"), str(src)], capture_output=True, timeout=300)
    r = load_workbook(tmp / "out" / "f3.xlsx", data_only=True)["Validation"]
    results, ok = [], True
    for i, (label, _, _, want, why) in enumerate(CASES, start=2):
        got, reason = r.cell(i, 9).value, r.cell(i, 10).value or None
        good = got == want and reason == why
        ok &= good
        results.append({"case": label, "result": got, "reason": reason, "documented": [want, why], "ok": good})
    rec = {"cases": len(CASES), "PASS": r["M1"].value, "FAIL": r["N1"].value, "PASS+FAIL literal": r["O1"].value}
    ok &= rec["PASS"] + rec["FAIL"] == len(CASES) == rec["PASS+FAIL literal"]
    out = {"all_as_documented": ok, "reconciliation": rec, "results": results, "evaluated_with": "LibreOffice headless"}
    (Path(__file__).parent / "reports").mkdir(exist_ok=True)
    (Path(__file__).parent / "reports" / "f3_semantics.json").write_text(json.dumps(out, indent=1))
    for x in results:
        print(("OK  " if x["ok"] else "BAD ") + f"{x['case']:45} {x['result']:5} {x['reason'] or ''}")
    print("reconciliation", rec, "ALL AS DOCUMENTED" if ok else "MISMATCH")


if __name__ == "__main__":
    main()
