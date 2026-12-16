"""Industry-matched SBA 7(a) benchmark for PerformanceSummary X:CE - PRELIMINARY, pending FalconBridge confirmation.

Reproduces FalconBridge's 'SBA Orig_v2' method (acceptance/benchmark/BENCHMARK_METHODOLOGY.md) from correctly parsed
public FOIA files of the selected release:
  population   ApprovalFiscalYear >= 2000, LoanStatus <> CANCLD, FirstDisbursementDate present
  vintage      calendar year of FirstDisbursementDate
  groups       Standard: GrossApproval > threshold (default 350,000) / Small: the rest; CRE: TermInMonths > 120 / Non-CRE: the rest
  industry     NaicsDescription ("N/A" when blank)
  defaulted    ChargeOffDate present;  outstanding: no PaidInFullDate and no ChargeOffDate  (date-based, as in Orig_v2)
  amounts      GrossApproval and GrossChargeOffAmount, whole dollars (Orig_v2 loads them as Int64)
The results are written to hidden sheets laid out like the Orig_v2 Combined_* sheets (key in column G, values in
H..AC), so the template's own INDEX/MATCH formulas work unchanged once the external-link prefix '[2]' is removed.
Sector sheets: every SBA industry, all vintages (identical for every lender of a release). Vintage sheets: only
loans in the selected lender's industries (FalconBridge's industry-matched method; Orig_v2 Sector_Flag_All = "In").
"""
import json
import os
import sys
import time
import uuid
from array import array
from collections import defaultdict
from pathlib import Path

from openpyxl.styles import Font

import config as C
from source_data import DATE_ORDER_REASON, _files_signature, _reader, event_before_disbursement, parse_date, source_files

GROUPS = [("", None), ("_Standard", (0, "Standard")), ("_Small", (0, "Small")),
          ("_Non-CRE", (1, "Non-CRE")), ("_CRE", (1, "CRE"))]
# Combined_* columns written (Orig_v2 letters); AC is a formula as in Orig_v2
COLS = [("H", "Loan Count (orig.)"), ("I", "Est Outstanding: loan count (no PaidInFullDate, no ChargeOffDate)"),
        ("K", "ChargeOff Loan Count (ChargeOffDate present)"), ("N", "Total GrossApp (original $)"),
        ("O", "Est Outstanding: GrossApp of those loans (ORIGINAL $, not a balance)"),
        ("Q", "Total GrossApp of ChargeOff Loans"), ("T", "Total ChargeOff Amt (GrossChargeOffAmount)"),
        ("W", "Total GrossApp of PIF Loans"), ("Z", "PURCH(NOT C/O): GrossApp of outstanding loans"),
        ("AA", "LIQUID: GrossApp of outstanding loans")]
METRICS = [c for c, _ in COLS]
CACHE_VERSION = 3          # 2: Date exceptions key for loans disbursed after the AsOfDate (F4); 3: F-006
DX = "Date exceptions"


def _num(s):
    s = s.strip()
    return float(s) if s else None


def above(gross, threshold):
    """Size classification shared by the benchmark and the bank's threshold groups: the loan's GrossApproval rounded
    to whole dollars (Python round, as Orig_v2 loads amounts as Int64) is greater than the threshold."""
    return round(gross or 0) > threshold


def term_months(v):
    """TermInMonths as a number: blank, missing or unreadable -> 0 (Non-CRE), as the benchmark has always read it."""
    if isinstance(v, str):
        v = v.strip()
        if not v:
            return 0
        try:
            v = float(v)
        except ValueError:
            return 0
    return v or 0


def is_cre(term, months=C.BENCHMARK_CRE_MIN_TERM):
    """CRE / Non-CRE classification shared by the SBA benchmark and the bank (Stream D): CRE when TermInMonths is
    greater than `months` (FalconBridge's Orig_v2 TermFlag "GT 10 Yrs" at 120); Non-CRE otherwise, including a term of
    exactly `months`, a term of 0 and a blank term. A term proxy, not collateral data. `months` must be one of
    C.CRE_TERM_CHOICES (120 or 180)."""
    if months not in C.CRE_TERM_CHOICES:
        raise ValueError(f"CRE term threshold {months!r} is not supported (120 or 180 months only)")
    return term_months(term) > months


