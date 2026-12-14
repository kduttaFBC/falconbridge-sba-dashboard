"""Step 6: the analysis horizon in the Excel workbook - the same disclosures as the dashboard, from ONE implementation.

The dashboard (webapp.analysis) and the generator both call disclosure() below, so the vintage coverage, H1
exclusions, undisbursed approvals and D4 industry counts in the workbook are the dashboard's by construction.

A date-filtered horizon adds the Analysis_Horizon sheet (values, plus a reconciliation formula) and live Validation
checks that prove, inside the workbook, that every FOIA row was approved in the window and that the vintage coverage
reconciles to PerformanceSummary. Full history adds no sheet and no check: only two Generation_Info rows naming it, so
its financial content is unchanged.
"""
from datetime import date

from openpyxl.styles import Font, PatternFill

import config as C
import horizon as HZ
import threshold_analysis as TA

SHEET = "Analysis_Horizon"
INT, USD, PCT = "#,##0", "#,##0.00", "0.00%"
# fixed layout of the key cells (Validation checks and the job's post-check read them)
CELL = {"label": "B4", "kind": "B5", "start": "B6", "end": "B7", "as_of": "B8", "methodology": "B9",
        "all": "B12", "in": "B13", "outside": "B14", "h1": "B15", "recon": "B16",
        "undisbursed": "B18", "bench_loans": "B21", "bench_h1": "B22", "industries": "B23"}
COV_HEAD = 27                                   # coverage table header row; vintages from row 28


def _orig(r):
    return float((r.get("GrossApproval") or "0").strip() or 0)


def disclosure(horz, rows_all, rows, excluded, bdata, n_industries, as_of, undisbursed):
    """Step 5 disclosures of the analysis horizon (no financial figure depends on them):
      excluded     H1 - loans without a readable ApprovalDate left out of a date-filtered cohort (lender, benchmark)
      undisbursed  D7 - the lender's approvals in the window that were never disbursed (outside the population)
      coverage     D7 - per disbursement vintage, the share of the lender's eligible loans of that vintage that the
                   approval window holds (below 100% = partial vintage: approval boundary)
      benchmark    H2 / D4 - industries matched within the horizon vs all of the lender's industries"""
    out = {"excluded": {"lender": excluded,
                        "benchmark": {"loans": bdata.get("missing_approval_dates", 0) if horz["filter"] else 0,
                                      "orig": bdata.get("missing_approval_orig", 0) if horz["filter"] else 0},
                        "rule": HZ.rule("missing_approval_date", horz)},
           "undisbursed": undisbursed}
    if horz["filter"]:
        def vint(rs):
            c = {}
            for r in rs:
                x = c.setdefault(TA.vintage_of(r, as_of), [0, 0.0])
                x[0] += 1
                x[1] += _orig(r)
            return c
        allv, inv = vint(rows_all), vint(rows)
        cov = []
        for y in sorted(allv, key=lambda k: (isinstance(k, str), k)):
            n, m = inv.get(y, [0, 0.0]), allv[y]
            cov.append({"vintage": y, "in_horizon": n[0], "all": m[0], "coverage": n[0] / m[0] if m[0] else None,
                        "in_horizon_orig": n[1], "all_orig": m[1], "partial": 0 < n[0] < m[0]})
        out["coverage"] = {"vintages": cov, "rule": ("Share of the lender's eligible loans of each disbursement vintage "
                           "in the analysis population (first disbursed in the selected window and meeting the segment and "
                           "N/A criteria). Below 100%: the vintage is only partly in the cohort (window boundary or "
                           "criteria); this is not a partial reporting year." if HZ.is_consolidated(horz) else
                           "Share of the lender's eligible loans of each disbursement vintage "
                           "approved in the selected window. Below 100%: the vintage is only partly in the cohort "
                           "(approval-period boundary); this is not a partial reporting year.")}
        lender_all = {(r.get(C.F_SECTOR) or C.NA_SECTOR) for r in rows_all}
        out["benchmark"] = {"industries_in_horizon": n_industries, "industries_all_history": len(lender_all),
                            "rule": HZ.RULES["fy2000_industries"]}
    return out


