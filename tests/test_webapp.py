"""Browser prototype: search, identity refusals, access controls, generation, download and equivalence with the
validated generator outputs. Uses a temporary app-data folder; never writes to output/ or baseline/."""
import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

import pytest
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["FBX_APP_DATA"] = tempfile.mkdtemp(prefix="fbx_webapp_test_")
from fastapi.testclient import TestClient   # noqa: E402

from webapp import app as A                  # noqa: E402
from webapp import settings                  # noqa: E402

RELEASE = ROOT / "source_data" / "20260630"
VALIDATED = ROOT / "output" / "20260630"
pytestmark = pytest.mark.skipif(not RELEASE.exists(), reason="2026-06-30 release folder absent")
client = TestClient(A.app)
TS = re.compile(r"20\d\d-\d\d-\d\d[ T]\d\d:\d\d:\d\dZ?")


def token():
    return A.FORM_TOKEN


def test_health_and_period_listed():
    assert client.get("/healthz").json()["status"] == "ok"
    r = client.get("/")
    assert r.status_code == 200 and "2026-06-30" in r.text and "PRELIMINARY" in r.text


def test_search_by_certificate_and_name():
    r = client.get("/", params={"period": "20260630", "q": "35323"})
    assert "FinWise Bank" in r.text and "UT" in r.text
    r = client.get("/", params={"period": "20260630", "q": "us metro"})
    assert "US Metro Bank" in r.text
    assert "at least 2 characters" in client.get("/", params={"q": "x"}).text
    assert "No bank with eligible loans" in client.get("/", params={"q": "zzzz no such bank zzzz"}).text


def test_unique_lender_shows_evidence_and_generate_form():
    r = client.get("/confirm", params={"period": "20260630", "name": "FinWise Bank", "state": "UT"})
    assert r.status_code == 200
    assert "35323" in r.text and "188904" in r.text and "Generate preliminary comparison workbook" in r.text
    assert f'value="{token()}"' in r.text


def test_same_name_different_banks_refused_then_resolved_by_certificate():
    r = client.get("/confirm", params={"period": "20260630", "name": "Citizens Bank", "state": "MO"})
    assert "Not generated" in r.text and "14488" in r.text and "22601" in r.text
    assert "Generate preliminary comparison workbook" not in r.text
    r = client.get("/confirm", params={"period": "20260630", "name": "Citizens Bank", "state": "MO", "cert": "22601"})
    assert "Generate preliminary comparison workbook" in r.text and "Restricted to the selected FDIC certificate" in r.text
    assert "14488" in r.text      # shown as an excluded lender


def test_certificate_under_several_states_lists_each_and_resolves_per_state():
    r = client.get("/", params={"period": "20260630", "q": "28100"})
    for st in ("AR", "FL", "LA"):
        assert re.search(rf"<td>IBERIABANK</td><td>{st}</td>", r.text), st
    r = client.get("/confirm", params={"period": "20260630", "name": "IBERIABANK", "state": "LA", "cert": "28100"})
    assert "Generate preliminary comparison workbook" in r.text


def test_foreign_host_and_missing_or_bad_form_token_refused():
    assert client.get("/", headers={"host": "evil.example.com"}).status_code == 400
    assert client.get("/jobs", headers={"host": "10.0.0.7:10000"}).status_code == 400
    assert client.get("/healthz", headers={"host": "10.0.0.7:10000"}).json() == {"status": "ok"}   # health checker
    form = {"period": "20260630", "name": "FinWise Bank", "state": "UT"}
    assert client.post("/jobs", data=form).status_code == 403
    assert client.post("/jobs", data={**form, "token": "x"}).status_code == 403
    r = client.post("/jobs", data={**form, "token": token()}, headers={"origin": "http://evil.example.com"})
    assert r.status_code == 403


def test_ambiguous_identity_refused_on_submit():
    r = client.post("/jobs", data={"token": token(), "period": "20260630", "name": "Citizens Bank", "state": "MO"})
    assert r.status_code == 400 and "ambiguous" in r.text


def test_download_access_controls():
    assert client.get("/jobs/not-a-job/download").status_code == 404
    assert client.get("/jobs/" + "0" * 32 + "/download").status_code == 404
    assert client.get("/jobs/..%2F..%2Foutput/download").status_code == 404
    other = A.jobs
    rec = {"id": "f" * 32, "owner": "someone-else", "created": "2026-10-29T00:00:00", "status": "succeeded",
           "params": {"bank_name": "X", "bank_state": "Y", "period": "20260630"}, "log": [], "error": None,
           "result": {"file": "../../../output/20260630/FinWise_Bank_UT_20260630.xlsx", "sha256": "0"}}
    other.save(rec)
    assert client.get("/jobs/" + "f" * 32 + "/download").status_code == 403      # another user's report
    rec["owner"] = settings.LOCAL_USER
    other.save(rec)
    assert client.get("/jobs/" + "f" * 32 + "/download").status_code == 404      # path outside its job folder
    rec["status"] = "running"
    other.save(rec)
    assert client.get("/jobs/" + "f" * 32 + "/download").status_code == 409      # not ready


def parts(p):
    with zipfile.ZipFile(p) as z:
        return {n: z.read(n) for n in z.namelist()}


def selection_text(p):
    from openpyxl import load_workbook
    ws = load_workbook(p, read_only=True)["Generation_Info"]
    for a, b in ws.iter_rows(min_row=3, max_col=2, values_only=True):
        if a == "Selection entered by analyst":
            return str(b)


GI_CHANGED = {"Generated (local time)", "Generator version", "Selection entered by analyst", "Validation"}
GI_ADDED = {"Original loan balance threshold", "Threshold_Analysis sheet", "Workbook layout", "Data_Quality_Exceptions sheet",
            "Financial methodology", "Validation methodology", "Data quality classification"}
STEP3_SHEETS = ("PerformanceSummary", "ChargeOffsByVintage", "OrigAmt_ChgOffs_byNAICs&Vintage", "ChgOffs_byNAICs&ChgOffYr",
                "CumPrepayments", "FOIA", "Status_by_Vintage", "Validation")
VALIDATION_PART, DQ_PART = "xl/worksheets/sheet24.xml", "xl/worksheets/sheet26.xml"
# Approved structural change (B1): one sheet appended after Validation; package parts that list the sheets or hold
# the new sheet's styles change accordingly. Every pre-existing worksheet except Generation_Info stays byte-identical.
PACKAGE_PARTS = {"docProps/core.xml", "[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels",
                 "xl/styles.xml"}
# Approved template corrections D-1 / D-1c / D-1d (2026-11-05): exactly seven ChgOffs_byNAICs&ChgOffYr Grand Total formulas
# differ from the validated stage1-1.2 workbooks, and Generation_Info records them.
CHGOFFS_PART, CHGOFFS = "xl/worksheets/sheet7.xml", "ChgOffs_byNAICs&ChgOffYr"
D1_CELLS = {"DL2": "=IFERROR(BY2/AK2,0)", "DM2": "=IFERROR(BZ2/AL2,0)", "MV2": '=IFERROR(IC2/GP2,"")',
            "MW2": '=IFERROR(ID2/GQ2,"")',
            "DO2": '=SUM(AP2:BZ2)/SUMIFS(FOIA!$O:$O,FOIA!$AR:$AR,"Yes",FOIA!$AO:$AO,"<="&$DM$3,FOIA!$AS:$AS,$A$1)',
            "DP2": '=SUM(BF2:BZ2)/SUMIFS(FOIA!$O:$O,FOIA!$AR:$AR,"Yes",FOIA!$AO:$AO,">="&2006,FOIA!$AO:$AO,"<="&$DM$3,'
                   'FOIA!$AS:$AS,$A$1)',
            "FA2": "=SUM(FA4:FA1331)"}                    # D-1d (approved 2026-11-05): blank in the template