def cre_years(months):
    """120 -> '10', 180 -> '15' (labels: 'CRE (term > 15 yrs)')."""
    return f"{months / 12:g}"


def threshold_label(threshold):
    """Short label used in headings: 350000 -> '350K', 1000000 -> '1M', 1500000 -> '1.5M', 337550 -> '$337,550'."""
    t = int(threshold)
    if t >= 1_000_000 and t % 100_000 == 0:
        return f"{t / 1_000_000:g}M"
    if t % 1000 == 0:
        return f"{t // 1000:,}K"
    return f"${t:,}"


_POPULATIONS = {}
# Release-level disk copy of population() (Workstream B, 2026-12-01). A generation job runs in a fresh process, so the
# in-memory copy above never helps it; without this every job under a horizon or a non-default threshold re-reads
# about 630 MB of CSV. Format: one JSON header line, then the raw bytes of each array (no pickle). Valid only for the
# same release folder, the same source files (name, size, mtime), POP_CACHE_VERSION, byte order and item sizes;
# otherwise ignored and rebuilt. Written to a unique temporary file and renamed atomically, so a reader sees a
# complete old or complete new file, never a partial one; concurrent writers produce identical content.
POP_CACHE_VERSION = 2      # 2: F-006 date-order exclusion
POP_CACHE_KEEP = 4                    # newest release population files kept (about 40 MB each); older ones removed
POP_ARRAYS = ("ind", "year", "gross", "co", "flags", "appr")


def _pop_cache_path(folder):
    return C.CACHE_DIR / f"benchmark_population_{Path(folder).name}.bin"


def _pop_meta_ok(meta, sig):
    return (meta.get("version") == POP_CACHE_VERSION and meta.get("signature") == sig
            and meta.get("byteorder") == sys.byteorder
            and all(array(tc).itemsize == size for _, tc, size, _ in meta.get("arrays", [])))


def load_population_cache(folder, sig):
    """The cached population of this release, or None when absent, stale, truncated or unreadable."""
    path = _pop_cache_path(folder)
    try:
        with open(path, "rb") as f:
            meta = json.loads(f.readline())
            if not _pop_meta_ok(meta, sig):
                return None
            pop = dict(meta["fields"])
            for name, tc, _, nbytes in meta["arrays"]:
                a = array(tc)
                raw = f.read(nbytes)
                if len(raw) != nbytes:
                    return None
                a.frombytes(raw)
                pop[name] = a
            if f.read(1):                                  # trailing bytes: not the file this header describes
                return None
        return pop
    except (OSError, ValueError, KeyError, TypeError):
        return None


def store_population_cache(folder, pop):
    """Atomic write of the population cache, then removal of older release files beyond POP_CACHE_KEEP and of
    temporary files left by interrupted writes. Any failure leaves generation unaffected (the cache is optional)."""
    path = _pop_cache_path(folder)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        arrays = [(n, pop[n].typecode, pop[n].itemsize, len(pop[n]) * pop[n].itemsize) for n in POP_ARRAYS]
        meta = {"version": POP_CACHE_VERSION, "signature": pop["signature"], "byteorder": sys.byteorder,
                "arrays": arrays, "fields": {k: v for k, v in pop.items() if k not in POP_ARRAYS}}
        with open(tmp, "wb") as f:
            f.write(json.dumps(meta).encode("utf-8") + b"\n")
            for n in POP_ARRAYS:
                f.write(pop[n].tobytes())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return
    prune_population_cache(keep=path)