def bank_period_label(horz, as_of):
    """PerformanceSummary K3 under a horizon (Full history keeps the template's FY label)."""
    return (f"Approved {horz['start']} to {horz['end']} - Originations (performance as of "
            f"{as_of.month}/{as_of.year})")


def bench_period_label(horz, as_of):
    s = max(horz["start"], HZ.FY2000_START.isoformat())
    return (f"{'First disbursed' if HZ.is_consolidated(horz) else 'Approved'} {s} to {horz['end']} "
            f"(FY{C.BENCHMARK_FIRST_FY} onward) - Originations & Performance "
            f"(as of {as_of.month}/{as_of.year})")


def _w(horz):
    """Date-basis wording (§9.12): the consolidated criteria select by FirstDisbursementDate, the earlier horizon by
    ApprovalDate. Wording only; the earlier texts are unchanged."""
    c = HZ.is_consolidated(horz)
    return {"v": "first disbursed" if c else "approved", "V": "FIRST DISBURSED" if c else "APPROVED",
            "df": "FirstDisbursementDate" if c else "ApprovalDate", "win": "disbursement window" if c else "approval window",
            "Win": "Disbursement window" if c else "Approval window", "dates": "disbursement dates" if c else "approval dates",
            "nf": "disbursement-date" if c else "approval-date",
            "sel": " and meeting the loan segment and N/A criteria" if c else ""}


def info_rows(horz, disc=None, n_all=None, n_rows=None):
    """Generation_Info rows. Every workbook names its horizon; the job's post-check reads these rows back."""
    w = _w(horz)
    rows = [("Analysis horizon", horz["label"]),
            ("Analysis horizon: kind", horz["kind"]),
            (f"Analysis horizon: {w['win']}", f"{horz['start'] or 'first record'} to {horz['end']}"
             + ("" if horz["filter"] else f" (no {w['nf']} filter)")),
            ("Analysis horizon: performance observed through (AsOfDate)", horz["as_of"]),
            ("Analysis horizon methodology", HZ.METHODOLOGY)]
    if HZ.is_consolidated(horz):                # MASTER_EXECUTION_PLAN §9.12 (client approval 14 December 2026)
        rows += [("Analysis criteria (consolidated, client approval 14 December 2026)", horz["description"]),
                 ("Analysis criteria: date basis", "FirstDisbursementDate (the window above is a disbursement window; "
                  "the FY2000-onward comparison and the SBA benchmark use FirstDisbursementDate on or after 1999-10-01)"),
                 ("Analysis criteria: loan segment", f"{HZ.SEGMENT_LABELS[horz['segment']]}"
                  + ("" if horz["segment"] == "total" else f" (GrossApproval rounded to whole dollars "
                     f"{'>' if horz['segment'] == 'above' else '<='} ${horz['threshold']:,}), lender and SBA benchmark")),
                 ("Analysis criteria: N/A and missing NAICS", "included" if horz["include_na"] else
                  "excluded from the lender and the SBA benchmark")]
    if horz["filter"]:
        ex = disc["excluded"]
        rows += [
            ("Analysis horizon: lender population", f"{n_rows:,} of the lender's {n_all:,} eligible loans {w['v']} in "
             f"the window{w['sel']} are written to the FOIA tab; every sheet, check and benchmark comparison uses them only. "
             f"See {SHEET}."),
            (f"Analysis horizon: excluded, missing or unreadable {w['df']} (H1)",
             f"lender {ex['lender']['loans']:,} loans / ${ex['lender']['orig']:,.0f}; SBA benchmark "
             f"{ex['benchmark']['loans']:,} loans / ${ex['benchmark']['orig']:,.0f}"),
            ("Analysis horizon: SBA benchmark", (("SBA loans first disbursed in the same window and on or after "
             "1999-10-01 (FY2000 onward, D5), meeting the same loan segment and N/A criteria") if HZ.is_consolidated(horz)
             else "SBA loans approved in the same window and FY2000 onward (D5)") + ", in the "
             f"lender's {disc['benchmark']['industries_in_horizon']} industries among its loans in the window (D4; "
             f"{disc['benchmark']['industries_all_history']} across all {w['dates']})."),
            ("Analysis horizon: cumulative performance", "Statuses, charge-offs and payoffs are observed through the "
             "AsOfDate whatever the window end date: cumulative performance to date, not a default probability over "
             "a fixed period; younger cohorts have had less time to default.")]
    return rows