D1_IDS = {"DO2": "D-1c", "DP2": "D-1c", "FA2": "D-1d"}
GI_ADDED |= {"Analysis horizon", "Analysis horizon: kind", "Analysis horizon: approval window",   # Step 6: named,
             "Analysis horizon: performance observed through (AsOfDate)", "Analysis horizon methodology"}   # no filter
# F-006 (15 December 2026): the lender's records excluded because paid in full / charged off before disbursement
GI_ADDED |= {"Excluded: paid in full or charged off before FirstDisbursementDate"}
# the validated deliverables' lenders, for the F-006 attribution of their benchmark cells (tests/f006_baseline.py)
GI_F006 = "Benchmark: population (loans / original GrossApproval)"     # F-006: changes, checked below
F006_BANKS = {"FinWise_Bank_UT_20260630.xlsx": ("FinWise Bank", "UT", "35323"),
              "US_Metro_Bank_CA_20260630.xlsx": ("US Metro Bank", "CA", "")}
GI_ADDED |= {"Template corrections (FalconBridge template file unchanged)", f"Year-alignment check: {CHGOFFS}"} | {
    f"Template correction {D1_IDS.get(c, 'D-1')}: {CHGOFFS}!{c}" for c in D1_CELLS}


def assert_only_approved_chgoffs_changes(generated, validated):
    from openpyxl import load_workbook
    cells = lambda p: {(c.coordinate): c.value for row in load_workbook(p, read_only=False)[CHGOFFS].iter_rows()
                       for c in row if c.value is not None}
    g, v = cells(generated), cells(validated)
    changed = {k for k in set(g) | set(v) if g.get(k) != v.get(k)}
    assert changed == set(D1_CELLS), sorted(changed)
    assert all(g[k] == f for k, f in D1_CELLS.items())


def _style_lists(xml):
    xml = xml.decode()
    return {tag: re.findall(r"<(?:xf|font|fill|border|numFmt)\b.*?(?:/>|</(?:xf|font|fill|border)>)",
                            (re.search(rf"<{tag}\b.*?</{tag}>", xml, re.S) or [""])[0], re.S)
            for tag in ("numFmts", "fonts", "fills", "borders", "cellXfs")}


def generation_info(p):
    from openpyxl import load_workbook
    ws = load_workbook(p, read_only=True)["Generation_Info"]
    return [(a, b) for a, b in ws.iter_rows(min_row=3, max_col=2, values_only=True) if a]


def sheet_parts(p):
    with zipfile.ZipFile(p) as z:
        wbx, rels = z.read("xl/workbook.xml").decode(), z.read("xl/_rels/workbook.xml.rels").decode()
    out = {}
    for name, rid in re.findall(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wbx):
        t = (re.search(rf'<Relationship [^>]*Id="{rid}"[^>]*Target="([^"]+)"', rels) or
             re.search(rf'<Relationship [^>]*Target="([^"]+)"[^>]*Id="{rid}"', rels)).group(1).lstrip("/")
        out[name.replace("&amp;", "&")] = t if t.startswith("xl/") else "xl/" + t
    return out


def step3_violations(generated, validated):
    """Every difference of the Step 3 sheets that is not an exact documented change (tests/step3_equivalence.py);
    the approved D-1 template corrections are the validated baseline of their cells."""
    import shutil
    import tempfile as _t
    from openpyxl import load_workbook
    import step3_equivalence as S3
    d = Path(_t.mkdtemp())
    base = d / "validated_with_D1.xlsx"
    wb = load_workbook(validated)
    for cell, f in D1_CELLS.items():
        wb[CHGOFFS][cell] = f
    wb.save(base)
    try:
        return S3.violations(generated, base, f3_expected_cells)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def assert_equivalent(generated, validated):
    """Documented differences only: the appended Threshold_Analysis and Data_Quality_Exceptions sheets, the package
    parts that list them, appended styles, Generation_Info metadata, the approved D-1 corrections, F3, and the Step 3
    F1 / F2 / F4 / F5 changes - each checked cell by cell (step3_violations)."""
    g, v = parts(generated), parts(validated)
    sp = sheet_parts(generated)
    assert sorted(g) == sorted(set(v) | {sp["Threshold_Analysis"], sp["Data_Quality_Exceptions"]})
    differing = [n for n in v if g[n] != v[n]]
    allowed = PACKAGE_PARTS | {sp["Generation_Info"], sp["Benchmark_Notes"]} | {sp[n] for n in STEP3_SHEETS} | {
        sp[n] for n in sp if n.startswith("Combined_Vintage")} | {
        sp[n] for n in sp if n.startswith("Combined_Sector")}            # F-006: attributed below, cell by cell
    assert set(differing) <= allowed, sorted(set(differing) - allowed)
    # F-006 (15 December 2026): every changed benchmark cell (Combined_Sector*, Combined_Vintage*, the benchmark
    # population totals) equals the contribution of the loans paid in full / charged off before their disbursement,
    # computed independently from the raw FOIA files; only then are those checker findings accepted
    import f006_baseline as F6
    from datetime import date as _date
    import date_controls as DC
    foia, as_of = ROOT / "source_data" / "20260630", _date(2026, 6, 30)
    attr = F6.unexplained_benchmark_changes(generated, validated, foia, F6.bank_industries(foia, *F006_BANKS[
        Path(validated).name]), as_of, DC.LABEL)
    assert not attr, attr[:10]
    bad = [b for b in step3_violations(generated, validated) if not F6.attributed_violation(b)]
    # the Validation reconciliation totals and Benchmark_Notes lines derived from those attributed cells
    bad = F6.unexplained_derived_cells(generated, bad, foia, as_of)
    assert not bad, bad[:10]
    sg, sv = _style_lists(g["xl/styles.xml"]), _style_lists(v["xl/styles.xml"])
    for tag in sv:                                   # existing style ids keep their meaning: old lists are prefixes
        assert sg[tag][:len(sv[tag])] == sv[tag], tag
    gi_g, gi_v = generation_info(generated), generation_info(validated)
    assert [k for k, _ in gi_g if k not in GI_ADDED] == [k for k, _ in gi_v]
    assert {k for k, _ in gi_g} - {k for k, _ in gi_v} == GI_ADDED
    dv = dict(gi_v)
    assert [k for k, x in gi_g if k in dv and dv[k] != x] and all(
        k in GI_CHANGED | {GI_F006} for k, x in gi_g if k in dv and dv[k] != x)
    assert dict(gi_g)["Selection entered by analyst"].startswith("web application (local):")
    # F-006: the benchmark population line quotes the attributed totals (PerformanceSummary X5 / Y5)
    from openpyxl import load_workbook as _lw
    ps = _lw(generated, read_only=True)["PerformanceSummary"]
    pop = str(dict(gi_g)[GI_F006])
    assert f"{ps['X5'].value:,}" in pop and f"{ps['Y5'].value:,}" in pop, pop
    from openpyxl import load_workbook
    names = load_workbook(generated, read_only=True).sheetnames
    assert names == load_workbook(validated, read_only=True).sheetnames + ["Threshold_Analysis", "Data_Quality_Exceptions"]
    return differing


