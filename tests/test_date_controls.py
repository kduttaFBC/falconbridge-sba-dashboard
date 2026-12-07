"""Step 3 controls: F1 loan-age status, F2 valid-age average, F4 Date exceptions, F5 reconciliation, versions."""
import csv
import os
import tempfile
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FBX_APP_DATA", tempfile.mkdtemp(prefix="fbx_dc_test_"))
from webapp import generator_bridge as GB          # noqa: E402

TA, C = GB.TA, GB.GC
import date_controls as DC                          # noqa: E402  (generator module, on sys.path via generator_bridge)
import validation as V                              # noqa: E402

AS_OF = date(2026, 9, 30)
SM = {"EXEMPT": "EXEMPT", "CHGOFF": "CHGOFF", "P I F": "P I F", "COMMIT": "COMMIT"}


def loan(**kw):
    r = {"LoanStatus": "EXEMPT", "ApprovalDate": "2020-01-10", "FirstDisbursementDate": "2020-02-01",
         "ChargeOffDate": "", "PaidInFullDate": "", "GrossApproval": "100000", "SBAGuaranteedApproval": "75000",
         "GrossChargeOffAmount": "0", "ApprovalFiscalYear": "2020", "NaicsDescription": "X", "Subprogram": "Guaranty"}
    r.update(kw)
    return r


# ------------------------------------------------------------------ F1
@pytest.mark.parametrize("fd,status,months", [
    ("2026-09-30", "valid", 0),                     # disbursed on the reporting date: valid zero-month age
    ("2026-09-15", "valid", 0),                     # within the last month: valid 0, not missing
    ("2026-08-31", "valid", 0),                     # DATEDIF complete months: 30 Sep < 31st day -> 0
    ("2026-08-30", "valid", 1),
    ("2026-10-01", "after reporting date", None),
    ("2028-06-18", "after reporting date", None),
    ("", "missing date", None),
    ("not a date", "invalid date", None),
    ("2026-13-45", "invalid date", None),
])
def test_age_status(fd, status, months):
    assert V.age_status(loan(FirstDisbursementDate=fd), AS_OF) == (status, months)


# ------------------------------------------------------------------ F2
def test_average_age_uses_valid_ages_only_and_counts_exclusions():
    rows = [loan(FirstDisbursementDate="2026-09-30"), loan(FirstDisbursementDate="2025-09-30"),
            loan(FirstDisbursementDate="2026-10-01"), loan(FirstDisbursementDate="")]
    m = TA.measures(rows, SM, AS_OF)
    assert (m["active"], m["age_loans"], m["age_excluded"]) == (4, 2, 2)
    assert m["age"] == 6.0                              # (0 + 12) / 2 valid ages; the zero-month age counts


def test_average_age_is_na_when_no_valid_age():
    m = TA.measures([loan(FirstDisbursementDate="2026-10-01")], SM, AS_OF)
    assert m["age"] == "n/a" and m["age_loans"] == 0 and m["age_excluded"] == 1
    assert TA.measures([loan(LoanStatus="P I F", PaidInFullDate="2021-01-01")], SM, AS_OF)["age"] == "n/a"


def test_f1_helper_and_f2_formulas_are_exact():
    assert DC.patch_age_helper('=IF(AX2="EXEMPT",DATEDIF(S2,$AW$2,"m"),"")') == \
        '=IF(AX2="EXEMPT",IF(ISNUMBER(S2),IF(S2<=$AW$2,DATEDIF(S2,$AW$2,"m"),""),""),"")'
    with pytest.raises(DC.DateControlError):
        DC.patch_age_helper('=IF(AX2="EXEMPT",DATEDIF(S2,$AW$3,"m"),"")')      # changed template -> stop
    assert DC.f2_age('=IF(L7=0,0,SUMIFS(FOIA!$AT:$AT,FOIA!$U:$U,$A7,FOIA!$AX:$AX,"EXEMPT")/L7)') == (
        '=IF(COUNTIFS(FOIA!$AT:$AT,">=0",FOIA!$U:$U,$A7,FOIA!$AX:$AX,"EXEMPT")=0,"n/a",'
        'SUMIFS(FOIA!$AT:$AT,FOIA!$U:$U,$A7,FOIA!$AX:$AX,"EXEMPT")/COUNTIFS(FOIA!$AT:$AT,">=0",'
        'FOIA!$U:$U,$A7,FOIA!$AX:$AX,"EXEMPT"))')
    assert DC.f2_age("=Q$6") is None


