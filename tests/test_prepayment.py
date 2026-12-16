"""Prepayment and liquidation engine (webapp/prepayment.py, MASTER_EXECUTION_PLAN.md M1).

1. Hand-computed loans: roll-forward, same-year payoff, F4 date exceptions, partial year, charge-off severity.
2. The lender path (dict rows) and the release streaming path (CSV) give identical grids.
3. Oracle: FalconBridge's own FinWise workbook (reference/, cached values calculated by Excel). The engine must equal
   ChgOffs_byNAICs&ChgOffYr (industry rows and Grand Total) and the CumPrepayments vintage shares, except the
   documented template defects, where it must equal the corrected value (D-1, approved 2026-11-05).
"""
import csv
from datetime import date, datetime

import pytest

from webapp import prepayment as PP
from webapp import generator_bridge as GB

AS_OF = date(2026, 9, 30)


def loan(fd, gross, pif="", co="", amt=0, status="EXEMPT", ind="X"):
    return {"FirstDisbursementDate": fd, "GrossApproval": str(gross), "PaidInFullDate": pif, "ChargeOffDate": co,
            "GrossChargeOffAmount": str(amt), "LoanStatus": status, "NaicsDescription": ind}


LOANS = [
    loan("2020-03-01", 100, pif="2022-05-01", status="P I F"),
    loan("2020-06-01", 200, co="2023-02-01", amt=50, status="CHGOFF"),
    loan("2021-01-15", 300, pif="2021-11-01", status="P I F", ind="Y"),          # paid off in its vintage year
    loan("2022-02-01", 400, ind="Y"),
    loan("2026-10-15", 700),                                                     # disbursed after the AsOfDate
    loan("2023-01-01", 500, pif="2026-12-01", status="P I F"),                   # payoff dated after the AsOfDate
]


def by_year(res):
    return {r["year"]: r for r in res["rows"]}


def test_hand_computed_roll_forward_and_rates():
    g = PP.add(PP.grid(LOANS, AS_OF))
    r = by_year(PP.rates(g, AS_OF))
    assert list(r) == list(range(2020, 2027))
    assert (r[2020]["opening"], r[2020]["balance_end"], r[2020]["pif_rate"]) == (0, 300, None)
    # same-year payoff: in the 2021 numerator, in no opening balance
    assert (r[2021]["opening"], r[2021]["pif"], r[2021]["balance_end"], r[2021]["pif_rate"]) == (300, 300, 300, 1.0)
    assert (r[2022]["opening"], r[2022]["pif"], r[2022]["balance_end"]) == (300, 100, 600)
    assert r[2022]["pif_rate"] == pytest.approx(100 / 300)
    # 2023: the 500 loan's payoff is after the AsOfDate (F4), so it stays in the balance; charge-off 200 / 50
    assert (r[2023]["opening"], r[2023]["co"], r[2023]["co_amt"], r[2023]["balance_end"]) == (600, 200, 50, 900)
    assert r[2023]["liq_rate"] == pytest.approx(200 / 600) and r[2023]["severity"] == pytest.approx(0.25)
    assert r[2024]["severity"] is None and r[2024]["pif_rate"] == 0
    # partial year: observed, flagged with its months, not annualized
    assert r[2026]["months"] == 9 and r[2026]["partial"] and r[2026]["pif_rate"] == 0
    assert r[2025]["months"] == 12 and not r[2025]["partial"]
    assert g["dx_disbursed_after"] == 1 and g["dx_disbursed_after_amt"] == 700 and g["dx_pif_after"] == 1
    assert g["loans"] == 6


def test_cumulative_by_vintage():
    cum = {c["vintage"]: c for c in PP.cumulative(PP.add(PP.grid(LOANS, AS_OF)))}
    assert cum[2020]["cum_pif"] == pytest.approx(100 / 300)
    assert cum[2021]["cum_pif"] == 1.0
    assert cum[2022]["cum_pif"] == 0 and cum[2023]["cum_pif"] == 0          # payoff after the AsOfDate excluded
    assert 2026 not in cum                                                   # disbursed after the AsOfDate