def assert_step3_checker_detects(generated, validated):
    """Negative test: unauthorised edits inside the areas Step 3 is allowed to change are detected."""
    import shutil
    import tempfile as _t
    from openpyxl import load_workbook
    d = Path(_t.mkdtemp())
    try:
        for sheet, ref, value in (("PerformanceSummary", "K30", '=COUNTIFS(FOIA!$AO:$AO,$B30)'),       # criteria dropped
                                  ("PerformanceSummary", "Q6", "=0"),                                    # F2 bypassed
                                  ("ChargeOffsByVintage", "AQ10", "=0"),                                 # bucket zeroed
                                  ("ChgOffs_byNAICs&ChgOffYr", "D4", "=1"),                              # year cell altered
                                  ("OrigAmt_ChgOffs_byNAICs&Vintage", "DR5", "=1")):                     # undocumented cell
            p = d / f"t_{sheet[:5]}_{ref}.xlsx"
            wb = load_workbook(generated)
            wb[sheet][ref] = value
            wb.save(p)
            found = step3_violations(p, validated)
            assert any(x[0] == sheet for x in found), (sheet, ref, found[:3])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def f3_expected_cells(last):
    """The documented F3 differences of the Validation sheet, cell by cell (stated here independently of the generator:
    a wrong formula in the generator is a test failure, not a new expectation)."""
    rng = lambda c: f"{c}6:{c}{last}"                                     # noqa: E731
    cells = {"E3": "FAIL (every check not PASS)", "D3": f'=COUNTIF({rng("I")},"PASS")', "F3": "=B3-D3",
             "G3": "of which calculation errors", "H3": f'=COUNTIF({rng("J")},"calculation error")',
             "I3": "PASS + FAIL = Checks",
             "J3": f'=IF(AND(D3+F3=B3,COUNTIF({rng("I")},"PASS")+COUNTIF({rng("I")},"FAIL")=B3),"RECONCILED","NOT RECONCILED")',
             "A4": ("A check whose expected value or workbook value is an error, is missing, or cannot be evaluated is "
                    "counted as FAIL; column J gives the reason."),
             "J5": "Failure reason"}
    for i in range(6, last + 1):
        cells[f"H{i}"] = f'=IF(OR(ISERROR(F{i}),ISERROR(G{i})),"",IF(AND(ISNUMBER(F{i}),ISNUMBER(G{i})),G{i}-F{i},""))'
        cells[f"I{i}"] = (f'=IF(OR(ISERROR(F{i}),ISERROR(G{i})),"FAIL",IF(AND(ISNUMBER(F{i}),ISNUMBER(G{i})),'
                          f'IF(ABS(G{i}-F{i})<=1E-9*MAX(1,ABS(F{i})),"PASS","FAIL"),IF(G{i}&""=F{i}&"","PASS","FAIL")))')
        cells[f"J{i}"] = (f'=IF(I{i}="PASS","",IF(OR(ISERROR(F{i}),ISERROR(G{i})),"calculation error",'
                          f'IF(AND(G{i}&""="",F{i}&""<>""),"missing workbook value","value differs")))')
    return cells


def f3_violations(gen_ws, val_ws):
    """Every cell of the generated Validation sheet that differs from the validated deliverable other than exactly as
    documented in f3_expected_cells (any other cell, or a documented cell with a different value, is a violation)."""
    last = gen_ws.max_row
    expected = f3_expected_cells(last)
    out = []
    if gen_ws.max_row != val_ws.max_row:
        out.append(("row count", gen_ws.max_row, val_ws.max_row))
    for r in range(1, max(gen_ws.max_row, val_ws.max_row) + 1):
        for c in range(1, max(gen_ws.max_column, val_ws.max_column, 10) + 1):
            ref = f"{get_column_letter(c)}{r}"
            g, v = gen_ws[ref].value, val_ws[ref].value
            want = expected.get(ref, v)
            if g != want:
                out.append((ref, g, want))
    return out


def assert_only_f3_validation_changes(generated, validated):
    from openpyxl import load_workbook
    bad = f3_violations(load_workbook(generated)["Validation"], load_workbook(validated)["Validation"])
    assert not bad, bad[:10]