def prune_population_cache(keep=None):
    try:
        files = sorted(C.CACHE_DIR.glob("benchmark_population_*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
        others = [f for f in files if f != keep]           # `keep` (the file just written) always counts as one
        for old in others[max(0, POP_CACHE_KEEP - (len(others) < len(files))):]:
            old.unlink()
        for t in C.CACHE_DIR.glob("benchmark_population_*.tmp"):
            if time.time() - t.stat().st_mtime > 3600:     # an interrupted write; never a file being written now
                t.unlink()
    except OSError:
        pass


def population(folder, progress=print):
    """The benchmark population of one release as compact arrays (one entry per loan, in file order), with the
    population counts. Kept in memory per process; about 32 MB for the 2026-06-30 release."""
    files = source_files(folder)
    sig = [str(Path(folder).resolve())] + _files_signature(files)
    key = json.dumps(sig)
    if key in _POPULATIONS:
        return _POPULATIONS[key]
    cached = load_population_cache(folder, sig)
    if cached is not None:
        _POPULATIONS[key] = cached
        return cached
    progress("Reading the SBA benchmark population from the historical files (first use per release)...")
    pop = {"signature": sig, "files": [p.name for p in files], "industries": [], "ind": array("i"),
           "year": array("h"), "gross": array("q"), "co": array("q"), "flags": array("b"),
           "appr": array("i")}                       # Step 4: ApprovalDate ordinal (0 = missing / unreadable)
    ind_ix = {}
    counts, as_of = defaultdict(int), defaultdict(int)
    late, late_appr = [], []
    for path in files:
        f, rd, h = _reader(path)
        ix = {k: h.index(k) for k in ("ApprovalFiscalYear", "ApprovalDate", "LoanStatus", "FirstDisbursementDate", "GrossApproval",
                                      "GrossChargeOffAmount", "TermInMonths", "NaicsDescription", "PaidInFullDate",
                                      "ChargeOffDate", "BankName", "BorrName", "AsOfDate")}
        with f:
            for r in rd:
                counts["records"] += 1
                fy = _num(r[ix["ApprovalFiscalYear"]])
                if fy is None or fy < C.BENCHMARK_FIRST_FY:
                    counts["excluded: ApprovalFiscalYear before benchmark start"] += 1
                    continue
                status = r[ix["LoanStatus"]].strip()
                fd = parse_date(r[ix["FirstDisbursementDate"]]) if r[ix["FirstDisbursementDate"]].strip() else None
                if status == C.CANCELLED_STATUS:
                    counts["excluded: LoanStatus = CANCLD"] += 1
                    continue
                if fd is None:
                    counts["excluded: no FirstDisbursementDate"] += 1
                    continue
                if event_before_disbursement(r[ix["FirstDisbursementDate"]], r[ix["PaidInFullDate"]],
                                             r[ix["ChargeOffDate"]]):     # F-006 (client decision 15 December 2026)
                    counts["excluded: " + DATE_ORDER_REASON] += 1
                    continue
                g = round(_num(r[ix["GrossApproval"]]) or 0)
                co_amt = round(_num(r[ix["GrossChargeOffAmount"]]) or 0)
                term = _num(r[ix["TermInMonths"]]) or 0
                desc = r[ix["NaicsDescription"]] or C.NA_SECTOR
                chg, pif = bool(r[ix["ChargeOffDate"]].strip()), bool(r[ix["PaidInFullDate"]].strip())
                aod = r[ix["AsOfDate"]].strip()
                after = bool(aod) and fd > parse_date(aod)                 # F4: disbursed after the AsOfDate
                if desc not in ind_ix:
                    ind_ix[desc] = len(pop["industries"])
                    pop["industries"].append(desc)
                pop["ind"].append(ind_ix[desc])
                try:
                    ad = r[ix["ApprovalDate"]].strip()
                    pop["appr"].append(parse_date(ad).toordinal() if ad else 0)
                except (ValueError, TypeError, IndexError):
                    pop["appr"].append(0)
                if not pop["appr"][-1]:                     # H1: never placed in a date-filtered window
                    counts["benchmark loans without a readable ApprovalDate"] += 1
                    counts["original amount of benchmark loans without a readable ApprovalDate"] += g
                pop["year"].append(fd.year)
                pop["gross"].append(g)
                pop["co"].append(co_amt)
                pop["flags"].append(is_cre(term) | chg << 1 | pif << 2
                                    | (status == "PURCH(NOT C/O)") << 3 | (status == "LIQUID") << 4 | after << 5)
                counts["loans in benchmark population"] += 1
                as_of[r[ix["AsOfDate"]].strip()] += 1
                if status == "CHGOFF" and not chg:
                    counts["definition gap: LoanStatus CHGOFF without ChargeOffDate (benchmark: outstanding)"] += 1
                if status != "CHGOFF" and chg:
                    counts[f"definition gap: ChargeOffDate with LoanStatus {status or 'blank'} (benchmark: defaulted)"] += 1
                if status == "EXEMPT" and pif:
                    counts["definition gap: LoanStatus EXEMPT with PaidInFullDate (benchmark: not outstanding)"] += 1
                if status == "P I F" and not pif:
                    counts["definition gap: LoanStatus P I F without PaidInFullDate (benchmark: outstanding)"] += 1
                if after:
                    late.append(f"{r[ix['BorrName']].strip()} ({r[ix['BankName']]}; FirstDisbursementDate {fd}; "
                                f"{desc}; ${g:,})")
                    late_appr.append(pop["appr"][-1])
    pop.update(counts=dict(counts), as_of_values=sorted(as_of), late_vintage_loans=late, late_vintage_appr=late_appr)
    _POPULATIONS[key] = pop
    store_population_cache(folder, pop)
    return pop


def group(pop, threshold, window=None):
    """Grouped benchmark rows [desc, year, size, cre, *metrics] at a threshold, in the order of first occurrence (the
    order aggregate() has always produced). Standard: above(GrossApproval, threshold); Small: the rest.
    window = (first, last) ApprovalDate ordinals of an analysis horizon (Step 4), or None for every loan."""
    agg = defaultdict(lambda: [0] * len(METRICS))
    names = pop["industries"]
    lo, hi = window if window else (None, None)
    for i, y, g, co_amt, fl, ad in zip(pop["ind"], pop["year"], pop["gross"], pop["co"], pop["flags"], pop["appr"]):
        if window and not (lo <= ad <= hi):
            continue
        chg, pif = bool(fl & 2), bool(fl & 4)
        v = agg[(names[i], DX if fl & 32 else y, "Standard" if g > threshold else "Small", "CRE" if fl & 1 else "Non-CRE")]
        v[0] += 1; v[2] += chg; v[3] += g; v[5] += g if chg else 0; v[6] += co_amt; v[7] += g if pif else 0
        if not chg and not pif:
            v[1] += 1; v[4] += g
            v[8] += g if fl & 8 else 0
            v[9] += g if fl & 16 else 0
    return [list(k) + v for k, v in agg.items()]


def _grouped(pop, sig, t, window):
    """The grouped benchmark data of a population at a threshold and window (the content of the aggregate cache)."""
    return {"version": CACHE_VERSION, "signature": sig, "files": pop["files"], "counts": pop["counts"],
            "as_of_values": pop["as_of_values"],
            "late_vintage_loans": pop["late_vintage_loans"] if not window else   # Step 6: only those in the window
            [t_ for t_, a in zip(pop["late_vintage_loans"], pop["late_vintage_appr"]) if window[0] <= a <= window[1]],
            "rows": group(pop, t, window), "window": list(window) if window else None,
            "missing_approval_dates": pop["counts"].get("benchmark loans without a readable ApprovalDate", 0),
            "missing_approval_orig": pop["counts"].get("original amount of benchmark loans without a readable ApprovalDate", 0)}


def aggregate(folder, progress=print, threshold=None, window=None):
    """Grouped benchmark population of one release at a threshold (default C.BENCHMARK_STANDARD_MIN).
    The default threshold is cached in output/.cache exactly as before; other thresholds are grouped in memory."""
    t = C.BENCHMARK_STANDARD_MIN if threshold is None else int(threshold)
    files = source_files(folder)
    sig = [str(Path(folder).resolve())] + _files_signature(files)
    cache = C.CACHE_DIR / f"benchmark_{Path(folder).name}.json"
    default = t == C.BENCHMARK_STANDARD_MIN and window is None
    if default and cache.exists():
        data = json.loads(cache.read_text())
        if data.get("signature") == sig and data.get("version") == CACHE_VERSION:
            data["threshold"] = t
            return data
    if default:
        progress("Building SBA benchmark population from the historical files (first run per release, ~1 minute)...")
    pop = population(folder, progress)
    data = _grouped(pop, sig, t, window)
    if default:
        C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data))
    data["threshold"] = t
    return data