def notes_rows(horz, disc):
    """Benchmark_Notes rows for a date-filtered horizon (placed first, after the status rows)."""
    if not horz["filter"]:
        return []
    ex = disc["excluded"]["benchmark"]
    w = _w(horz)
    return [("head", "Analysis horizon (applies to every benchmark figure in this workbook)", None, None),
            ("row", w["Win"], (f"SBA loans first disbursed {horz['start']} to {horz['end']} (inclusive) AND on or after "
             f"1999-10-01 (FY{C.BENCHMARK_FIRST_FY} onward, D5), meeting the same loan segment and N/A criteria; "
             f"performance observed through {horz['as_of']}." if HZ.is_consolidated(horz) else
             f"SBA loans approved {horz['start']} to {horz['end']} (inclusive) AND approved "
             f"FY{C.BENCHMARK_FIRST_FY} onward (D5); performance observed through {horz['as_of']}."), horz["label"]),
            ("row", "Industry matching (D4 / H2)", f"The lender's {disc['benchmark']['industries_in_horizon']} "
             f"industries among its loans {w['v']} in the window "
             f"({disc['benchmark']['industries_all_history']} across all {w['dates']}).", HZ.rule("fy2000_industries", horz)),
            ("row", f"Loans without a readable {w['df']} (H1)", f"{ex['loans']:,} SBA loans, ${ex['orig']:,.0f} "
             "original amount: excluded from this window, disclosed, not inferred.", HZ.rule("missing_approval_date", horz))]