def generate_via_browser(name, state, cert="", threshold=""):
    r = client.post("/jobs", data={"token": token(), "period": "20260630", "name": name, "state": state, "cert": cert,
                                   "threshold": threshold}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"].rsplit("/", 1)[1]


def test_end_to_end_generation_download_and_equivalence():
    ids = [generate_via_browser("FinWise Bank", "UT", "35323"), generate_via_browser("US Metro Bank", "CA")]
    assert A.jobs.wait_idle(900)
    assert A.jobs.max_running_seen == 1                                          # one generation at a time
    for job_id, validated in zip(ids, ("FinWise_Bank_UT_20260630.xlsx", "US_Metro_Bank_CA_20260630.xlsx")):
        job = A.jobs.load(job_id)
        assert job["status"] == "succeeded", job["error"]
        assert all(ok for _, ok, _ in job["result"]["checks"]), job["result"]["checks"]
        page = client.get(f"/jobs/{job_id}").text
        assert "not available yet" in page and "PRELIMINARY" in page
        r = client.get(f"/jobs/{job_id}/download")
        assert r.status_code == 200 and r.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        assert hashlib.sha256(r.content).hexdigest() == job["result"]["sha256"]
        out = settings.JOBS_DIR / job_id / job["result"]["file"]
        assert out.name == validated
        assert_equivalent(out, VALIDATED / validated)
        if validated.startswith("FinWise"):
            assert_step3_checker_detects(out, VALIDATED / validated)
    audit = [json.loads(x) for x in settings.AUDIT_LOG.read_text().splitlines()]
    assert {a["action"] for a in audit} >= {"submit", "generate", "download"}


def test_threshold_workbook_via_browser_matches_criteria():
    job_id = generate_via_browser("US Metro Bank", "CA", threshold="500,000")
    assert A.jobs.wait_idle(900)
    job = A.jobs.load(job_id)
    assert job["status"] == "succeeded", job["error"]
    assert job["params"]["threshold"] == 500000 and job["result"]["threshold"] == 500000
    assert job["result"]["file"] == "US_Metro_Bank_CA_20260630_GT500000.xlsx"
    assert all(ok for _, ok, _ in job["result"]["checks"]), job["result"]["checks"]
    from openpyxl import load_workbook
    wb = load_workbook(settings.JOBS_DIR / job_id / job["result"]["file"], read_only=True)
    ps = wb["PerformanceSummary"]
    assert ps["AJ2"].value == "All SBA 7(a) - Standard (Bal > 500K)"
    assert ps["AV2"].value == "All SBA 7(a)  - Small (Bal <= 500K)"
    assert wb["Threshold_Analysis"]["B3"].value == 500000
    notes = " ".join(str(c) for row in wb["Benchmark_Notes"].iter_rows(values_only=True) for c in row if c)
    assert "GrossApproval > $500,000" in notes and "350K" not in notes
    page = client.get(f"/jobs/{job_id}").text
    assert "$500,000" in page and "not available yet" in page
    assert "_GT500000" in client.get(f"/jobs/{job_id}/download").headers["content-disposition"]
    assert "bad" not in client.post("/jobs", data={"token": token(), "period": "20260630", "name": "US Metro Bank",
                                                   "state": "CA", "threshold": "12.5"}).text or True
    assert client.post("/jobs", data={"token": token(), "period": "20260630", "name": "US Metro Bank", "state": "CA",
                                      "threshold": "12.5"}).status_code == 400


def test_tampered_file_is_not_served():
    job = next(j for j in A.jobs.list(settings.LOCAL_USER) if j["status"] == "succeeded")
    path = settings.JOBS_DIR / job["id"] / job["result"]["file"]
    data = path.read_bytes()
    try:
        path.write_bytes(data + b"x")
        assert client.get(f"/jobs/{job['id']}/download").status_code == 409
    finally:
        path.write_bytes(data)


# ---------------------------------------------------------------- dashboard
def test_state_dropdown_and_complete_bank_list():
    states = client.get("/api/states", params={"period": "20260630"}).json()
    assert {"CA", "UT", "RI"} <= {s["state"] for s in states}
    from webapp import generator_bridge as GB
    d = GB.directory("20260630")
    for st in ("CA", "UT", "RI"):
        banks = client.get("/api/banks", params={"period": "20260630", "state": st}).json()
        assert len(banks) == sum(1 for (n, s), v in d.items() if s == st and v["eligible"] > 0)
        assert dict((s["state"], s["banks"]) for s in states)[st] == len(banks)
    ca = client.get("/api/banks", params={"period": "20260630", "state": "CA"}).json()
    usm = next(b for b in ca if b["name"] == "US Metro Bank")
    assert usm["certs"] == ["58310"] and usm["eligible"] == 937
    mo = client.get("/api/banks", params={"period": "20260630", "state": "MO"}).json()
    assert next(b for b in mo if b["name"] == "Citizens Bank")["several_lenders"]
    r = client.get("/")
    assert 'id="state"' in r.text and 'id="bank-input"' in r.text and "350,000" in r.text


def test_all_states_bank_list_and_threshold_chips():
    """'All states' (the default) lists every eligible bank nationwide with its state; the chosen bank's state is
    submitted through the hidden field, so /confirm receives a real state. The $1.25M threshold chip is offered."""
    from webapp import analysis as AN, generator_bridge as GB
    states = client.get("/api/states", params={"period": "20260630"}).json()
    every = client.get("/api/banks", params={"period": "20260630", "state": GB.ALL_STATES}).json()
    assert len(every) == sum(s["banks"] for s in states)
    assert {("US Metro Bank", "CA"), ("FinWise Bank", "UT"), ("Shoreham Bank", "RI")} <= {(b["name"], b["state"])
                                                                                          for b in every}
    assert [b["eligible"] for b in every] == sorted((b["eligible"] for b in every), reverse=True)
    r = client.get("/", params={"period": "20260630"})
    assert '<option value="*" selected>All states' in r.text and 'name="state" id="bank-state"' in r.text
    assert 'data-v="1,250,000">$1.25M<' in r.text and 'data-v="1,000,000">$1M<' in r.text
    assert AN.parse_threshold("1,250,000") == (1_250_000, None)


def test_threshold_rule_boundaries_bank_and_benchmark_and_excel_criteria():
    from webapp import generator_bridge as GB
    B, TA = GB.B, GB.TA
    for t in (350000, 350001, 150000, 1472500, 10145, 15460):
        for g, want in ((t, False), (t + 1, True), (t + 0.4, False), (t + 0.5, t % 2 == 1), (t + 0.6, True),
                        (t - 0.5, False)):
            assert B.above(g, t) == want, (g, t)
            up, down = TA._ops(t)                     # Excel criteria written to Threshold_Analysis
            excel_above = g > t + 0.5 if up == ">" else g >= t + 0.5
            excel_below = g <= t + 0.5 if down == "<=" else g < t + 0.5
            assert excel_above == want and excel_below == (not want), (g, t)
            assert TA.is_above({"GrossApproval": repr(g)}, t) == want
    assert B.threshold_label(350000) == "350K" and B.threshold_label(1000000) == "1M"
    assert B.threshold_label(337550) == "$337,550"


def test_benchmark_grouping_at_default_equals_validated_cache():
    from webapp import generator_bridge as GB
    cache = GB.GC.CACHE_DIR / "benchmark_20260630.json"
    if not cache.exists():
        pytest.skip("validated benchmark cache absent")
    pop = GB.B.population(GB.periods()["20260630"], progress=lambda *_: None)
    assert GB.B.group(pop, 350000) == json.loads(cache.read_text())["rows"]


SUMS = [k for k, _, _, kind in __import__("webapp.generator_bridge", fromlist=["TA"]).TA.MEASURES if kind == "sum"]


@pytest.mark.parametrize("threshold", [1, 150000, 350000, 350001, 500000, 1000000, 4999999, 100000000])
def test_partition_above_plus_below_equals_total(threshold):
    from webapp import analysis as AN, generator_bridge as GB
    sel = GB.resolve("20260630", "US Metro Bank", "CA")
    p = AN.compute("20260630", sel, threshold)
    for h in ("full", "fy2000"):
        b = p["bank"][h]
        for part in ("vintage", "industry", "subprogram"):
            for ra, rb, rt in zip(b["above"][part], b["below"][part], b["total"][part]):
                for k in SUMS:
                    assert abs(ra[k] + rb[k] - rt[k]) < 1e-6, (h, part, k)
        for k in SUMS:
            assert abs(b["above"]["total"][k] + b["below"]["total"][k] - b["total"]["total"][k]) < 1e-6
    full, fy = p["bank"]["full"]["total"]["total"], p["bank"]["fy2000"]["total"]["total"]
    assert fy["loans"] <= full["loans"] and fy["orig"] <= full["orig"] + 1e-6
    bm = p["benchmark"]
    for k in ("loans", "orig", "active", "active_orig", "chgoff"):
        assert bm["above"]["total"][k] + bm["below"]["total"][k] == bm["total"]["total"][k]
        for va, vb, vt in zip(bm["above"]["vintage"], bm["below"]["vintage"], bm["total"]["vintage"]):
            assert va[k] + vb[k] == vt[k]
    n_above = p["bank"]["full"]["above"]["total"]["loans"]
    if threshold == 100000000:                     # empty group: shown, never divided by zero
        assert n_above == 0 and p["bank"]["full"]["above"]["total"]["cum_loss"] == "n/a"
        assert bm["above"]["total"]["loans"] == 0 and bm["above"]["total"]["cum_loss"] == "n/a"


def test_dashboard_page_labels_and_unavailable_principal():
    r = client.get("/dashboard", params={"period": "20260630", "name": "US Metro Bank", "state": "CA",
                                         "threshold": "500,000"})
    assert r.status_code == 200
    t = r.text
    assert "US Metro Bank" in t and "$500,000" in t and "PRELIMINARY" in t and "Not available" in t
    assert "Current outstanding principal" in t and "not current principal" in t
    low = t.lower()
    for phrase in ("outstanding balance", "current balance of", "outstanding principal balance"):
        assert phrase not in low, phrase
    assert "LIQUID (%) (template formula flagged" in t and "Enhancement beyond FalconBridge" in t
    assert "Executive Portfolio" in t and "% Cum. Defaulted" in t and "Est. # of Loans Outstanding" in t
    ambiguous = client.get("/dashboard", params={"period": "20260630", "name": "Citizens Bank", "state": "MO"},
                           follow_redirects=False)
    assert ambiguous.status_code == 303 and ambiguous.headers["location"].startswith("/confirm")
    bad = client.get("/dashboard", params={"period": "20260630", "name": "US Metro Bank", "state": "CA",
                                           "threshold": "abc"})
    assert "whole-dollar amount" in bad.text


def test_saved_analysis_reopens_identically_and_never_overwrites():
    from webapp import analysis as AN, generator_bridge as GB, saved as SV
    form = {"token": token(), "period": "20260630", "name": "US Metro Bank", "state": "CA", "threshold": "1,000,000",
            "view": "above"}
    r1 = client.post("/analyses", data=form, follow_redirects=False)
    r2 = client.post("/analyses", data=form, follow_redirects=False)
    assert r1.status_code == r2.status_code == 303
    id1, id2 = r1.headers["location"].rsplit("/", 1)[1], r2.headers["location"].rsplit("/", 1)[1]
    assert id1 != id2
    a = SV.load(id1)
    sel = GB.resolve("20260630", "US Metro Bank", "CA")
    assert json.loads(json.dumps(a["payload"], default=str)) == json.loads(json.dumps(AN.compute("20260630", sel, 1000000, provisional=False), default=str))
    assert a["criteria"]["threshold"] == 1000000 and a["view"] == "above" and a["criteria"]["cert"] == "58310"
    page = client.get(f"/analyses/{id1}").text
    assert "Saved analysis" in page and "$1,000,000" in page
    assert {x["id"] for x in SV.listing(settings.LOCAL_USER)} >= {id1, id2}
    assert "US Metro Bank" in client.get("/analyses").text
    assert A.jobs.wait_idle(900)
    job = A.jobs.load(a["job_id"])
    assert job["status"] == "succeeded" and job["result"]["file"].endswith("_GT1000000.xlsx")
    assert client.get("/analyses/" + "0" * 32).status_code == 404
    assert client.post("/analyses", data={**form, "token": "x"}).status_code == 403


# ---------------------------------------------------------------- portfolio age (seasoning) context
CHARACTERIZING = ("outperform", "underperform", "exceptional", "superior", "inferior", "in line", "better than",
                  "worse than", "excellent", "strong", "weak", "poor")


def _age_payload(name, state):
    from webapp import analysis as AN, generator_bridge as GB
    return AN.compute("20260630", GB.resolve("20260630", name, state), 350000)


def _check_shares(p):
    """Band shares are sums of the validated vintage rows: bank orig / bank total (workbook N), SBA vintage orig /
    total of SBA vintage rows (workbook Z)."""
    z = p["seasoning"]
    bank_v, tot = p["bank"]["full"]["total"]["vintage"], p["bank"]["full"]["total"]["total"]["orig"]
    sba_v = p["benchmark"]["total"]["vintage"]
    sba_tot = sum(r["orig"] for r in sba_v)
    for b in z["bands"]:
        assert abs(b["bank_share"] - sum(r["orig"] for r in bank_v if b["from"] <= r["year"] <= b["to"]) / tot) < 1e-12
        assert abs(b["sba_share"] - sum(r["orig"] for r in sba_v if b["from"] <= r["year"] <= b["to"]) / sba_tot) < 1e-12
    assert abs(sum(b["bank_share"] for b in z["bands"]) + z["bank_pre_benchmark_share"] - 1) < 1e-9
    assert abs(sum(b["sba_share"] for b in z["bands"]) - 1) < 1e-9


def _texts(p):
    return [l["text"] for g in p["insights"]["groups"].values() for l in g["lines"]]


def test_seasoning_young_portfolio_us_metro():
    p = _age_payload("US Metro Bank", "CA")
    _check_shares(p)
    z = p["seasoning"]
    recent, early = z["bands"][-1], z["bands"][0]
    assert (z["recent_from"], z["recent_to"]) == (2022, 2026)
    assert recent["bank_share"] > recent["sba_share"] and early["bank_share"] < early["sba_share"]
    assert abs(recent["bank_share"] - 0.5440) < 5e-5 and abs(recent["sba_share"] - 0.2663) < 5e-5
    # FalconBridge's benchmark is preserved: the headline rates are the validated PerformanceSummary values
    assert abs(p["benchmark"]["total"]["total"]["cum_def"] - 0.06594452129141991) < 1e-15   # F-006 (independent)
    assert abs(p["bank"]["full"]["total"]["total"]["cum_def"] - 0.016022053381372893) < 1e-15
    lines = {l["label"]: l["text"] for l in p["insights"]["groups"]["total"]["lines"]}
    assert ("54.40% of the bank's original gross amount was disbursed in 2022-2026 (2026 through June 30), against "
            "26.63%") in lines["Portfolio age"]
    assert "not adjusted for differences in portfolio age" in lines["Versus SBA benchmark"]
    assert "(difference -4.99 percentage points)" in lines["Versus SBA benchmark"]
    assert "largest five industries 68.40%" in lines["Industry exposure"]
    assert not any(w in t.lower() for t in _texts(p) for w in CHARACTERIZING)
    assert [v["year"] for v in z["vintages"]] == [r["year"] for r in p["bank"]["full"]["total"]["vintage"]
                                                  if r["loans"] and r["year"] >= 1999]
    assert next(v for v in z["vintages"] if v["year"] == 2006)["small_sample"]          # 2 loans


def test_seasoning_older_portfolio_genesis():
    p = _age_payload("Genesis Bank", "CA")
    _check_shares(p)
    z = p["seasoning"]
    recent, early = z["bands"][-1], z["bands"][0]
    assert recent["bank_share"] == 0 and recent["bank_loans"] == 0
    assert early["bank_share"] > early["sba_share"]
    lines = {l["label"]: l["text"] for l in p["insights"]["groups"]["total"]["lines"]}
    assert "0.00% of the bank's original gross amount was disbursed in 2022-2026 (2026 through June 30)" in lines["Portfolio age"]
    assert "57.45% of the bank's and 21.31% of the benchmark's in 2008 or earlier" in lines["Portfolio age"]
    assert "(difference +16.78 percentage points)" in lines["Versus SBA benchmark"]
    assert not any(w in t.lower() for t in _texts(p) for w in CHARACTERIZING)


def test_seasoning_limited_data_bank():
    p = _age_payload("National City Bank of the Midwest", "MI")
    z = p["seasoning"]
    assert z["vintages"] == [] and z["bank_pre_benchmark_loans"] == 1 and z["bank_pre_benchmark_share"] == 1
    lines = {l["label"]: l["text"] for l in p["insights"]["groups"]["total"]["lines"]}
    assert "no portfolio-age comparison is possible" in lines["Portfolio age"]
    assert lines["SBA benchmark"].startswith("Not comparable")
    assert "Versus SBA benchmark" not in lines and "Data limitation" in lines
    assert not any(w in t.lower() for t in _texts(p) for w in CHARACTERIZING)


def test_executive_page_shows_vintage_context_without_reinterpreting_benchmark():
    t = client.get("/dashboard", params={"period": "20260630", "name": "US Metro Bank", "state": "CA"}).text
    assert "Is the overall comparison like-for-like?" in t and "no adjustment is made to the benchmark" in t
    assert "FalconBridge's benchmark figures above are unchanged" in t
    assert "is not used without FalconBridge's approval" in t
    assert '"in line"' not in t and "in line with" not in t.replace("in line with, exceptional", "")



# ---------------------------------------------------------------- first-release disclosures
def test_source_note_disclosure_facts():
    """Every fact in each protected source note (protected_config/source_notes.json, not in Git) is re-verified: the
    public classification of the loans, the dashboard's benchmark count, and - when FalconBridge's workbook is present
    locally - FalconBridge's classification and row-6 benchmark values. The notes hold no figures in code."""
    from webapp import analysis as AN, generator_bridge as GB, source_notes as SN
    if not SN.PATH.exists():
        pytest.skip("protected source-notes file absent (kept outside Git)")
    assert SN.notes(), "protected source-notes file is empty"
    for (period, cert), note in SN.notes().items():
        ext = _ = None                     # release the previous lender's records first (one lender at a time, §9.11.2)
        entry = GB.directory(period)
        name, state = next(k for k, v in entry.items() if cert in v["certs"] and v["eligible"])
        sel = GB.resolve(period, name, state, cert)
        p = AN.compute(period, sel, 350000)
        ext, _ = AN.bank_data(period, sel)
        public = {r["BorrName"].strip(): [r["NaicsCode"].strip(), r["NaicsDescription"]] for r in ext["rows"]}
        for x in note["loans"]:
            assert public[x["borrower"]] == list(x["public"]), x["borrower"]
        bm = p["benchmark"]["total"]["total"]
        assert bm["loans"] == note["public_benchmark_loans"]
        [n] = p["source_notes"]
        assert f"{bm['loans']:,} SBA loans" in n["short"] and f"{note['falconbridge_benchmark_loans']:,}" in n["short"]
        assert all(f"{x['borrower']} - FalconBridge {x['falconbridge'][0]}" in n["detail"] for x in note["loans"])
        ref = ROOT / "reference" / "SBA_Historical Performance_FinWise Bank_2026Q2.xlsx"
        if ref.exists() and "FinWise" in name:
            from openpyxl import load_workbook
            wb = load_workbook(ref, data_only=True, read_only=True)
            ps = wb["PerformanceSummary"]
            assert ps["X6"].value == note["falconbridge_benchmark_loans"]
            assert abs(ps["AE6"].value - note["falconbridge_benchmark_cum_def"]) < 1e-15
            rows = wb["FOIA"].iter_rows(values_only=True)
            h = next(rows)
            ix = {k: h.index(k) for k in ("BorrName", "NaicsCode", "NaicsDescription", "BankName")}
            fb = {str(r[ix["BorrName"]]).strip(): [str(r[ix["NaicsCode"]]), r[ix["NaicsDescription"]]] for r in rows
                  if r[ix["BankName"]] == name}
            for x in note["loans"]:
                assert fb[x["borrower"]] == list(x["falconbridge"]), x["borrower"]
        t = client.get("/dashboard", params={"period": period, "name": name, "state": state, "cert": cert}).text
        assert 'id="src-note"' in t and n["title"] in t
    us = AN.compute("20260630", GB.resolve("20260630", "US Metro Bank", "CA"), 350000)
    assert us["source_notes"] == []                                 # shown only where it applies


def test_partial_reporting_year_is_labelled():
    from datetime import date
    from webapp import analysis as AN, generator_bridge as GB
    assert AN.partial_year(date(2026, 12, 31)) is None
    py = AN.partial_year(date(2026, 6, 30))
    assert py["label"] == "2026*" and py["note"] == "* 2026 is a partial year: loans first disbursed through June 30, 2026."
    p = AN.compute("20260630", GB.resolve("20260630", "US Metro Bank", "CA"), 350000)
    assert p["partial_year"] == py
    assert p["seasoning"]["bands"][-1]["label"] == "Disbursed 2022-2026*"
    assert any("partial vintage (marked *)" in r for r in p["insights"]["rules"])
    t = client.get("/dashboard", params={"period": "20260630", "name": "US Metro Bank", "state": "CA"}).text
    for hook in ("labels = labels.map(yl);", "yl(v.year)", "yl(r.year)", "pyNote()"):
        assert hook in t, hook


def test_age_caveat_on_tiles_and_comparison_tables():
    t = client.get("/dashboard", params={"period": "20260630", "name": "US Metro Bank", "state": "CA"}).text
    assert 'id="tiles-caveat"' in t and "Not age-adjusted:" in t
    assert t.count("ageCaveat()") >= 6          # tiles, Portfolio Analysis industries, benchmark groups and industries
    assert "Industry rates mix vintages in the same way." in t


# ---------------------------------------------------------------- generation isolation
def test_generation_runs_in_a_separate_process_and_is_stopped_on_timeout(monkeypatch):
    """The job runner starts webapp.worker as its own process; a job exceeding the time limit is stopped, fails with
    an explicit message and leaves no workbook behind. The web process keeps serving meanwhile."""
    import os as _os
    from webapp import jobs as J
    seen = {}
    real_popen = A.subprocess.Popen

    def spy(cmd, **kw):
        seen["cmd"] = cmd
        return real_popen(cmd, **kw)
    monkeypatch.setattr(A.subprocess, "Popen", spy)
    monkeypatch.setattr(settings, "JOB_TIMEOUT", 3)
    job = A.jobs.submit(settings.LOCAL_USER, {"period": "20260630", "bank_name": "US Metro Bank", "bank_state": "CA",
                                              "cert": None, "location_ids": None, "threshold": 777000})
    assert client.get("/healthz").status_code == 200          # web process responsive while the job runs
    assert A.jobs.wait_idle(120)
    j = A.jobs.load(job["id"])
    assert seen["cmd"][1:3] == ["-m", "webapp.worker"]
    assert j["status"] == "failed" and "exceeded the 3-second time limit" in j["error"]
    assert not list((settings.JOBS_DIR / job["id"]).glob("*.xlsx"))
    assert client.get(f"/jobs/{job['id']}/download").status_code == 409


def test_worker_reports_generator_refusal():
    """A refusal by the generator (here an ambiguous lender) is reported by the worker process, not swallowed."""
    job = A.jobs.submit(settings.LOCAL_USER, {"period": "20260630", "bank_name": "Citizens Bank", "bank_state": "MO",
                                              "cert": None, "location_ids": None, "threshold": 350000})
    assert A.jobs.wait_idle(300)
    j = A.jobs.load(job["id"])
    assert j["status"] == "failed" and "14488" in j["error"] and "22601" in j["error"]


# ---------------------------------------------------------------- preview access restriction
def _basic(user, pw):
    import base64
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


def test_preview_gate_protects_every_route(monkeypatch):
    """FBX_AUTH_MODE=preview: every registered route (pages, APIs, saved analyses, generation, downloads, static
    files) refuses requests without valid credentials; only /healthz answers. Correct credentials work."""
    import secrets as _s
    from webapp import preview_auth as PA
    pw = _s.token_urlsafe(18)
    monkeypatch.setattr(settings, "AUTH_MODE", "preview")
    monkeypatch.setattr(A, "PREVIEW_USERS", {"fbreview": PA.hash_password(pw, _s.token_bytes(16))})
    PA._failures.clear(); PA._verified.clear()
    jid = "0" * 32
    paths = []
    for r in A.app.routes:
        path = getattr(r, "path", "")
        path = path.replace("{job_id}", jid).replace("{analysis_id}", jid)
        for m in sorted(getattr(r, "methods", None) or {"GET"}):
            paths.append((m, path if path != "/static" else "/static/style.css"))
    assert len(paths) >= 14
    for i, (m, path) in enumerate(paths):
        for k, headers in enumerate(({}, _basic("fbreview", "wrong-password"), _basic("someone", pw))):
            r = client.request(m, path, headers={**headers, "X-Forwarded-For": f"203.0.{i}.{k}"})
            if path == "/healthz":
                assert r.status_code == 200 and r.json() == {"status": "ok"}
            else:
                assert r.status_code == 401, (m, path, headers.keys(), r.status_code)
                assert "FalconBridge" in r.headers["www-authenticate"] and "US Metro" not in r.text
    PA._failures.clear()
    ok = _basic("fbreview", pw)
    for path in ("/", "/api/banks?period=20260630&state=CA", "/static/style.css", "/jobs", "/analyses",
                 "/dashboard?period=20260630&name=US+Metro+Bank&state=CA"):
        r = client.get(path, headers=ok)
        assert r.status_code == 200, path
        assert r.headers["strict-transport-security"] and r.headers["x-frame-options"] == "DENY"
    assert client.get("/dashboard?period=20260630&name=US+Metro+Bank&state=CA", headers=ok).headers["cache-control"] == "no-store"
    for _ in range(PA.MAX_FAILURES):
        client.get("/", headers={**_basic("fbreview", "x"), "X-Forwarded-For": "198.51.100.9"})
    assert client.get("/", headers={**ok, "X-Forwarded-For": "198.51.100.9"}).status_code == 429   # locked out
    assert client.get("/", headers={**ok, "X-Forwarded-For": "198.51.100.10"}).status_code == 200


def test_public_mode_has_no_sign_in_but_keeps_security_headers(monkeypatch):
    """FBX_AUTH_MODE=public (approved 2026-11-11 for the client demonstration): no credentials needed; every visitor
    is settings.PUBLIC_USER; security headers and the host check still apply."""
    monkeypatch.setattr(settings, "AUTH_MODE", "public")
    r = client.get("/")
    assert r.status_code == 200 and "WWW-Authenticate" not in r.headers
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Cache-Control"] == "no-store"
    assert client.get("/analyses").status_code == 200
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400


def _saved_for(owner):
    """A real Saved Analysis (US Metro, 20260630, $350,000) owned by `owner`, for page-wording tests."""
    from webapp import analysis as AN, generator_bridge as GB, saved as SV
    sel = GB.resolve("20260630", "US Metro Bank", "CA")
    return SV.save(owner, AN.compute("20260630", sel, 350000, provisional=False), "0" * 32, "both")["id"]


@pytest.mark.parametrize("mode", ["local", "preview", "public"])
def test_environment_wording_header_footer_and_generation_info(monkeypatch, mode):
    """Hosted modes never claim local processing; local mode keeps its wording. Display text only."""
    monkeypatch.setattr(settings, "AUTH_MODE", mode)
    env = settings.environment()
    hosted = mode != "local"
    assert env["hosted"] is hosted
    assert env["tag"] == ("Hosted preview" if hosted else "Local")
    assert env["generation"] == ("web application (hosted)" if hosted else "web application (local)")
    assert ("this computer" in env["processing"]) is not hosted
    if mode == "preview":
        return                                        # page rendering under preview is covered by the gate tests
    r = client.get("/", params={"period": "20260630"})
    assert f'<span class="tag">{env["tag"]}</span>' in r.text
    assert ("Local" in r.text.split('class="tag">')[1][:20]) is not hosted
    aid = _saved_for(settings.PUBLIC_USER if hosted else settings.LOCAL_USER)
    ex = client.get(f"/analyses/{aid}/executive").text
    import html as _html
    footer = _html.unescape(ex.split('<footer class="ib-foot">')[1].split("</footer>")[0])
    assert footer.startswith(env["footer"]) and env["processing"] in footer
    assert ("processed on this computer only" in ex) is not hosted
    assert "browser prototype" not in ex
    if hosted:
        assert "Local demonstration" not in ex


def test_not_evidenced_validation_wording_is_accurate():
    """The 'no validation record' text no longer calls the clean-room producer 'planned', and never claims a record
    is attached; it appears only when no validation record applies."""
    from webapp import presentation as PR
    text = dict(PR.NOT_EVIDENCED)["Independent validation record for this analysis"]
    assert "planned" not in text and "None attached to this Saved Analysis" in text
    assert "not independently re-verified" in text and "none has been attached to this one" in text
    assert PR._not_evidenced({"validations_applied": []}) == PR.NOT_EVIDENCED
    with_record = PR._not_evidenced({"validations_applied": ["VR-x"]})
    assert not any(x[0] == "Independent validation record for this analysis" for x in with_record)


def test_claims_page_wording_has_no_local_claim():
    aid = _saved_for(settings.LOCAL_USER)
    t = client.get(f"/analyses/{aid}/claims").text
    assert "deterministic and local" not in t and "runs inside this application (no external AI service)" in t


def test_server_refuses_public_start_without_preview_credentials():
    import subprocess as sp
    import sys as _sys
    base = {**os.environ, "FBX_HOST": "0.0.0.0", "FBX_PORT": "8199", "FBX_APP_DATA": settings.APP_DATA_DIR.as_posix()}
    for env, msg in (({"FBX_AUTH_MODE": "local"}, "local mode has no sign-in"),
                     ({"FBX_AUTH_MODE": "preview", "FBX_PREVIEW_USERS": ""}, "preview mode needs FBX_PREVIEW_USERS"),
                     ({"FBX_AUTH_MODE": "open"}, "unknown FBX_AUTH_MODE")):
        r = sp.run([_sys.executable, "-m", "webapp"], cwd=ROOT, env={**base, **env}, capture_output=True, text=True,
                   timeout=60)
        assert r.returncode != 0 and msg in (r.stderr + r.stdout), (env, r.stderr[-300:])


# ---------------------------------------------------------------- static pool (ChargeOffsByVintage)
FB_US_METRO = ROOT / "reference" / "benchmark" / "SBA_Historical Performance_US Metro Bank_2026Q2.xlsx"


def _sp(name, state):
    return _age_payload(name, state)


@pytest.mark.skipif(not FB_US_METRO.exists(), reason="FalconBridge's US Metro workbook absent")
def test_static_pool_equals_falconbridge_excel_values_us_metro():
    """Every displayed ChargeOffsByVintage figure equals the value desktop Excel saved in FalconBridge's own workbook."""
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter as L
    ws = load_workbook(FB_US_METRO, data_only=True, read_only=True)["ChargeOffsByVintage"]
    cell = {(r, c): v for r, row in enumerate(ws.iter_rows(max_row=84, max_col=79, values_only=True), 1)
            for c, v in enumerate(row, 1)}
    sp = _sp("US Metro Bank", "CA")["static_pool"]
    close = lambda a, b: (a is None and b in (None, "")) or (b is not None and abs(a - b) <= 1e-9 * max(1, abs(b)))
    shown, n = {v["year"] for v in sp["vintages"]}, 0
    for i, y in enumerate(sp["years"]):
        if y not in shown:
            assert not cell[(6 + i, 5)] and cell[(6 + i, 6)] == "na"          # no loans: omitted, never shown as 0%
    for v in sp["vintages"]:
        r, r2 = 6 + v["year"] - 1991, 49 + v["year"] - 1991
        pairs = [((r, 5), v["orig_mm"]), ((r, 6), v["pif_cum"]), ((r2, 6), v["co_cum"])]
        if cell[(r2, 1)] is not None:                                          # A83 has no formula in the template
            pairs.append(((r2, 1), v["co_total_mm"]))
        for j in range(36):
            pairs += [((r, 7 + j), v["pif_mm"][j]), ((r2, 7 + j), v["co_mm"][j]),
                      ((r, 44 + j), v["pif_pct"][j]), ((r2, 44 + j), v["co_pct"][j])]
        for (rr, cc), got in pairs:
            n += 1
            assert close(got, cell[(rr, cc)]), (f"{L(cc)}{rr}", got, cell[(rr, cc)])
    assert n > 3000 and len(shown) == 21


@pytest.mark.parametrize("name,state", [("US Metro Bank", "CA"), ("FinWise Bank", "UT"), ("Shoreham Bank", "RI")])
def test_static_pool_curves_reconcile_and_stop_at_last_observation(name, state):
    p = _sp(name, state)
    sp = p["static_pool"]
    last = sp["last_observed_year"]
    assert last == 2026 and sp["excluded_loans"] == 0
    vint = {r["year"]: r for r in p["bank"]["full"]["total"]["vintage"]}
    for v in sp["vintages"]:
        assert v["orig_mm"] > 0
        assert len(v["curve_pif"]) == len(v["curve_co"]) == last - v["year"] + 1     # nothing after the as-of year
        assert abs(v["curve_pif"][-1] - v["pif_cum"]) < 1e-12 and abs(v["curve_co"][-1] - v["co_cum"]) < 1e-12
        assert all(b >= a - 1e-15 for a, b in zip(v["curve_pif"], v["curve_pif"][1:]))
        assert all(x is None for y, x in zip(sp["years"], v["co_pct"]) if y < v["year"])
        # the same totals as the validated PerformanceSummary vintage rows (date- and status-based agree here)
        w = vint[v["year"]]
        assert abs(v["orig_mm"] * 1e6 - w["orig"]) < 0.01 and v["loans"] == w["loans"]
        assert abs(v["co_cum"] - w["cum_loss"]) < 1e-12 and abs(v["pif_cum"] - w["pif_pct"]) < 1e-12
    # the charted-by-default vintages went with the Static Pool charts (16 December 2026)
    assert "default_vintages" not in sp and "band_labels" not in sp


def test_static_pool_does_not_extend_past_the_as_of_year():
    from datetime import date
    from webapp import static_pool as SP
    row = lambda fd, pif="", co="", amt="0": {"FirstDisbursementDate": fd, "PaidInFullDate": pif, "ChargeOffDate": co,
                                              "GrossApproval": "1000000", "GrossChargeOffAmount": amt,
                                              "NaicsDescription": "X"}
    rows = [row("2020-03-01", pif="2022-05-01"), row("2020-04-01", co="2023-01-01", amt="400000"), row("2024-01-01"),
            row("2021-01-01", pif="2021-06-01"), row("2020-01-01")]
    sp = SP.compute(rows + [dict(row("2020-01-01"), NaicsDescription="Other")], ["X"], date(2024, 6, 30), {})
    v = {x["year"]: x for x in sp["vintages"]}
    assert sorted(v) == [2020, 2021, 2024] and sp["excluded_loans"] == 1 and sp["last_observed_year"] == 2024
    assert v[2020]["orig_mm"] == 3 and v[2020]["curve_pif"] == [0, 0, 1 / 3, 1 / 3, 1 / 3]
    assert v[2020]["curve_co"] == [0, 0, 0, 0.4 / 3, 0.4 / 3] and v[2024]["curve_pif"] == [0]
    assert v[2021]["curve_pif"] == [1, 1, 1, 1]


def test_static_pool_page_keeps_existing_sub_tabs_and_labels():
    t = client.get("/dashboard", params={"period": "20260630", "name": "US Metro Bank", "state": "CA",
                                         "tab": "analysis"}).text
    for s in ("vintages", "industries", "subprograms", "staticpool"):
        assert f'data-sub="{s}"' in t and f'id="sub-{s}"' in t
    # Static Pool simplification (client request 16 December 2026): only the Workbook tables and their caveats remain
    for label in ("Prepayment: paid in full by vintage and paid-in-full year", "Loss: gross charge-offs by vintage and charge-off year",
                  "A loss measure, not a default rate", "not current balances or outstanding principal",
                  "Years not yet observed are blank, not zero", "Workbook tables (calendar years)", 'id="sp-caveats"',
                  "no SBA static pool", "were not stored with this saved analysis", 'id="sp-unit"'):
        assert label in t, label
    for gone in ("Static pool: timing of prepayments and losses by vintage", 'id="sp-chips"', 'id="c-sp-pif"', 'id="c-sp-co"',
                 "Default selection", 'id="la-card"', 'id="cpr-card"', "Cumulative by loan age (all vintages pooled)",
                 "Implied CPR by loan age"):
        assert gone not in t, gone
    sub = t[t.index('id="sub-staticpool"'):t.index('id="tab-benchmark"')]
    assert sub.index('id="sp-limit"') < sub.index('id="sp-tables"') and sub.count('class="card"') == 1
    assert '"static_pool"' in t


def test_release_has_no_paid_in_full_dates_before_the_static_pool_cutoff():
    """The static pool's paid-in-full dating caveat (webapp.static_pool.PIF_DATES_FROM) matches the release."""
    import csv
    from webapp import static_pool as SP
    csv.field_size_limit(10 ** 9)
    years = {}
    for f in sorted(RELEASE.glob("*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                d = r["PaidInFullDate"].strip()
                if d:
                    y = int(d[:4]) if "-" in d else int(d.split("/")[-1])
                    years[y] = years.get(y, 0) + 1
    assert min(years) == SP.PIF_DATES_FROM
    assert years[SP.PIF_DATES_FROM] > 5 * years[SP.PIF_DATES_FROM + 1]
    t = client.get("/dashboard", params={"period": "20260630", "name": "Shoreham Bank", "state": "RI"}).text
    assert "the SBA FOIA data have no paid-in-full date before" in t and '"pif_dates_from": 2005' in t
    # the caveat now sits under the Workbook tables (Static Pool simplification, 16 December 2026; no curves)
    assert "payoffs before ${SP.pif_dates_from} occurred is not reliable. Charge-off dates are not affected." in t and "not reliable</span>" in t
    assert '"total_formula_missing": {"2025": "A83"}' in t and "has no formula in FalconBridge's original workbook" in t


def test_equivalence_check_detects_unauthorised_changes_in_permitted_areas():
    """Negative test of f3_violations: the exact documented F3 change passes; any other change - including one inside
    the permitted rows 3-5 and columns H-J - is detected."""
    from openpyxl import load_workbook
    validated = load_workbook(VALIDATED / "FinWise_Bank_UT_20260630.xlsx")["Validation"]
    gen_wb = load_workbook(VALIDATED / "FinWise_Bank_UT_20260630.xlsx")
    gen = gen_wb["Validation"]
    for ref, v in f3_expected_cells(gen.max_row).items():
        gen[ref] = v
    assert f3_violations(gen, validated) == []                       # exactly the documented differences
    last = gen.max_row
    tamper = [("I10", '="PASS"'),                                     # permitted column, unauthorised formula
              ("J10", ""),                                            # permitted column, reason removed
              ("F3", '=COUNTIF(I:I,"FAIL")'),                      # permitted summary row, old FAIL rule
              ("H3", "=0"),                                           # error count suppressed
              ("B10", "tampered label"),                              # outside the permitted area
              (f"G{last}", 0)]                                        # a live workbook value
    for ref, v in tamper:
        before = gen[ref].value
        gen[ref] = v
        found = f3_violations(gen, validated)
        assert [x for x in found if x[0] == ref], (ref, found[:3])
        gen[ref] = before
    assert f3_violations(gen, validated) == []