def test_add_equals_grid_of_union_and_keys():
    by = PP.grid(LOANS, AS_OF, key=PP.by_industry)
    assert set(by) == {"X", "Y"}
    whole = PP.add(PP.grid(LOANS, AS_OF))
    assert PP.add(by) == whole
    assert PP.add(by, ["Y"])["orig"] == {2021: 300.0, 2022: 400.0}
    assert PP.add(by, ["missing"]) == PP.new_grid()


def test_rates_first_year_keeps_full_roll_forward():
    g = PP.add(PP.grid(LOANS, AS_OF))
    full, cut = by_year(PP.rates(g, AS_OF)), by_year(PP.rates(g, AS_OF, first_year=2023))
    assert list(cut) == [2023, 2024, 2025, 2026] and cut[2023] == full[2023]


def test_months_observed():
    assert PP.months_observed(2026, date(2026, 6, 30)) == 6
    assert PP.months_observed(2026, date(2026, 12, 31)) == 12
    assert PP.months_observed(2027, date(2026, 6, 30)) is None


def test_streaming_path_equals_lender_path(tmp_path, monkeypatch):
    S = GB.S
    fields = list(dict.fromkeys(list(PP.C.REQUIRED_FIELDS) + [
        "AsOfDate", "BankName", "LoanStatus", "FirstDisbursementDate", "GrossApproval", "PaidInFullDate",
        "ChargeOffDate", "GrossChargeOffAmount", "NaicsDescription"]))
    extra = [loan("2021-05-05", 900, status="CANCLD"), loan("", 800, status="COMMIT")]       # excluded
    with open(tmp_path / "FOIA_7a_test.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, restval="")
        w.writeheader()
        for r in LOANS + extra:
            w.writerow(dict(r, AsOfDate="2026-09-30", BankName="B"))
    monkeypatch.setattr(PP.C, "CACHE_DIR", tmp_path / "cache")
    PP._RELEASE.clear()
    rel = PP.release_grid(tmp_path, progress=lambda *_: None)
    assert rel["excluded"] == {"LoanStatus = CANCLD": 1, "blank FirstDisbursementDate": 1}
    assert rel["industries"] == PP.grid(LOANS, AS_OF, key=PP.by_industry)
    PP._RELEASE.clear()                                          # second call: from the disk cache, same content
    again = PP.release_grid(tmp_path, progress=lambda *_: None)
    assert again["industries"] == rel["industries"] and again["as_of_date"] == AS_OF
    res = PP.lender_and_benchmark([LOANS[2], LOANS[3]], AS_OF, again)            # lender in industry Y only
    assert res["industries"] == ["Y"] and res["industries_missing_from_benchmark"] == []
    assert res["benchmark"]["rates"] == res["lender"]["rates"]
    assert S.exclusion_reason("CANCLD", "2020-01-01")


# ---------------------------------------------------------------- oracle: FalconBridge's FinWise workbook
REF = GB.GC.TEMPLATE_PATH
# FalconBridge's cached Grand Total values that are template defects (D-1, approved 2026-11-05); the engine gives the
# corrected value: DL2 / DM2 (2025 / 2026 paid-in-full rate) and MV2 / MW2 (2025 / 2026 severity).
D1_DEFECTS = {"DL2": (2025, "pif_rate"), "DM2": (2026, "pif_rate"), "MV2": (2025, "severity"),
              "MW2": (2026, "severity")}


def _iso(v):
    if v in (None, ""):
        return ""
    return (v.date() if isinstance(v, datetime) else v).isoformat()


@pytest.fixture(scope="module")
def finwise():
    if not REF.exists():
        pytest.skip("FalconBridge reference workbook not available")
    from openpyxl import load_workbook
    wb = load_workbook(REF, data_only=True, read_only=True)
    ws = wb["FOIA"]
    hdr = next(ws.iter_rows(max_row=1, values_only=True))
    ix = {h: i for i, h in enumerate(hdr) if isinstance(h, str)}
    rows = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        if r[ix["BankName"]] is None:
            continue
        rows.append({"FirstDisbursementDate": _iso(r[ix["FirstDisbursementDate"]]),
                     "PaidInFullDate": _iso(r[ix["PaidInFullDate"]]), "ChargeOffDate": _iso(r[ix["ChargeOffDate"]]),
                     "GrossApproval": str(r[ix["GrossApproval"]] or 0),
                     "GrossChargeOffAmount": str(r[ix["GrossChargeOffAmount"]] or 0),
                     "LoanStatus": str(r[ix["LoanStatus"]]), "NaicsDescription": r[ix["NaicsDescription"]]})
    co = list(wb["ChgOffs_byNAICs&ChgOffYr"].iter_rows(min_row=1, max_row=237, values_only=True))
    cp = list(wb["CumPrepayments"].iter_rows(min_row=1, max_row=238, values_only=True))
    wb.close()
    return rows, co, cp


def _close(got, want):
    if want in (None, ""):
        return got in (None, 0, 0.0)
    return got is not None and abs(got - want) <= 1e-9 * max(1.0, abs(want))


def test_engine_equals_finwise_chgoffs_sheet(finwise):
    from openpyxl.utils import column_index_from_string as CI, get_column_letter as L
    rows, co, _ = finwise
    as_of = date(2026, 6, 30)
    by = PP.grid(rows, as_of, key=PP.by_industry)
    years = list(range(1990, 2027))
    blocks = (("C", "balance_end"), ("AP", "pif"), ("DR", "pif_n"), ("FG", "co"), ("GT", "co_amt"), ("IG", "co_n"),
              ("CC", "pif_rate"), ("JW", "liq_rate"), ("LM", "severity"))
    compared, bad, defects = 0, [], {}

    def check(row_no, cells, res):
        nonlocal compared
        yr = {r["year"]: r for r in res["rows"]}
        for col, key in blocks:
            for i, y in enumerate(years):
                if key in ("pif_rate", "liq_rate") and i == 0:
                    continue
                ref = f"{L(CI(col) + i)}{row_no}"
                want = cells[CI(col) - 1 + i]
                got = yr[y][key] if y in yr else (0.0 if key in ("balance_end", "pif", "pif_n", "co", "co_amt",
                                                                 "co_n") else None)
                if row_no == 2 and want is None:
                    continue                                   # Grand Total cells the template leaves blank
                if ref in D1_DEFECTS:
                    defects[ref] = (got, want)
                    continue
                compared += 1
                if not _close(got, want):
                    bad.append((ref, got, want))

    for k in range(3, 237):
        s = co[k][1]
        if s in (None, ""):
            continue
        check(k + 1, co[k], PP.rates(by.get(s, PP.new_grid()), as_of, first_year=1990))
    check(2, co[1], PP.rates(PP.add(by), as_of, first_year=1990))
    assert not bad, bad[:10]
    assert compared > 40000
    # documented template defects: FalconBridge's cached value differs; the engine gives the corrected value
    for ref, (got, want) in defects.items():
        assert not _close(got, want), ref
    total = {r["year"]: r for r in PP.rates(PP.add(by), as_of)["rows"]}
    assert defects["DL2"][0] == pytest.approx(total[2025]["pif"] / total[2024]["balance_end"])
    assert defects["DL2"][0] == pytest.approx(0.0950, abs=5e-4) and defects["DL2"][1] == pytest.approx(0.0482, abs=5e-4)


def test_engine_cumulative_equals_finwise_cumprepayments(finwise):
    from openpyxl.utils import column_index_from_string as CI
    rows, _, cp = finwise
    by = PP.grid(rows, date(2026, 6, 30), key=PP.by_industry)
    compared = 0
    for k in range(4, 238):
        s = cp[k][1]
        if s in (None, "", 0):
            continue
        cum = {c["vintage"]: c for c in PP.cumulative(by.get(s, PP.new_grid()))}
        for i, v in enumerate(range(1991, 2027)):
            orig, share = cp[k][CI("AR") - 1 + i], cp[k][CI("CE") - 1 + i]
            if not orig:
                assert v not in cum
                continue
            compared += 1
            assert cum[v]["orig"] == pytest.approx(orig) and cum[v]["cum_pif"] == pytest.approx(share), (s, v)
    assert compared > 100


# ---------------------------------------------------------------- dashboard section (real release, United Business Bank)
def test_dashboard_panel_united_business_bank():
    folder = GB.GC.PROJECT_ROOT / "source_data" / "20260930"
    if not folder.exists():
        pytest.skip("SBA FOIA release 2026-09-30 not available")
    rows = GB.S.extract_bank("United Business Bank", "CA", folder, cert="57716")["rows"]
    rel = PP.release_grid(folder, progress=lambda *_: None)
    p = PP.panel(rows, rel["as_of_date"], rel)
    lender = {r["year"]: r for r in p["lender"]["rows"]}
    bench = {r["year"]: r for r in p["benchmark"]["rows"]}
    assert p["first_year"] == 1991 and p["last_complete_year"] == 2025 and p["partial_year"] == {"year": 2026, "months": 9}
    # figures reconciled in M3 (generated workbook recalculated by LibreOffice; benchmark workbook classification)
    assert lender[2025]["opening"] == 379448000.0 and lender[2025]["pif"] == 55538500.0
    assert lender[2025]["pif_rate"] == pytest.approx(0.14636656406147877, rel=1e-12)
    assert lender[2026]["pif_rate"] == pytest.approx(0.0920730645584262, rel=1e-12) and lender[2026]["partial"]
    # F-006 (15 December 2026): $530,000 of 2025 payoffs on loans first disbursed later are excluded (independent csv
    # roll-forward: 16,229,056,725 / 137,890,659,157; before the rule 0.11769895672571457)
    assert bench[2025]["pif_rate"] == pytest.approx(0.11769511310060435, rel=1e-12)
    assert p["benchmark"]["industries"] == 380 and p["benchmark"]["industries_missing"] == []
    assert len(p["industries"]) > 0 and len(p["cumulative"]) == 36
    # the section equals the engine's full result
    full = PP.lender_and_benchmark(rows, rel["as_of_date"], rel)
    assert [r["pif_rate"] for r in full["lender"]["rates"]["rows"] if r["year"] >= 1991] == \
        [r["pif_rate"] for r in p["lender"]["rows"]]
    # under an analysis horizon the benchmark is not shown (open decision U-7)
    assert PP.panel(rows, rel["as_of_date"], None, benchmark_note="x")["benchmark"] is None


def test_audit_section_columns_only_in_the_prepayment_download():
    """The prepayment download adds its two event-year columns after the common Loans columns; every other section's
    Loans sheet keeps exactly the existing columns."""
    import os
    from openpyxl import load_workbook
    from webapp import audit_export as AX
    from tests.test_eligibility_audit import _build, SHOREHAM
    heads = {}
    for section in ("activity", "prepayment"):
        _, (path, _) = _build(SHOREHAM, section)
        try:
            heads[section] = next(load_workbook(path, read_only=True)["Loans"].iter_rows(max_row=1, values_only=True))
        finally:
            os.unlink(path)
    common = tuple(h for _, h, _, _ in AX.LOAN_COLS)
    assert heads["activity"] == common
    assert heads["prepayment"][:len(common)] == common and len(heads["prepayment"]) == len(common) + 2
    assert "prepayment" in AX.SECTIONS and AX.COL["pifyr"] == AX.get_column_letter(len(common) + 1)
