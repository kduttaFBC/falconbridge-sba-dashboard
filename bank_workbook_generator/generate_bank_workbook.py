"""Bank Workbook Generator - Stage 1 (local).

Select the SBA FOIA release (reporting period) and the bank -> confirm the lender's identity -> extract the bank's
eligible FOIA records from the four processed historical files (fix_foia.py output) -> populate a clean copy of
FalconBridge's existing Excel template. Excel's existing formulas perform the Performance Summary calculations when
the file is opened.

Usage:
  python3 generate_bank_workbook.py                                   # interactive: period, search, selection
  python3 generate_bank_workbook.py --as-of 2026-06-30 --fdic-cert 35323
  python3 generate_bank_workbook.py --as-of 2026-06-30 --bank-name "FinWise Bank" --bank-state UT

Different lenders are never combined: if a Bank Name + Bank State holds records of more than one lender, the
generator stops and lists the evidence (FDIC certificate, SBA LocationID, city) so the analyst can choose.
"""
import argparse
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark as B                    # noqa: E402
import config as C                       # noqa: E402
import source_data as S                  # noqa: E402
import threshold_analysis as TA          # noqa: E402
from foia_xml_writer import write_foia_sheet          # noqa: E402
from template_populator import build_template_copy   # noqa: E402
from validation import benchmark_checks, build_checks  # noqa: E402
import data_quality as DQ                            # noqa: E402
import horizon as HZ                                 # noqa: E402
import horizon_report as HR                          # noqa: E402

# Generator implementation version. stage1-1.6 = Steps 2 and 3 of the data-quality controls (classifier and sheet,
# F3, F1/F2 loan age, F4 Date exceptions, F5 reconciliation); stage1-1.7 = Step 4 (benchmark window, not used by the
# workbook); stage1-1.8 = Step 6 (the analysis horizon in the workbook). The methodology, layout, validation and data-quality
# identifiers are versioned separately in config.py / data_quality.py.
VERSION = ("stage1-1.8 (configurable original loan balance threshold; preliminary industry-matched benchmark; "
           "template corrections D-1/D-1c/D-1d in ChgOffs_byNAICs&ChgOffYr; data-quality controls F1-F5; "
           "analysis horizon: approval-date cohort for the lender and the benchmark, Analysis_Horizon sheet (Step 6))")
WORKBOOK_LAYOUT = C.WORKBOOK_LAYOUT
RESOLUTION = {
    "UNIQUE": "Unique - one lender under this BankName and BankState",
    "RESTRICTED_TO_FDIC_CERT": "Restricted to the selected FDIC certificate; other lenders with the same BankName and "
                               "BankState are excluded",
    "RESTRICTED_TO_LOCATION_IDS": "Restricted to the SBA LocationIDs selected by the analyst",
}


# ---------------------------------------------------------------- reporting period
def _folder_date(name):
    return datetime.strptime(name, "%Y%m%d").date() if re.fullmatch(r"\d{8}", name) else None