def write_sheet(wb, horz, disc, n_all, all_orig, rows, btot, ps_info):
    """Analysis_Horizon: the dashboard's horizon disclosures, as values, with the population reconciliation."""
    ws = wb.create_sheet(SHEET)
    w = _w(horz)
    bold, head = Font(bold=True), PatternFill("solid", fgColor="DCE6F1")
    ex = disc["excluded"]
    n_in, in_orig = len(rows), sum(_orig(r) for r in rows)
    out_n = n_all - n_in - ex["lender"]["loans"]
    out_o = all_orig - in_orig - ex["lender"]["orig"]
    ws["A1"] = f"Analysis horizon - {horz['label']}"
    ws["A1"].font = Font(bold=True, size=13)
    ws["A2"] = (f"Every figure in this workbook covers only the lender's eligible loans {w['V']} in the window below "
                f"(start and end inclusive){w['sel']}, and the SBA benchmark the SBA loans {w['v']} in the same window"
                f"{w['sel'].replace(' and meeting', ', meeting')}. Statuses, "
                "charge-offs and payoffs are observed through the reporting date: cumulative performance to date, not a "
                "default probability over a fixed period. Published records, dates and data-quality classifications are "
                "unchanged.")
    kv = [("label", "Analysis horizon", horz["label"], None), ("kind", "Horizon kind", horz["kind"], None),
          ("start", f"{w['Win']}: start (inclusive)", date.fromisoformat(horz["start"]), "yyyy-mm-dd"),
          ("end", f"{w['Win']}: end (inclusive)", date.fromisoformat(horz["end"]), "yyyy-mm-dd"),
          ("as_of", "Reporting date (SBA FOIA AsOfDate): performance observed through",
           date.fromisoformat(horz["as_of"]), "yyyy-mm-dd"),
          ("methodology", "Horizon methodology", HZ.METHODOLOGY, None)]
    for k, label, v, fmt in kv:
        ws[CELL[k]] = v
        ws[CELL[k].replace("B", "A")] = label
        if fmt:
            ws[CELL[k]].number_format = fmt
    ws["A11"], ws["B11"], ws["C11"] = "Lender population", "Loans", "Original amount ($)"
    cons = HZ.is_consolidated(horz)
    for k, label, n, o in (("all", f"Eligible loans of the lender, all {w['dates']}", n_all, all_orig),
                           ("in", (f"First disbursed in the window{w['sel']}: the analysed population (FOIA tab)" if cons
                                   else "Approved in the window: the analysed population (FOIA tab)"), n_in, in_orig),
                           ("outside", ("Not selected: first disbursed outside the window, or outside the loan segment / "
                                        "N/A criteria" if cons else "Approved outside the window"), out_n, out_o),
                           ("h1", f"Excluded: missing or unreadable {w['df']} (H1, disclosed)", ex["lender"]["loans"],
                            ex["lender"]["orig"])):
        r = int(CELL[k][1:])
        ws.cell(r, 1, label)
        ws.cell(r, 2, n).number_format = INT
        ws.cell(r, 3, o).number_format = USD
    ws["A16"] = "Reconciliation: in window + outside + excluded (H1) = all eligible loans"
    ws["B16"] = '=IF(B13+B14+B15=B12,"PASS","FAIL")'
    ws["C16"] = '=IF(ABS(C13+C14+C15-C12)<0.005,"PASS","FAIL")'
    u = disc["undisbursed"]
    ws["A18"] = ("Separate approval-based disclosure (D7): loans with an ApprovalDate in the window never disbursed; "
                 "outside the disbursement-based population, in no figure" if cons else
                 "Undisbursed approvals in the window (D7): outside the analysed population, in no figure")
    if "error" in u:
        ws["B18"] = f"not available: {u['error']}"
    else:
        ws["B18"], ws["C18"] = u["loans"], u["orig"]
        ws["B18"].number_format, ws["C18"].number_format = INT, USD
        ws["D18"] = "; ".join(f"{k} {v}" for k, v in u["by_status"].items()) or "none"
    ws["A20"], ws["B20"], ws["C20"] = "SBA benchmark", "Loans", "Original amount ($)"
    ws["A21"] = ("Benchmark population: first disbursed in the window AND from 1999-10-01 (D5), same loan segment and "
                 "N/A criteria, all industries" if cons else
                 "Benchmark population: approved in the window AND FY2000 onward (D5), all industries")
    ws["B21"], ws["C21"] = btot[0], btot[1]
    ws["A22"] = f"Benchmark loans excluded: missing or unreadable {w['df']} (H1)"
    ws["B22"], ws["C22"] = ex["benchmark"]["loans"], ex["benchmark"]["orig"]
    ws["A23"] = "Industries matched (D4): the lender's industries among its loans in the window"
    ws["B23"] = disc["benchmark"]["industries_in_horizon"]
    ws["C23"] = f"of {disc['benchmark']['industries_all_history']} across all of the lender's {w['dates']}"
    ws["A24"] = disc["benchmark"]["rule"]
    for c in ("B21", "B22", "B23"):
        ws[c].number_format = INT
    for c in ("C21", "C22"):
        ws[c].number_format = USD
    ws["A26"] = "Vintage coverage (D7): " + disc["coverage"]["rule"]
    heads = ("Vintage (FirstDisbursementDate year)", f"Loans {w['v']} in the window{w['sel']}", "All eligible loans of the vintage",
             "Coverage", "Original amount in the window ($)", "Original amount, all ($)", "Vintage status",
             "PerformanceSummary row")
    for c, h in enumerate(heads, start=1):
        x = ws.cell(COV_HEAD, c, h)
        x.font, x.fill = bold, head
    yr, dx = ps_info["year_rows"], ps_info["date_exception_row"]
    r = COV_HEAD
    for r, v in enumerate(disc["coverage"]["vintages"], start=COV_HEAD + 1):
        ws.cell(r, 1, v["vintage"])
        ws.cell(r, 2, v["in_horizon"]).number_format = INT
        ws.cell(r, 3, v["all"]).number_format = INT
        ws.cell(r, 4, f"=IF(C{r}=0,\"n/a\",B{r}/C{r})").number_format = PCT
        ws.cell(r, 5, v["in_horizon_orig"]).number_format = USD
        ws.cell(r, 6, v["all_orig"]).number_format = USD
        ws.cell(r, 7, "none in the window" if not v["in_horizon"] else
                "partial: approval boundary" if v["partial"] else "complete")
        ps_row = dx if v["vintage"] == TA.DX else yr.get(v["vintage"])
        ws.cell(r, 8, ps_row if ps_row else "before the template's first year")
    last = r
    ws.cell(last + 1, 1, "Total").font = bold
    ws.cell(last + 1, 2, f"=SUM(B{COV_HEAD + 1}:B{last})").number_format = INT
    ws.cell(last + 1, 3, f"=SUM(C{COV_HEAD + 1}:C{last})").number_format = INT
    ws.cell(last + 3, 1, "Rules").font = bold
    for i, t in enumerate((HZ.rule("missing_approval_date", horz), HZ.rule("fy2000_industries", horz), u.get("rule", "")),
                          start=last + 4):
        ws.cell(i, 1, t)
    for col, w in zip("ABCDEFGH", (70, 22, 22, 12, 22, 22, 28, 22)):
        ws.column_dimensions[col].width = w
    for c in ("A11", "A20"):
        ws[c].font = bold
    return {"coverage_first": COV_HEAD + 1, "coverage_last": last}