# ---------------------------------------------------------------- Stream D: CRE term threshold other than 120
# The population cache stores only the 120-month CRE bit (flags bit 0), and its file and format never change. A
# threshold of 180 months needs each loan's term band, kept in a SEPARATE file read or built only when a 180-month
# split is requested (pending-methodology flag on): one byte per benchmark loan, in population order -
# 0 = term <= 120 (or 0 / blank), 1 = 120 < term <= 180, 2 = term > 180. Alignment with the population is proven
# on every build and load: same length, and band >= 1 exactly where the cached 120-month bit is set.
TERMBAND_VERSION = 2       # 2: F-006 date-order exclusion
TERMBAND_KEEP = 4
_TERMBANDS = {}


def _termband_path(folder):
    return C.CACHE_DIR / f"benchmark_termband_{Path(folder).name}.bin"


def _band(term):
    return 2 if is_cre(term, 180) else 1 if is_cre(term, 120) else 0


def _check_bands(band, pop):
    if len(band) != len(pop["flags"]) or any((b >= 1) != bool(f & 1) for b, f in zip(band, pop["flags"])):
        raise RuntimeError("Benchmark term bands do not align with the benchmark population (CRE bit at 120 months)")


def term_bands(folder, progress=print):
    """Term band of every benchmark loan of a release (array('b'), population order); see above."""
    pop = population(folder, progress)
    key = json.dumps(pop["signature"])
    if key in _TERMBANDS:
        return _TERMBANDS[key]
    path = _termband_path(folder)
    band = None
    try:
        with open(path, "rb") as f:
            meta = json.loads(f.readline())
            if meta.get("version") == TERMBAND_VERSION and meta.get("signature") == pop["signature"]:
                band = array("b")
                band.frombytes(f.read())
                _check_bands(band, pop)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        band = None
    if band is None:
        progress("Reading SBA loan terms for the 180-month CRE split (first use per release)...")
        band = array("b")
        for path_ in source_files(folder):
            f, rd, h = _reader(path_)
            ix = {k: h.index(k) for k in ("ApprovalFiscalYear", "LoanStatus", "FirstDisbursementDate", "TermInMonths",
                                          "PaidInFullDate", "ChargeOffDate")}
            with f:
                for r in rd:                          # the population's inclusion rules, in the same order
                    fy = _num(r[ix["ApprovalFiscalYear"]])
                    if fy is None or fy < C.BENCHMARK_FIRST_FY:
                        continue
                    fd = parse_date(r[ix["FirstDisbursementDate"]]) if r[ix["FirstDisbursementDate"]].strip() else None
                    if r[ix["LoanStatus"]].strip() == C.CANCELLED_STATUS or fd is None:
                        continue
                    if event_before_disbursement(r[ix["FirstDisbursementDate"]], r[ix["PaidInFullDate"]],
                                                 r[ix["ChargeOffDate"]]):
                        continue
                    band.append(_band(_num(r[ix["TermInMonths"]]) or 0))
        _check_bands(band, pop)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        try:
            C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as f:
                f.write(json.dumps({"version": TERMBAND_VERSION, "signature": pop["signature"],
                                    "loans": len(band)}).encode("utf-8") + b"\n")
                f.write(band.tobytes())
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            files = sorted(C.CACHE_DIR.glob("benchmark_termband_*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in [p for p in files if p != path][TERMBAND_KEEP - 1:]:
                old.unlink()
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
    _TERMBANDS[key] = band
    return band


def with_cre_term(pop, folder, months, progress=print):
    """The population with flags bit 0 = is_cre(term, months). 120: the population itself (unchanged)."""
    if months == C.BENCHMARK_CRE_MIN_TERM:
        return pop
    if months not in C.CRE_TERM_CHOICES:
        raise ValueError(f"CRE term threshold {months!r} is not supported (120 or 180 months only)")
    band = term_bands(folder, progress)
    lim = 2 if months == 180 else 1
    flags = array("b", ((f & ~1) | (b >= lim) for f, b in zip(pop["flags"], band)))
    return dict(pop, flags=flags)


def aggregate_cre(folder, progress=print, threshold=None, window=None, months=C.BENCHMARK_CRE_MIN_TERM):
    """aggregate() with the Non-CRE / CRE groups at a CRE term threshold of `months`. 120: exactly aggregate(),
    caches included. 180: grouped in memory from the population and the term-band file; no aggregate cache is read
    or written (the existing benchmark caches are never touched)."""
    if months == C.BENCHMARK_CRE_MIN_TERM:
        return aggregate(folder, progress, threshold, window)
    t = C.BENCHMARK_STANDARD_MIN if threshold is None else int(threshold)
    pop = population(folder, progress)
    data = _grouped(with_cre_term(pop, folder, months, progress), pop["signature"], t, window)
    data["threshold"] = t
    data["cre_term_months"] = months
    return data


def tables(data, sector_labels, last_year=None):
    """Combined_* tables for one lender: {suffix: {"vintage": {year: metrics}, "sector": {label: metrics}}}.
    Text matching is case-insensitive, as in Excel's SUMIFS / COUNTIF / MATCH."""
    lender = {s.casefold() for s in sector_labels}
    out = {sfx: {"vintage": defaultdict(lambda: [0] * len(METRICS)), "sector": defaultdict(lambda: [0] * len(METRICS))}
           for sfx, _ in GROUPS}
    display, years = {}, set()
    for row in data["rows"]:
        desc, year, size, cre, vals = row[0], row[1], row[2], row[3], row[4:]
        k = desc.casefold()
        display.setdefault(k, desc)
        if year != DX:
            years.add(year)
        for sfx, flt in GROUPS:
            if flt and (size, cre)[flt[0]] != flt[1]:
                continue
            targets = [out[sfx]["sector"][k]] + ([out[sfx]["vintage"][year]] if k in lender else [])
            for t in targets:
                for i, x in enumerate(vals):
                    t[i] += x
    for s in sector_labels:                    # the lender's own labels are shown as written in its FOIA rows
        display[s.casefold()] = s
    # every template vintage row needs its key (INDEX/MATCH): run to the reporting year even when a date-filtered
    # window has no SBA loan disbursed in the latest years (Step 6); Full history always has them, so it is unchanged
    span = range(min(min(years), C.BENCHMARK_FIRST_VINTAGE),
                 max(max(years), last_year or C.TEMPLATE_HIDDEN_TAB_LAST_YEAR) + 1)
    res = {}
    for sfx, _ in GROUPS:
        sec = out[sfx]["sector"]
        keys = sorted(set(sec) | lender, key=lambda k: display[k].casefold())
        res[sfx] = {"vintage": {y: list(out[sfx]["vintage"].get(y, [0] * len(METRICS))) for y in list(span) + [DX]},
                    "sector": {display[k]: list(sec.get(k, [0] * len(METRICS))) for k in keys}}
    return res


def totals(data):
    rows = data["rows"]
    return sum(r[4] for r in rows), sum(r[7] for r in rows)       # loan count, original GrossApproval


def write_sheets(wb, tabs, as_of, lender_label):
    """Ten hidden sheets named and laid out like Orig_v2's Combined_* sheets."""
    made = []
    for kind, key_label in (("Vintage", "Vintage (year of FirstDisbursementDate)"), ("Sector", "NAICSDescription")):
        for sfx, _ in GROUPS:
            name = f"Combined_{kind}{sfx}"
            ws = wb.create_sheet(name)
            ws.sheet_state = "hidden"
            ws["A1"] = (f"PRELIMINARY industry-matched SBA 7(a) benchmark - public SBA FOIA as of {as_of:%m/%d/%Y}, "
                        f"FY{C.BENCHMARK_FIRST_FY} onward. Group: {sfx.strip('_') or 'All SBA 7(a)'}. " +
                        (f"Only loans in the industries of {lender_label} (FalconBridge industry-matched method)."
                         if kind == "Vintage" else "Every SBA industry, all vintages (same for every lender)."))
            ws["A1"].font = Font(bold=True)
            ws["A2"] = "Generated by bank_workbook_generator/benchmark.py; layout of FalconBridge's SBA Orig_v2 Combined_* sheets."
            ws["G3"] = key_label
            for col, head in COLS:
                ws[f"{col}3"] = head
            ws["AC3"] = "% Defaulted (Q/N)"
            rows = tabs[sfx][kind.lower()]
            for i, (k, vals) in enumerate(rows.items(), start=4):
                if kind == "Sector" and isinstance(k, str) and k.startswith("="):
                    ws.cell(i, 7).value = k
                    ws.cell(i, 7).data_type = "s"
                else:
                    ws[f"G{i}"] = k
                for (col, _), v in zip(COLS, vals):
                    ws[f"{col}{i}"] = v
                ws[f"AC{i}"] = f'=IFERROR(Q{i}/N{i},"na")'
            for col, w in (("A", 4), ("G", 48)):
                ws.column_dimensions[col].width = w
            made.append(name)
    return made


GROUP_NAMES = {"_Standard": "Standard", "_Small": "Small", "_Non-CRE": "Non-CRE", "_CRE": "CRE", "": "All SBA 7(a)"}


def empty_sector_groups(tabs, sector_labels):
    """Lender industries with no SBA loans in a group (their ratio cells are guarded and show n/a)."""
    return [(GROUP_NAMES[sfx], s) for sfx, _ in GROUPS for s in sector_labels if tabs[sfx]["sector"][s][0] == 0]


def empty_vintage_groups(tabs, years):
    """Vintage rows (template benchmark rows 1999-2026) with no SBA loans in a group."""
    return [(GROUP_NAMES[sfx], y) for sfx, _ in GROUPS for y in years if tabs[sfx]["vintage"].get(y, [0])[0] == 0]


def notes_rows(data, as_of, folder, sector_labels, flags, tabs):
    """Content of the Benchmark_Notes sheet: [(kind, label, text, detail)]."""
    cnt = data["counts"]
    t = data.get("threshold", C.BENCHMARK_STANDARD_MIN)
    default = t == C.BENCHMARK_STANDARD_MIN
    n, g = totals(data)
    gaps = {k.split(": ", 1)[1]: v for k, v in cnt.items() if k.startswith("definition gap")}
    excl = {k.split(": ", 1)[1]: v for k, v in cnt.items() if k.startswith("excluded")}
    na = C.NA_SECTOR in sector_labels
    rows = [
        ("head", "Status", None, None),
        ("row", "Status", "PRELIMINARY - subject to FalconBridge's confirmation of the benchmark methodology.", ""),
        ("row", "What this benchmark is",
         "An INDUSTRY-MATCHED SBA 7(a) benchmark. Vintage rows and the totals (rows 6 and 60) cover SBA loans in this "
         "lender's industries only; each sector row covers every SBA loan in that industry (identical for every lender "
         "of the same release). It is not a benchmark of all SBA 7(a) loans, although the template titles read "
         "'All SBA 7(a)'.", ""),
        ("row", "Method", "FalconBridge's existing method, recovered from its 'SBA Orig_v2' workbook (Power Query steps, "
         "Combined_* sheets) and the FinWise and US Metro reference workbooks, which it reproduces exactly. Template "
         "formulas in X:CE are unchanged except that they read the hidden Combined_* sheets of this workbook instead of "
         "the external Orig_v2 file.", "acceptance/benchmark/BENCHMARK_METHODOLOGY.md"),
        ("row", "Source data", f"Public SBA 7(a) FOIA, AsOfDate {as_of:%m/%d/%Y} (every benchmark loan carries this "
         f"AsOfDate), as processed by fix_foia.py; folder {Path(folder).resolve()}", ", ".join(data["files"])),
        ("row", "Population", (data.get("population_rule") or f"ApprovalFiscalYear >= {C.BENCHMARK_FIRST_FY}; LoanStatus "
         "not CANCLD; FirstDisbursementDate present") + ". Vintage = calendar year of FirstDisbursementDate.",
         f"{n:,} loans, original GrossApproval ${g:,.0f}. Excluded: " + "; ".join(f"{k} {v:,}" for k, v in excl.items())),
        ("row", "Groups", f"Standard: GrossApproval > ${t:,}; Small: the rest. CRE: TermInMonths > "
         f"{C.BENCHMARK_CRE_MIN_TERM} (a term proxy, not collateral data); Non-CRE: the rest.", "" if default else
         f"Original loan balance threshold selected for this workbook: ${t:,} (default ${C.BENCHMARK_STANDARD_MIN:,}). "
         "GrossApproval is rounded to whole dollars before the comparison, for the benchmark and for the bank's "
         "threshold groups (Threshold_Analysis sheet) alike."),
        ("row", "Lender's industry list", f"{len(sector_labels)} industries = this workbook's sector rows (the "
         "NaicsDescription of the lender's eligible loans).",
         "Includes N/A (blank NAICS code). The FalconBridge reference workbooks contain no N/A row, so including it in "
         "the industry-matched population is unconfirmed." if na else ""),
        ("row", "Amounts", "ORIGINAL approval amounts (GrossApproval) and gross charge-offs, whole dollars per loan as "
         "loaded by Orig_v2. 'Est. Orig. Bal. of loans Outstanding' is the original amount of loans with no paid-in-full "
         "or charge-off date - not a current balance. (Orig_v2 also computes an amortised estimate that "
         "PerformanceSummary does not use; it is not produced here.)", ""),
        ("head", "Definitions that differ from the lender columns K:W (kept provisionally, not harmonised)", None, None),
        ("row", "Defaulted", "Benchmark: ChargeOffDate present. Lender columns: LoanStatus CHGOFF (Lookup).", ""),
        ("row", "Outstanding", "Benchmark: no PaidInFullDate and no ChargeOffDate. Lender columns: LoanStatus EXEMPT.", ""),
        (("row", "Disbursement years", "Benchmark: first disbursed on or after 1999-10-01 (FY2000 onward), within the "
          "analysis horizon. Lender columns: the lender's loans selected by the same criteria (see Population).", "")
         if data.get("population_rule") else
         ("row", "Approval years", f"Benchmark: FY{C.BENCHMARK_FIRST_FY} onward. Lender columns: all approval years "
          "in the release.", "")),
        ("row", "Loans where the definitions disagree (whole benchmark population)",
         "; ".join(f"{k}: {v:,}" for k, v in gaps.items()) or "none", ""),
        ("head", "Cells flagged for analyst review (template formulas kept unchanged; not validated economic measures)",
         None, None),
    ]
    rows += [("row", issue, cells, why) for issue, cells, why in flags]
    empty = empty_sector_groups(tabs, sector_labels)
    empty_v = empty_vintage_groups(tabs, range(C.BENCHMARK_FIRST_VINTAGE, C.TEMPLATE_HIDDEN_TAB_LAST_YEAR + 1))
    if empty or empty_v:
        rows.append(("row", "4. Groups with no SBA loans (shown as n/a)",
                     "; ".join([f"{s} - {g}" for g, s in empty] + [f"vintage {y} - {g}" for g, y in empty_v]),
                     "These industries or vintages have no SBA loans in the group, so their averages and percentages "
                     "have no denominator. Their ratio cells (and any total whose denominator is zero) show n/a instead "
                     "of #DIV/0!; every other formula is unchanged. Totals are unaffected (an empty row carries zero "
                     "weight)."))
    else:
        rows.append(("row", "4. Industries with no SBA loans in a group (#DIV/0!)", "none", ""))
    rows += [
        ("row", "LIQUID (%) and PURCH(NOT C/O) (%)", "0% in every group because this FOIA release publishes no LIQUID "
         "or PURCH(NOT C/O) loan status - not evidence that no loans are in liquidation or purchased.", ""),
        ("head", "Differences from FalconBridge's historical benchmark values", None, None),
        ("row", "Source-import errors not reproduced", "FalconBridge's Power Query import (Csv.Document, "
         "QuoteStyle.None) split records at line breaks inside text fields: 2 loans dropped, 1 charge-off and 1 "
         "paid-in-full status lost, and 1 loan (disbursement date 2028) absent. This workbook uses the files as "
         "published, so benchmark figures can differ slightly from FalconBridge's (largest at 2026-06-30: +0.58 "
         "percentage points, Standard % Loss Severity, 2022 vintage)." if default else
         "published. FalconBridge's own benchmark values exist only for the $350,000 grouping, so the Standard and "
         f"Small groups at ${t:,} are not reconciled to FalconBridge reference values; they are verified by an "
         "independent recomputation from the FOIA files.", "acceptance/benchmark/BENCHMARK_RECONCILIATION.md"
         if default else "acceptance/threshold/"),
        ("row", "Period labels", f"All five groups are labelled from this release's AsOfDate ({as_of:%m/%Y}). The "
         "FalconBridge references label three groups 'as of 3/2026' although their values reproduce exactly from "
         "6/2026 data.", ""),
        ("row", "Loans disbursed after the reporting date (Date exceptions row)",
         "; ".join(data["late_vintage_loans"]) or "none",
         "Published dates kept; included in sector rows and row 6, and in the vintage block's Date exceptions row "
         "(not in a year row)." if data["late_vintage_loans"] else ""),
    ]
    return rows