def choose_period_interactively():
    snaps = S.snapshots()
    if not snaps:
        raise SystemExit(f"No FOIA release folders found in {C.SOURCE_DIR}. Put the fix_foia.py output for a release in "
                         f"source_data/<YYYYMMDD>, e.g. source_data/20260630.")
    names = list(snaps)
    if len(names) == 1:
        print(f"Reporting period (SBA FOIA release): {names[0]}")
        return snaps[names[0]], _folder_date(names[0])
    print("\nAvailable SBA FOIA releases:")
    for i, n in enumerate(names, start=1):
        print(f"{i:>3}  {n}")
    while True:
        pick = input("Enter the number of the reporting period: ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(names):
            n = names[int(pick) - 1]
            return snaps[n], _folder_date(n)


# ---------------------------------------------------------------- bank selection
def _print_lenders(lenders):
    for x in lenders:
        print(f"      FDIC cert {x['cert'] or '(none)':>8}  SBA LocationID {x['location_id']:>8}  {x['city'][:24]:24} "
              f"{x['eligible']:>8,} eligible loans")


def _resolve_interactively(directory, name, state, entry, cert):
    locs = None
    while True:
        try:
            return S.resolve_lender(directory, cert=cert, bank_name=name, bank_state=state, location_ids=locs)
        except S.LenderSelectionError as e:
            print(f"\n{e}")
            if len(entry["certs"]) > 1 and (cert is None or S.norm_id(cert) not in entry["certs"]):
                cert = input("Enter the FDIC certificate of the bank you want (Enter to cancel): ").strip() or None
                if cert is None:
                    return None
            else:
                ids = input("Enter the SBA LocationIDs to include, separated by commas (Enter to cancel): ").strip()
                if not ids:
                    return None
                locs = [x.strip() for x in ids.split(",") if x.strip()]


def choose_bank_interactively(directory):
    while True:
        q = input("\nType part of the bank name, or its FDIC certificate number ('q' to quit): ").strip()
        if q.lower() == "q":
            sys.exit(0)
        if len(q) < 2:
            print("Please type at least 2 characters.")
            continue
        if q.isdigit():
            hits = [(k, v) for k, v in directory.items() if S.norm_id(q) in v["certs"] and v["eligible"] > 0]
        else:
            hits = [(k, v) for k, v in directory.items() if q.lower() in k[0].lower() and v["eligible"] > 0]
        hits.sort(key=lambda kv: -kv[1]["eligible"])
        if not hits:
            print("No bank found with eligible loans for that text. Try a shorter or different spelling.")
            continue
        print(f"\n{'#':>3}  {'Bank Name':50} {'State':5} {'Eligible loans':>14}  {'FDIC cert(s)':18} Lender IDs")
        for i, ((name, state), v) in enumerate(hits[:40], start=1):
            certs = ", ".join(c or "(none)" for c in v["certs"])
            flag = "  <- more than one lender" if len(v["certs"]) > 1 else ""
            print(f"{i:>3}  {name[:50]:50} {state:5} {v['eligible']:>14,}  {certs[:18]:18} {v['location_ids']:>3}{flag}")
        if len(hits) > 40:
            print(f"     ... {len(hits) - 40} more; type a longer name to narrow the list.")
        pick = input("\nEnter the number of the bank (or press Enter to search again): ").strip()
        if not (pick.isdigit() and 1 <= int(pick) <= min(40, len(hits))):
            continue
        (name, state), v = hits[int(pick) - 1]
        sel = _resolve_interactively(directory, name, state, v, S.norm_id(q) if q.isdigit() else None)
        if sel is None:
            continue
        print(f"\nSelected lender: {sel['bank_name']}, {sel['bank_state']} - FDIC cert {sel['cert'] or '(none)'}")
        _print_lenders(sel["selected"])
        if sel["excluded"]:
            print("   Not included (other lenders with the same Bank Name and Bank State):")
            _print_lenders(sel["excluded"])
        if input("Generate the workbook for this lender? [y/n]: ").strip().lower().startswith("y"):
            return sel


def safe_filename(text):
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")[:80]


# ---------------------------------------------------------------- generation
def _event_years(rows, as_of):
    """Years the hidden year grids must hold: disbursement, payoff and charge-off years of records dated on or before
    the AsOfDate (F4). Records dated after it go to the Date exceptions rows / columns, are counted separately and
    reconciled (F5) - they never decide the grid years. Returns (years, number of date-exception records)."""
    years, exceptions = set(), 0
    for r in rows:
        fd = S.parse_date(r[C.F_FIRST_DISBURSEMENT])
        if fd > as_of:
            exceptions += 1
            continue
        years.add(fd.year)
        for field in ("PaidInFullDate", "ChargeOffDate"):
            if r.get(field, "").strip():
                d = S.parse_date(r[field])
                if d > as_of:
                    exceptions += 1
                else:
                    years.add(d.year)
    return years, exceptions


def benchmark_guards(tabs, sector_labels, last_year=C.TEMPLATE_HIDDEN_TAB_LAST_YEAR):
    """Loan and defaulted counts behind each benchmark ratio, for the empty-group safeguard (template_populator).
    Vintage rows run to the reporting year, plus the Date exceptions row (F4)."""
    years = list(range(C.BENCHMARK_FIRST_VINTAGE, max(C.TEMPLATE_HIDDEN_TAB_LAST_YEAR, last_year) + 1)) + [B.DX]
    out = {}
    for (sfx, _), base in zip(B.GROUPS, ("X", "AJ", "AV", "BH", "BT")):
        vint, sec = tabs[sfx]["vintage"], tabs[sfx]["sector"]
        v = {y: (vint.get(y, [0] * 10)[0], vint.get(y, [0] * 10)[2]) for y in years}
        out[base] = {"vintage": v, "sector": {s: sec[s][0] for s in sector_labels},
                     "row6": (sum(sec[s][0] for s in sector_labels), sum(sec[s][2] for s in sector_labels)),
                     "r20": (sum(a for a, _ in v.values()), sum(b for _, b in v.values())),
                     "r57": sum(v[y][0] for y in range(2019, 2027))}
    return out


def data_quality_section(folder, as_of, selection, rows, log=print, horizon=None, selected_rows=None, rel=None):
    """The analysis's data-quality section (data_quality.py), with the comparison to the previous available release -
    the same content as the dashboard's Methodology & Reports panel (release, lender and horizon scopes)."""
    sm = TA.status_map_from_template()
    rel = rel or DQ.release_exceptions(folder, as_of, sm, progress=log)
    earlier = sorted((d, f) for n, f in S.snapshots().items() if (d := _folder_date(n)) and d < as_of)
    comparison = None
    if earlier:
        prev_date, prev_folder = earlier[-1]
        comparison = DQ.compare_releases(prev_folder, DQ.release_exceptions(prev_folder, prev_date, sm, progress=log),
                                         folder, rel, progress=log)
    return DQ.section(rel, selection, rows, sm, comparison, horizon=horizon, selected_rows=selected_rows)


HZ_SUFFIX = {"5y": "_HZ5y", "10y": "_HZ10y", "20y": "_HZ20y", "fy2000": "_HZFY2000"}


def resolve_horizon(horizon, as_of, rel):
    """The analysis horizon of this workbook, resolved with the dashboard's rules (horizon.resolve) against the release
    AsOfDate. horizon = {"kind", "start", "end"} as selected, or None (Full history). An invalid selection stops
    generation with its reason - it is never replaced by Full history."""
    h = horizon or {}
    earliest = rel.get("earliest_approval")
    try:
        r = HZ.resolve(h.get("kind") or "full", as_of, h.get("start") or None, h.get("end") or None,
                       earliest=date.fromisoformat(earliest) if earliest else None)
        c = h.get("criteria")                  # consolidated criteria (MASTER_EXECUTION_PLAN §9.12)
        return HZ.consolidate(r, c["threshold"], c["segment"], c["include_na"]) if c else r
    except HZ.HorizonError as e:
        raise SystemExit(f"Not generated: {e}") from None


def generate(selection, folder, as_of_expected=None, output_dir=None, overwrite=False, log=print, inputs="interactive",
             threshold=None, horizon=None, benchmark_data=None):
    """benchmark_data(h, threshold) -> benchmark.aggregate's data for consolidated criteria (horizon "criteria" given;
    MASTER_EXECUTION_PLAN §9.12): the web application passes its release loan-table source. None: benchmark.aggregate."""
    t0 = time.time()
    threshold = C.BENCHMARK_STANDARD_MIN if threshold is None else int(threshold)
    if threshold < 0:
        raise SystemExit("The original loan balance threshold must be a whole-dollar amount of 0 or more.")
    default_t = threshold == C.BENCHMARK_STANDARD_MIN
    bank_name, bank_state = selection["bank_name"], selection["bank_state"]
    files = S.source_files(folder)
    log(f"Extracting '{bank_name}, {bank_state}' (FDIC cert {selection['cert'] or 'none'}, "
        f"LocationID {', '.join(selection['location_ids'])}) from the historical files...")
    ext = S.extract_bank(bank_name, bank_state, folder, cert=selection["cert"] or None,
                         location_ids=selection["location_ids"])
    rows_all = ext["rows"]
    n_all = len(rows_all)                                  # the lender's eligible loans (all approval dates)
    if not rows_all:
        raise SystemExit(f"No eligible loans for '{bank_name}, {bank_state}'.")
    lists = S.build_lists(rows_all)
    as_of = S.snapshot_as_of(lists["as_of_values"], as_of_expected)
    sm_t = TA.status_map_from_template()
    log("Data-quality exceptions (classification and disclosure only)...")
    rel = DQ.release_exceptions(folder, as_of, sm_t, progress=log)
    # Step 6: the analysis horizon - one approval-date cohort for every sheet, check and benchmark comparison
    horz = resolve_horizon(horizon, as_of, rel)
    rows, h1 = HZ.select_disclosed(rows_all, horz)
    if horz["filter"] or HZ.is_consolidated(horz):
        log(f"Analysis horizon: {horz['description']} - {len(rows):,} of {len(rows_all):,} eligible loans"
            + (f"; {h1['loans']} without a readable {HZ.date_field(horz)} excluded (H1)" if h1["loans"] else ""))
        if not rows:
            raise SystemExit(f"Not generated: no eligible loan of '{bank_name}, {bank_state}' meets the analysis "
                             f"criteria ({horz['description']}). An empty population has no figures "
                             "(never 0%), so no workbook is produced; Full history is not substituted.")
        lists = S.build_lists(rows)
    for name, *_ in lists["sectors"] + lists["subprograms"]:
        if name.startswith("="):
            raise SystemExit(f"A sector or subprogram name starts with '=' ({name!r}); it would be read as a formula.")
    years, date_exceptions = _event_years(rows, as_of)
    late = sorted(y for y in years if y > C.TEMPLATE_HIDDEN_TAB_LAST_YEAR)
    if late:
        # governed stop: these are VALID dates (on or before the AsOfDate) in a reporting year the template's hidden
        # year grids do not cover. Records dated after the AsOfDate never cause this: they are Date exceptions.
        raise SystemExit(f"Reporting year(s) {late}: valid disbursement, paid-in-full or charge-off dates fall after "
                         f"{C.TEMPLATE_HIDDEN_TAB_LAST_YEAR}, the last year of the template's hidden year grids "
                         "(ChgOffs, OrigAmt, CumPrepayments, ChargeOffsByVintage, Status_by_Vintage). Extending those "
                         "grids is not implemented yet; nothing was generated. (Records dated after the AsOfDate are "
                         "placed in Date exceptions rows and columns and do not stop generation.)")
    if date_exceptions:
        log(f"  {date_exceptions} record date(s) after the AsOfDate: placed in Date exceptions rows / columns "
            "(published dates kept; reconciled on the Validation sheet)")
    early = sorted(y for y in years if y < C.TEMPLATE_HIDDEN_TAB_FIRST_YEAR)
    excluded = ext["excluded"]
    na = lists["na"]
    log(f"  records {ext['total_records']:,}; eligible {len(rows):,}; excluded {excluded or 'none'}")
    log(f"  sectors {len(lists['sectors'])} named + {'N/A' if na else 'no N/A'}; "
        f"subprograms {len(lists['subprograms'])}; vintages {lists['vintages'][0]}-{lists['vintages'][-1]}")

    output_dir = Path(output_dir or C.OUTPUT_DIR / f"{as_of:%Y%m%d}")
    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = {"UNIQUE": "", "RESTRICTED_TO_FDIC_CERT": f"_FDIC{selection['cert']}",
              "RESTRICTED_TO_LOCATION_IDS": "_LocID" + "-".join(selection["location_ids"])}[selection["status"]]
    tsfx = "" if default_t else f"_GT{threshold}"
    hsfx = "" if not horz["filter"] else HZ_SUFFIX.get(horz["kind"]) or \
        f"_HZ{horz['start'].replace('-', '')}-{horz['end'].replace('-', '')}"
    csfx = ""                                              # consolidated criteria (§9.12): segment and N/A option
    if HZ.is_consolidated(horz):
        csfx = {"total": "", "above": "_Standard", "below": "_Small"}[horz["segment"]] + ("_InclNA" if horz["include_na"]
                                                                                           else "")
    out = output_dir / f"{safe_filename(bank_name)}_{bank_state}{suffix}_{as_of:%Y%m%d}{tsfx}{hsfx}{csfx}.xlsx"
    if out.exists() and not overwrite:
        raise SystemExit(f"{out} already exists. Move it, or re-run with --overwrite to replace it.")

    dq_section = data_quality_section(folder, as_of, selection, rows_all, log, horizon=horz, selected_rows=rows, rel=rel)
    log("Industry-matched SBA benchmark (PRELIMINARY)...")
    if HZ.is_consolidated(horz):
        if benchmark_data is None:
            raise SystemExit("Not generated: consolidated criteria need the release loan-table benchmark source.")
        bdata = benchmark_data(horz, threshold)
    else:
        bdata = B.aggregate(folder, progress=log, threshold=threshold, window=HZ.ordinal_window(horz))
    S.snapshot_as_of(bdata["as_of_values"], as_of)          # every benchmark loan carries the selected AsOfDate
    sector_labels = [s[0] for s in lists["sectors"]] + ([C.NA_SECTOR] if na else [])
    tabs = B.tables(bdata, sector_labels, as_of.year)
    btot = B.totals(bdata)
    disc = HR.disclosure(horz, rows_all, rows, h1, bdata, len(sector_labels), as_of,
                         DQ.undisbursed_in_window(rel, selection, horz))
    all_orig = sum(float((r.get("GrossApproval") or "0").strip() or 0) for r in rows_all)
    # Every full-history figure is computed by now (AsOfDate check, data-quality section, horizon disclosure, original
    # total, count). Release the full-history row list before the template and FOIA phases, where the job's memory
    # peaks: under a date-filtered horizon the loans outside the window are freed; the workbook is unchanged.
    ext["eligible"] = n_all
    ext["rows"] = None
    del rows_all
    q = (as_of.month - 1) // 3 + 1

    def notes(flags):
        base = B.notes_rows(bdata, as_of, folder, sector_labels, flags, tabs)
        return base[:2] + HR.notes_rows(horz, disc) + base[2:]

    def extra(wb, ps, sm):
        name = TA.write_sheet(wb, ps, sm, rows, as_of, threshold, sector_labels, horizon=horz)
        DQ.write_sheet(wb, dq_section)
        if horz["filter"]:
            HR.write_sheet(wb, horz, disc, n_all, all_orig, rows, btot, ps)
        return name
    bench = {
        "period_label": HR.bench_period_label(horz, as_of) if horz["filter"] else
                        f"FY{C.BENCHMARK_FIRST_FY} - Q{q} {as_of.year} Originations & Performance "
                        f"(as of {as_of.month}/{as_of.year})",
        **({"bank_period_label": HR.bank_period_label(horz, as_of)} if horz["filter"] else {}),
        "banner": "PRELIMINARY industry-matched SBA 7(a) benchmark: vintage rows and row 6 = SBA loans in this lender's "
                  "industries; sector rows = all SBA loans in each industry. Subject to FalconBridge's methodology "
                  "confirmation - see Benchmark_Notes.",
        "totals": btot,
        "write_sheets": lambda wb: B.write_sheets(wb, tabs, as_of, f"{bank_name}, {bank_state}"),
        "notes": notes,
        "group_titles": {"AJ": f"All SBA 7(a) - Standard (Bal > {B.threshold_label(threshold)})",
                         "AV": f"All SBA 7(a)  - Small (Bal <= {B.threshold_label(threshold)})"},
        "guards": benchmark_guards(tabs, sector_labels, as_of.year),
        "extra_sheets": extra,
    }
    log(f"  benchmark population {btot[0]:,} loans; lender's industries {len(sector_labels)}")

    statuses = sorted({r[C.F_LOAN_STATUS].strip() for r in rows})
    city = ", ".join(sorted({x["city"] for x in selection["selected"]}))
    street = "; ".join(sorted({x["street"] for x in selection["selected"]}))
    info = [
        ("Generated (local time)", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("Generator version", VERSION),
        ("Workbook layout", WORKBOOK_LAYOUT),
        ("Financial methodology", C.FINANCIAL_METHODOLOGY),
        ("Validation methodology", C.VALIDATION_METHODOLOGY),
        ("Data quality classification", DQ.DQ_VERSION),
        ("Reporting period: SBA FOIA AsOfDate", as_of.strftime("%m/%d/%Y")),
        *HR.info_rows(horz, disc, n_all, len(rows)),
        ("FOIA release folder", str(Path(folder).resolve())),
        ("Note on dates", "The SBA FOIA AsOfDate is independent of any FFIEC Call Report date; the two are not assumed equal."),
        ("Selection entered by analyst", inputs),
        ("Selection: BankName", bank_name),
        ("Selection: BankState", bank_state),
        ("Lender identity: FDIC certificate (BankFDICNumber)", selection["cert"] or "none published"),
        ("Underlying SBA lender IDs (LocationID) combined", f"{len(ext['location_ids'])}: {', '.join(ext['location_ids'][:50])}"
         + (" ..." if len(ext["location_ids"]) > 50 else "")),
        ("Lender identity: BankCity / BankStreet in FOIA", f"{city} / {street}"),
        ("Lender identity: resolution", RESOLUTION[selection["status"]]),
        ("Other lenders under the same BankName + BankState (excluded)",
         "; ".join(f"FDIC {x['cert'] or 'none'} / LocationID {x['location_id']} ({x['city']}, {x['records']:,} records)"
                   for x in selection["excluded"]) or "none"),
        ("Records excluded because they belong to another lender", ext["other_lender_records"]),
        ("Source AsOfDate", as_of.strftime("%m/%d/%Y")),
        ("Records for selection (all statuses)", ext["total_records"]),
        ("Excluded: blank LoanStatus", excluded.get("blank LoanStatus", 0)),
        ("Excluded: LoanStatus = CANCLD", excluded.get("LoanStatus = CANCLD", 0)),
        ("Excluded: blank FirstDisbursementDate", excluded.get("blank FirstDisbursementDate", 0)),
        ("Excluded: " + S.DATE_ORDER_REASON, excluded.get(S.DATE_ORDER_REASON, 0)),
        ("Eligible loans written to FOIA tab", len(rows)),
        ("Eligible GrossApproval (sum, ORIGINAL approval amounts)", lists["eligible_balance"]),
        ("Named sectors (NaicsDescription)", len(lists["sectors"])),
        ("N/A sector (blank NAICS): loans", na[1] if na else 0),
        ("N/A sector (blank NAICS): GrossApproval", na[2] if na else 0),
        ("Subprograms", len(lists["subprograms"])),
        ("Vintage years present (FirstDisbursementDate)", f"{lists['vintages'][0]}-{lists['vintages'][-1]}"),
        ("LoanStatus values among eligible loans", ", ".join(statuses)),
        ("Sector order", "Sum of GrossApproval descending; ties alphabetical; N/A last"),
        ("Population rule", "Exclude blank LoanStatus, LoanStatus = CANCLD, blank FirstDisbursementDate"),
        ("Amounts", "All dollar amounts are ORIGINAL approval amounts (GrossApproval, SBAGuaranteedApproval) or gross "
                    "charge-offs from SBA FOIA. 'Est. Orig. Bal. of loans Outstanding' is the original amount of loans "
                    "still active - not a current balance."),
        ("NOT AVAILABLE: securitization block (PerformanceSummary C:J)",
         "Requires the lender's loan tape (current unguaranteed balances, WALA, credit and SBSS scores); not in FOIA."),
        ("Benchmark (PerformanceSummary X:CE): status", "PRELIMINARY industry-matched SBA 7(a) benchmark, "
         "FalconBridge's SBA Orig_v2 method; subject to FalconBridge's methodology confirmation. See Benchmark_Notes."),
        ("Benchmark: source", f"Public SBA 7(a) FOIA, AsOfDate {as_of:%m/%d/%Y} (same release folder), "
         + (("FirstDisbursementDate on or after 1999-10-01, LoanStatus not CANCLD"
             + (f", FirstDisbursementDate {horz['start']} to {horz['end']} (analysis horizon)" if horz["filter"] else "")
             + ", the analysis loan segment and N/A option") if HZ.is_consolidated(horz) else
            (f"ApprovalFiscalYear >= {C.BENCHMARK_FIRST_FY}, LoanStatus not CANCLD, FirstDisbursementDate present"
             + (f", ApprovalDate {horz['start']} to {horz['end']} (analysis horizon)" if horz["filter"] else "")))
         + "; files read as published (FalconBridge's source-import errors are not reproduced)"),
        ("Benchmark: population (loans / original GrossApproval)", f"{btot[0]:,} / ${btot[1]:,.0f}"),
        ("Benchmark: lender's industries used for vintage rows and row 6", len(sector_labels)),
        ("Original loan balance threshold", f"${threshold:,}" + (" (default)" if default_t else
         f" (selected; default ${C.BENCHMARK_STANDARD_MIN:,})") + ": Standard / above = GrossApproval rounded to whole "
         "dollars greater than the threshold; Small / at or below = the rest. Same rule for the bank and the benchmark."),
        ("Threshold_Analysis sheet", "The bank's loans above / at or below the threshold ("
         + ("the selected period and its FY2000-onward part" if horz["filter"] else "full history and FY2000 onward")
         + "), with the PerformanceSummary K:W definitions and its own PASS/FAIL checks."),
        ("Benchmark: data sheets", "Hidden Combined_Vintage[_Standard|_Small|_Non-CRE|_CRE] and Combined_Sector[...] "
         "(layout of Orig_v2); PerformanceSummary X:CE keeps the template formulas, re-pointed from the external "
         "workbook to these sheets"),
        ("Benchmark: generator module", "bank_workbook_generator/benchmark.py"),
        ("LIQUID (%) and PURCH(NOT C/O) (%)", "Computed by the template from LoanStatus. " + (
            "This FOIA release publishes no LIQUID or PURCH(NOT C/O) statuses for these loans, so both columns show "
            "0% by construction - this is not evidence that no loans are in liquidation or purchased."
            if not {"LIQUID", "PURCH(NOT C/O)"} & set(statuses) else "These statuses are present in this release.")),
        ("Overview (hidden sheet)", "Kept as in the FinWise reference: fixed 2023-2025 quarters; its unguaranteed "
                                    "columns (FOIA!BA:BC) are not defined in the reference and show 0."),
        ("Years before the template's hidden-tab range (1991)",
         f"{early} - included in PerformanceSummary but not in the hidden tabs" if early else "none"),
        ("Removed FinWise-specific content", "Securitization block, FinWise's benchmark values (replaced by this "
                                             "release's benchmark), Sheet1 loan tape, "
                                             "ChargeOffsByVintage_Sec, Lookup O:P, external links, FinWise footnotes"),
        ("Validation", "See the Validation sheet: each key cell against a recomputation from the FOIA rows. Every check "
                       "is PASS or FAIL; a calculation error or a missing value is a FAIL, and PASS + FAIL = checks."),
        ("Data_Quality_Exceptions sheet", f"{DQ.DQ_VERSION}: date and classification exceptions of this release and "
         "lender, with published values and source line numbers. Disclosure only: no record is corrected or removed."),
        ("Template", str(C.TEMPLATE_PATH.name)),
        ("Template SHA-256", S.sha256(C.TEMPLATE_PATH)),
    ]
    log_file = Path(folder) / "correction_log.txt"
    if log_file.exists():
        info.append(("fix_foia.py correction log in release folder (SHA-256)", S.sha256(log_file)))
    for f in files:
        info.append((f"Source file SHA-256: {f.name}", S.sha256(f)))
    log("Preparing template copy (phase 1)...")
    phase = build_template_copy(out, lists, as_of, info, len(rows), log=log,
                                validation_checks=lambda ps, sm: build_checks(rows, as_of, ps, sm)
                                + benchmark_checks(ps, tabs, btot)
                                + HR.checks(horz, disc, len(rows), n_all, ps, len(sector_labels)), bench=bench)
    log("Writing FOIA rows (phase 2)...")
    stats = write_foia_sheet(out, rows, phase["helper_formulas"], as_of, log=log)
    if any(stats.values()):
        log(f"  notes: {stats}")
    log(f"Done in {time.time() - t0:.0f}s -> {out}")
    log("Open the file in Microsoft Excel; Excel calculates the Performance Summary and the Validation sheet on opening.")
    return out, {"extract": ext, "lists": lists, "phase": phase, "stats": stats, "as_of": as_of, "horizon": horz,
                 "rows": len(rows), "horizon_disclosure": disc}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--as-of", help="reporting period = SBA FOIA AsOfDate, YYYY-MM-DD (uses source_data/YYYYMMDD)")
    ap.add_argument("--foia-dir", type=Path, help="folder with the fix_foia.py output for one release (instead of --as-of)")
    ap.add_argument("--fdic-cert", help="FDIC certificate of the bank (BankFDICNumber)")
    ap.add_argument("--bank-name")
    ap.add_argument("--bank-state")
    ap.add_argument("--location-id", action="append", help="SBA LocationID to include (repeat for several)")
    ap.add_argument("--output-dir", type=Path)
    ap.add_argument("--overwrite", action="store_true", help="replace an existing workbook of the same name")
    ap.add_argument("--threshold", type=int, help=f"original loan balance threshold in whole dollars (default "
                                                   f"{C.BENCHMARK_STANDARD_MIN})")
    ap.add_argument("--horizon", choices=HZ.KINDS, default="full",
                    help="analysis horizon (ApprovalDate cohort; the web application's consolidated criteria select by "
                         "FirstDisbursementDate): full (default), 5y, 10y, 20y, fy2000 or custom")
    ap.add_argument("--horizon-start", help="custom horizon: first approval date, YYYY-MM-DD (inclusive)")
    ap.add_argument("--horizon-end", help="custom horizon: last approval date, YYYY-MM-DD (inclusive)")
    a = ap.parse_args()

    expected = date.fromisoformat(a.as_of) if a.as_of else None
    if a.foia_dir:
        folder = a.foia_dir
    elif expected:
        folder = C.SOURCE_DIR / f"{expected:%Y%m%d}"
        if not folder.is_dir():
            raise SystemExit(f"No FOIA release folder {folder}. Available: {', '.join(S.snapshots()) or 'none'}")
    elif a.fdic_cert or a.bank_name or a.bank_state:
        raise SystemExit("Give the reporting period with --as-of YYYY-MM-DD (or --foia-dir).")
    else:
        folder, expected = choose_period_interactively()
    try:
        directory, as_of_values = S.lender_directory(folder)
        S.snapshot_as_of(as_of_values, expected)
        if a.fdic_cert or a.bank_name or a.bank_state:
            sel = S.resolve_lender(directory, cert=a.fdic_cert, bank_name=a.bank_name, bank_state=a.bank_state,
                                   location_ids=a.location_id)
            inputs = "; ".join(f"{k}={v}" for k, v in (
                ("as-of", a.as_of), ("foia-dir", a.foia_dir), ("fdic-cert", a.fdic_cert), ("bank-name", a.bank_name),
                ("bank-state", a.bank_state), ("location-id", ",".join(a.location_id or [])),
                ("threshold", a.threshold), ("horizon", a.horizon if a.horizon != "full" else None),
                ("horizon-start", a.horizon_start), ("horizon-end", a.horizon_end)) if v)
        else:
            sel, inputs = choose_bank_interactively(directory), "interactive"
        generate(sel, folder, expected, a.output_dir, a.overwrite, inputs=inputs, threshold=a.threshold,
                 horizon={"kind": a.horizon, "start": a.horizon_start, "end": a.horizon_end})
    except (S.SourceError, S.LenderSelectionError) as e:
        raise SystemExit(f"\nNOT GENERATED.\n{e}")


if __name__ == "__main__":
    main()