# ------------------------------------------------------------------ F4 formula rules (literal expectations)
def test_f4_criteria_and_exception_formulas_are_exact():
    v = '=SUMIFS(FOIA!$O:$O,FOIA!$AO:$AO,$B21,FOIA!$AX:$AX,"<>"&"COMMIT")'
    assert DC.add_criteria(v) == ('=SUMIFS(FOIA!$O:$O,FOIA!$AO:$AO,$B21,FOIA!$AX:$AX,"<>"&"COMMIT",'
                                  'FOIA!$S:$S,"<="&FOIA!$AW$2)', 1)
    assert DC.exception_variant(v, DC.VINTAGE) == '=SUMIFS(FOIA!$O:$O,FOIA!$S:$S,">"&FOIA!$AW$2,FOIA!$AX:$AX,"<>"&"COMMIT")'
    e = '=IF($AN4="No",0,COUNTIFS(FOIA!$AQ:$AQ,IG$3,FOIA!$Z:$Z,$DQ4))'
    assert DC.add_criteria(e)[0] == ('=IF($AN4="No",0,COUNTIFS(FOIA!$AQ:$AQ,IG$3,FOIA!$Z:$Z,$DQ4,FOIA!$S:$S,'
                                     '"<="&FOIA!$AW$2,FOIA!$AK:$AK,"<="&FOIA!$AW$2))')
    assert DC.exception_column(e, DC.CO_YEAR) == (
        '=IF($AN4="No",0,(COUNTIFS(FOIA!$Z:$Z,$DQ4,FOIA!$AK:$AK,">"&FOIA!$AW$2)+COUNTIFS(FOIA!$Z:$Z,$DQ4,'
        'FOIA!$AK:$AK,"<="&FOIA!$AW$2,FOIA!$S:$S,">"&FOIA!$AW$2)))')
    assert DC.sumif_to_sumifs("=SUMIF(FOIA!$AO:$AO,A4,FOIA!$O:$O)") == "=SUMIFS(FOIA!$O:$O,FOIA!$AO:$AO,A4)"
    assert DC.add_criteria('=COUNTIFS(FOIA!$AS:$AS,$K$2,FOIA!$AX:$AX,"CHGOFF")')[1] == 0     # no year key: unchanged
    with pytest.raises(DC.DateControlError):
        DC.add_criteria("=COUNTIF(FOIA!$AO:$AO,2020)")          # cannot take more criteria -> stop, never approximate


def test_f4_vintage_and_event_placement():
    assert TA.vintage_of(loan(FirstDisbursementDate="2026-09-30"), AS_OF) == 2026
    assert TA.vintage_of(loan(FirstDisbursementDate="2026-10-01"), AS_OF) == TA.DX
    r = loan(LoanStatus="CHGOFF", ChargeOffDate="2026-10-22")
    assert TA.event_year(r, "ChargeOffDate", AS_OF) == TA.DX
    assert TA.event_year(loan(LoanStatus="P I F", PaidInFullDate="2005-11-30", FirstDisbursementDate="2028-06-18"),
                         "PaidInFullDate", AS_OF) == TA.DX                    # Bank of Hope: disbursed after
    assert TA.event_year(loan(), "ChargeOffDate", AS_OF) is None


def test_f4_and_f5_reconcile_in_threshold_compute():
    rows = [loan(), loan(FirstDisbursementDate="2026-10-01", GrossApproval="250000"),
            loan(LoanStatus="CHGOFF", ChargeOffDate="2026-10-22", GrossChargeOffAmount="5000"),
            loan(LoanStatus="P I F", PaidInFullDate="2005-11-30", FirstDisbursementDate="2028-06-18")]
    res = TA.compute(rows, SM, AS_OF, 350000, list(range(2019, 2027)), ["X"], ["Guaranty"])
    b = res["blocks"][("full", "total")]
    vint = [b[("v", y)] for y in range(2019, 2027)] + [b[("v", TA.DX)]]
    for k in ("loans", "orig", "active", "chgoff", "chgoff_amt", "pif_orig"):
        assert sum(m[k] for m in vint) == b[("total", "TOTAL")][k], k          # F5: years + exceptions = total
    assert b[("v", TA.DX)]["loans"] == 2 and b[("total", "TOTAL")]["loans"] == 4   # retained in the population
    co = res["chgoff_by_year"]["total"]
    assert co["date_exceptions"] == [1, 5000.0] and not any(v[0] for v in co["years"].values())


# ------------------------------------------------------------------ generation: Date exceptions and future years
FIELDS = None