def checks(horz, disc, n_rows, n_all, ps_info, n_industries):
    """Live Validation checks of a date-filtered horizon (none for Full history):
      * every FOIA row has a readable ApprovalDate inside the window (count dated = rows; none before / after);
      * PerformanceSummary loans = the analysed population; population reconciliation on Analysis_Horizon;
      * each vintage's in-window count on Analysis_Horizon = the PerformanceSummary vintage row (template formula);
      * the workbook's industry rows (which drive the benchmark industry match) = the in-window industries (D4)."""
    if not horz["filter"]:
        return []
    s, e = date.fromisoformat(horz["start"]), date.fromisoformat(horz["end"])
    d = lambda x: f"DATE({x.year},{x.month},{x.day})"                    # noqa: E731
    sec = "Analysis horizon (Step 6)"
    # consolidated criteria (§9.12): the window is on FirstDisbursementDate (FOIA!S), otherwise ApprovalDate (FOIA!Q)
    col, fld, verb = (("FOIA!$S:$S", "FirstDisbursementDate", "first disbursed") if HZ.is_consolidated(horz)
                      else ("FOIA!$Q:$Q", "ApprovalDate", "approved"))
    out = [
        (sec, f"FOIA rows with a readable {fld} = loans in the analysed population", f"=COUNT({col})",
         fld, n_rows, INT),
        (sec, f"FOIA rows {verb} before the window start ({s})", f'=COUNTIFS({col},"<"&{d(s)})',
         fld, 0, INT),
        (sec, f"FOIA rows {verb} after the window end ({e})", f'=COUNTIFS({col},">"&{d(e)})',
         fld, 0, INT),
        (sec, f"PerformanceSummary # of Loans Orig. (K6) = loans {verb} in the window", f"={C.SH_SUMMARY}!K6",
         "ApprovalDate, FirstDisbursementDate, LoanStatus", n_rows, INT),
        (sec, "Analysis_Horizon population: in window + outside + excluded (H1) = all eligible loans",
         f"={SHEET}!B13+{SHEET}!B14+{SHEET}!B15", fld, n_all, INT),
        (sec, "Industry rows on PerformanceSummary = the lender's industries among its loans in the window (D4)",
         f"=ROWS({C.SH_SUMMARY}!B{min(ps_info['sector_rows'].values())}:B{max(ps_info['sector_rows'].values())})",
         f"NaicsDescription, {fld}", n_industries, INT),
    ]
    yr, dx = ps_info["year_rows"], ps_info["date_exception_row"]
    for i, v in enumerate(disc["coverage"]["vintages"]):
        ps_row = dx if v["vintage"] == TA.DX else yr.get(v["vintage"])
        if ps_row:
            out.append((sec, f"Vintage coverage {v['vintage']}: loans in the window (Analysis_Horizon) = "
                             f"PerformanceSummary K{ps_row}", f"={C.SH_SUMMARY}!K{ps_row}",
                        "FirstDisbursementDate, ApprovalDate", v["in_horizon"], INT))
    return out

