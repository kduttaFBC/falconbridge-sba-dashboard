"""Eligibility reconciliation, Excel audit downloads, traceability, and the two verified-defect corrections
(P-03 LIQUID column on vintage rows; D-01 drill-down Date-exception rule).

Expected values were established independently (reports/investigation_2026-12-02, read-only scripts over the FOIA files)
before this code was written. The LibreOffice recalculation test runs only when soffice is installed."""
import csv
import glob
import os
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FBX_APP_DATA", tempfile.mkdtemp(prefix="fbx_elig_test_"))
from openpyxl import load_workbook            # noqa: E402

from webapp import analysis as AN             # noqa: E402
from webapp import audit_export as AX         # noqa: E402
from webapp import eligibility as EL          # noqa: E402
from webapp import generator_bridge as GB     # noqa: E402
from webapp import lending_activity as LA     # noqa: E402
from webapp import traceability as TR         # noqa: E402

P = "20260930"
pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / P).exists(), reason="release folder absent")
BOH, GLACIER, SHOREHAM = ("Bank of Hope", "CA", "26610"), ("Glacier Bank", "MT", "30788"), ("Shoreham Bank", "RI", "27417")
GRASSHOPPER, LIVE_OAK = ("Grasshopper Bank National Association", "NY", "59113"), ("Live Oak Banking Company", "NC", "58665")


def _payload(bank, period=P, h=None):
    sel = GB.resolve(period, *bank)
    return sel, AN.compute(period, sel, 350000, h)


@pytest.mark.parametrize("bank, source, cancld, commit, pif, chg, eligible", [
    (BOH, 39975, 2522, 100, 32, 33, 37287), (GLACIER, 8310, 680, 15, 9, 0, 7606), (SHOREHAM, 1404, 195, 10, 0, 0, 1199)])
def test_eligibility_waterfall_matches_the_independent_reconciliation(bank, source, cancld, commit, pif, chg, eligible):
    e = _payload(bank)[1]["eligibility"]
    det = {d["category"]: d["loans"] for x in e["exclusions"] for d in x["detail"]}
    assert e["source"]["loans"] == source and e["eligible"]["loans"] == eligible
    assert det.get(EL.REASON_LABELS["LoanStatus = CANCLD"]) == cancld and det.get(EL.COMMIT) == commit
    assert det.get(EL.MISSING_PIF, 0) == pif and det.get(EL.MISSING_CO, 0) == chg
    # F-006 (15 December 2026): BoH's loan disbursed 2028-06-18 and paid in full 2005-11-30 is excluded
    assert det.get(EL.REASON_LABELS[GB.S.DATE_ORDER_REASON], 0) == (1 if bank == BOH else 0)
    assert all(e["checks"].values())


def test_template_method_and_the_1030_vs_1029_explanation():
    e = _payload(BOH)[1]["eligibility"]
    tm = e["template_method"]
    # F-006: the one date exception (disbursed 2028, paid 2005) is now excluded, so the gap is the 1029 N/A loans
    assert e["na"]["loans"] == 1029 and e["date_exceptions"]["loans"] == 0
    assert tm["loans"] == 36258 and e["analysis"]["loans"] - tm["loans"] == 1029
    assert tm["orig"] == pytest.approx(8586637538.0)
    assert tm["cum_def"] == pytest.approx(0.104305, abs=5e-7) and tm["cum_loss"] == pytest.approx(0.066094, abs=5e-7)
    chg = next(d for x in e["exclusions"] for d in x["detail"] if d["category"] == EL.MISSING_CO)
    assert chg["chargeoff"] == pytest.approx(555225.79)


def test_reconciliation_does_not_change_the_eligible_population_or_figures():
    sel, p = _payload(SHOREHAM)
    ext, _ = AN.bank_data(P, sel)
    assert len(ext["rows"]) == p["identity"]["eligible"] == 1199
    assert all(GB.S.EXCLUSION_FIELD not in r for r in ext["rows"])
    assert sum(ext["excluded"].values()) == len(ext["excluded_rows"]) == 205
    t = p["bank"]["full"]["total"]["total"]
    assert t["loans"] == 1199 and t["cum_def"] == pytest.approx(0.049295671, abs=1e-9)


def test_finwise_june_release_ties_to_the_client_loan_sheet():
    if not (ROOT / "source_data" / "20260630").exists():
        pytest.skip("June release absent")
    e = _payload(("FinWise Bank", "UT", "35323"), "20260630")[1]["eligibility"]
    assert e["eligible"]["loans"] == 914


def _build(bank, section):
    sel, p = _payload(bank)
    ext, _ = AN.bank_data(P, sel)
    as_of = date.fromisoformat(p["criteria"]["as_of"])
    labels = [r["name"] for r in p["bank"]["full"]["total"]["industry"]]
    tabs = GB.B.tables(AN.bench_data(P, 350000), labels, as_of.year)
    return ext, AX.build(section, p, ext, ext["rows"], as_of, AN.status_map(), AN.horizon(P), 350000, tabs=tabs)