def _release(tmp, as_of, rows):
    global FIELDS
    if FIELDS is None:
        src = sorted((ROOT / "source_data" / "20260930").glob("FOIA*7a*.csv"))[0]
        with open(src, encoding="utf-8", newline="") as f:
            FIELDS = next(csv.reader(f))
    folder = Path(tmp) / as_of.strftime("%Y%m%d")
    folder.mkdir(parents=True)
    with open(folder / "FOIA_7a_TEST_Corrected.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for r in rows:
            base = {k: "" for k in FIELDS}
            base.update({"AsOfDate": as_of.isoformat(), "Program": "7A", "BorrName": "B", "LocationID": "1",
                         "BankName": "Test Bank", "BankFDICNumber": "99999", "BankState": "CA", "BankCity": "X",
                         "BankStreet": "1 St", "NaicsCode": "722511", "NaicsDescription": "Full-Service Restaurants",
                         "ProcessingMethod": "7a General", "Subprogram": "Guaranty", "TermInMonths": "120",
                         "GrossChargeOffAmount": "0"})
            base.update(r)
            w.writerow(base)
    return folder


def _row(fd, **kw):
    d = {"ApprovalDate": "2020-01-10", "ApprovalFiscalYear": "2020", "FirstDisbursementDate": fd,
         "LoanStatus": "EXEMPT", "GrossApproval": "200000", "SBAGuaranteedApproval": "150000"}
    d.update(kw)
    return d


HAVE = (ROOT / "source_data" / "20260930").exists() and C.TEMPLATE_PATH.exists()


@pytest.mark.skipif(not HAVE, reason="release folder or template absent")
def test_generation_places_date_exceptions_and_does_not_refuse(tmp_path):
    import generate_bank_workbook as G
    from openpyxl import load_workbook
    rows = [_row("2020-02-01"), _row("2026-09-30"), _row("2026-10-01"), _row("2028-06-18", LoanStatus="P I F",
                                                                             PaidInFullDate="2005-11-30"),
            _row("2021-03-01", LoanStatus="CHGOFF", ChargeOffDate="2026-10-22", GrossChargeOffAmount="5000")]
    folder = _release(tmp_path, AS_OF, rows)
    d, _ = GB.S.lender_directory(folder, progress=lambda *_: None)
    sel = GB.S.resolve_lender(d, bank_name="Test Bank", bank_state="CA")
    out, info = G.generate(sel, folder, AS_OF, output_dir=tmp_path / "out", log=lambda *_: None, inputs="test")
    wb = load_workbook(out)
    ps = wb["PerformanceSummary"]
    labels = {ps.cell(r, 1).value: r for r in range(20, 80)}
    dx, first = labels[DC.LABEL], labels[1991]                                 # year cells after 1991 are =A<r-1>+1
    assert dx == first + (2026 - 1991) + 1                                     # right after the reporting year 2026
    assert DC.AFTER in ps[f"K{dx}"].value and ps[f"A{dx - 1}"].value == f"=A{dx - 2}+1"   # no 2027 / 2028 row
    assert ps["Q6"].value.startswith('=IF(COUNTIFS(FOIA!$AT:$AT,">=0"')
    gi = {r[0]: r[1] for r in wb["Generation_Info"].iter_rows(min_row=3, max_col=2, values_only=True) if r[0]}
    for k in ("Financial methodology", "Validation methodology", "Workbook layout", "Data quality classification"):
        assert gi[k]
    assert gi["Generator version"].startswith("stage1-1.8")
    val = [r for r in wb["Validation"].iter_rows(min_row=6, values_only=True) if r[0] and "(F5)" in str(r[0])]
    assert len(val) >= 20 and wb["ChargeOffsByVintage"]["D42"].value == DC.LABEL
    fo = wb["FOIA"]
    published = sorted(str(fo.cell(r, 19).value)[:10] for r in range(2, 7))
    assert "2028-06-18" in published                                           # source date kept in the FOIA tab


@pytest.mark.skipif(not HAVE, reason="release folder or template absent")
def test_future_reporting_year_is_a_governed_stop(tmp_path):
    """A 2027 release with VALID 2027 dates needs hidden year grids beyond 2026, which are not implemented: generation
    stops with an explicit message (it never drops the 2027 records silently)."""
    import generate_bank_workbook as G
    as_of = date(2027, 3, 31)
    folder = _release(tmp_path, as_of, [_row("2026-05-01"), _row("2027-02-01")])
    d, _ = GB.S.lender_directory(folder, progress=lambda *_: None)
    sel = GB.S.resolve_lender(d, bank_name="Test Bank", bank_state="CA")
    with pytest.raises(SystemExit) as e:
        G.generate(sel, folder, as_of, output_dir=tmp_path / "out", log=lambda *_: None, inputs="test")
    assert "Reporting year(s) [2027]" in str(e.value) and "not implemented" in str(e.value)


def test_version_identifiers_are_separate_and_not_auto_verified():
    from webapp import intel_adapter as IA
    assert C.FINANCIAL_METHODOLOGY.startswith("fm-1.2") and C.VALIDATION_METHODOLOGY.startswith("val-2.2")
    assert C.WORKBOOK_LAYOUT.startswith("layout-4") and GB.DQ.DQ_VERSION.startswith("dq-1.1")
    assert GB.GENERATOR_VERSION.startswith("stage1-1.8") and "stage1-1.8" not in IA.VERIFIED_VERSIONS