@pytest.mark.parametrize("section", list(AX.SECTIONS))
def test_audit_download_structure_and_no_borrower_data(section):
    ext, (path, st) = _build(SHOREHAM, section)
    try:
        wb = load_workbook(path, read_only=True)
        names = wb.sheetnames
        assert names[:3] == ["README", "Loans", "Calc"] and "Filters" in names and "Methods" in names
        rows = list(wb["Loans"].iter_rows(values_only=True))
        assert len(rows) - 1 == st["loans"] == (1404 if section == "eligibility" else 1199)
        header = rows[0]
        assert not any(f in str(h) for h in header for f in AX.FORBIDDEN_FIELDS)
        text = {str(v) for r in rows for v in r if isinstance(v, str)}
        borrowers = {r.get(f, "").strip() for r in ext["rows"] + ext["excluded_rows"] for f in AX.FORBIDDEN_FIELDS[:2]}
        assert not (text & {b for b in borrowers if len(b) > 6})
        calc = list(wb["Calc"].iter_rows(min_row=2, max_row=40, values_only=True))
        assert all(isinstance(r[9], str) and r[9].startswith("=") for r in calc)      # recomputed = live formula
    finally:
        os.unlink(path)


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice not installed")
@pytest.mark.parametrize("section", list(AX.SECTIONS))
def test_audit_download_recalculates_with_every_check_passing(section, tmp_path):
    _, (path, _) = _build(SHOREHAM, section)
    try:
        subprocess.run(["soffice", f"-env:UserInstallation=file://{tmp_path}/lo", "--headless", "--convert-to",
                        "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,false,false,false,-1", "--outdir",
                        str(tmp_path), path], check=True, capture_output=True, timeout=900)
    finally:
        os.unlink(path)
    calc = next(f for f in glob.glob(str(tmp_path / "*-Calc.csv")))
    checks = [r[13] for r in csv.reader(open(calc)) if len(r) > 13 and r[0] != "Check #"]
    assert checks and "FAIL" not in checks and checks.count("PASS") > len(checks) // 2


@pytest.mark.parametrize("bank, dim, value, has_dx", [(GRASSHOPPER, "year", "2026", True),
                                                      (GRASSHOPPER, "industry", "Residential Remodelers", True),
                                                      (BOH, "industry", "Hotels (except Casino Hotels) and Motels", False)])
def test_drilldown_applies_the_date_exception_rule(bank, dim, value, has_dx):
    sel, p = _payload(bank)
    ext, _ = AN.bank_data(P, sel)
    sm, a = AN.status_map(), p["activity"]
    as_of = date.fromisoformat(a["as_of"])
    agg = LA.aggregate(a, dim, value)
    before = LA.loan_rows(LA.select(ext["rows"], sm, dim, value), sm)["totals"]
    after = LA.loan_rows(LA.select(ext["rows"], sm, dim, value, as_of=as_of), sm)["totals"]
    # the defect: Date exceptions were listed. BoH's only one (disbursed 2028, paid 2005) is excluded by F-006
    assert (before["loans"] > agg["loans"]) is has_dx
    assert after["loans"] == agg["loans"] and all(LA.reconcile(after, agg).values())


def test_drilldown_charge_off_after_the_reporting_date():
    sel, p = _payload(LIVE_OAK)
    ext, _ = AN.bank_data(P, sel)
    sm, a = AN.status_map(), p["activity"]
    as_of = date.fromisoformat(a["as_of"])
    for e in a["chargeoff_events"]["annual"]:
        t = LA.loan_rows(LA.select(ext["rows"], sm, "chargeoff_year", str(e["period"]), as_of=as_of), sm)["totals"]
        assert t["loans"] == e["loans"] and t["gross_chargeoff"] == pytest.approx(e["gross_chargeoff"])


def test_liquid_column_uses_the_template_liquid_formula_on_every_vintage_row(tmp_path):
    sel = GB.resolve(P, *SHOREHAM)
    path, _ = GB.generate(P, sel, tmp_path / "w", "test", lambda *_: None, threshold=350000)
    wb = load_workbook(path)
    ws = wb["PerformanceSummary"]
    rows = [r for r in range(15, 120) if isinstance(ws.cell(r, 1).value, int) or
            (isinstance(ws.cell(r, 1).value, str) and ws.cell(r, 1).value.startswith("=A"))]
    vint = [r for r in rows if "FOIA!$AO:$AO" in str(ws[f"K{r}"].value)]
    assert len(vint) >= 36
    for r in vint:
        v = str(ws[f"V{r}"].value)
        assert '"LIQUID"' in v and f"/$M{r}" in v and "FOIA!$AL" not in v, (r, v)
    checks = [row for row in wb["Validation"].iter_rows(values_only=True) if row and row[1] == "LIQUID (%)"]
    sections = {row[0] for row in checks}
    assert "PerformanceSummary total (row 6)" in sections
    assert "Vintage 1992" in sections and "Vintage 1999" in sections   # rows the template defect affected (P-03)


def test_traceability_registry_is_complete_for_every_section():
    keys = {k for ks in TR.SECTION_KEYS.values() for k in ks}
    assert keys <= set(TR.BY_KEY)
    for e in TR.REGISTRY:
        assert e["coverage"].split(" ")[0] in ("Complete", "Partial", "Missing", "Defective", "Dependent")
        assert e["approval"] and e["population"]


def test_dashboard_shows_the_reconciliation_and_serves_audit_downloads():
    from fastapi.testclient import TestClient
    from webapp import app as A
    client = TestClient(A.app)
    q = "period=20260930&name=Shoreham+Bank&state=RI&cert=27417"
    page = client.get("/dashboard?" + q).text
    assert "Eligibility and population reconciliation" in page and "Excel audit downloads" in page
    assert "How each figure is calculated" in page and "/dashboard/audit.xlsx?" in page
    assert "1,404" in page and "1,199" in page
    before = set(Path(tempfile.gettempdir()).glob("audit_*.xlsx"))
    r = client.get(f"/dashboard/audit.xlsx?{q}&threshold=350000&section=eligibility")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "Audit_eligibility_Shoreham_Bank_20260930.xlsx" in r.headers["content-disposition"]
    assert r.content[:2] == b"PK"
    assert client.get(f"/dashboard/audit.xlsx?{q}&section=BorrName").status_code == 400
    assert set(Path(tempfile.gettempdir()).glob("audit_*.xlsx")) <= before    # temporary file deleted after sending
