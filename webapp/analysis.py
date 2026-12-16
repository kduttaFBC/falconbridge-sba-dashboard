"""Dashboard data for one analysis (period, lender, threshold). No financial logic lives here: every figure comes from
the generator's own modules - validation.Group through threshold_analysis.compute for the bank, and benchmark.aggregate /
benchmark.tables / threshold_analysis.benchmark_view for the SBA benchmark - i.e. the same calculations as the
workbook generated for the same criteria. This module only selects and arranges the values for display."""
import gc
import json
import threading
import time
import weakref
from datetime import date
from collections import OrderedDict

import logging

from . import benchmark_analysis as BA
from . import generator_bridge as GB
from . import methodology as M
from . import naics_exclusion as NX
from . import settings
from . import eligibility as EL
from . import insights as IN
from . import lending_activity as LA
from . import loan_age_exact as EX
from . import prepayment as PP
from . import population as POP
from . import sba_sources as SS
from . import source_notes as SN
from . import static_pool as SP

B, TA, C, S, DQ, HZ = GB.B, GB.TA, GB.GC, GB.S, GB.DQ, GB.HZ
_lock = threading.Lock()
_bank_cache, _bench_cache, _result_cache = OrderedDict(), OrderedDict(), OrderedDict()
# Approved methodology (8 December 2026), live dashboards only. Both caches hold only what the approved sections ADD
# to a confirmed payload of _result_cache (no copy of the confirmed payload): Stream D's bank CRE / Non-CRE blocks
# (_apply_cre composes the page payload on each request with shallow copies) and the Stream C SBA static pool section.
_cre_cache = OrderedDict()
_bsp_cache = OrderedDict()
CRE_CACHE, BSP_CACHE = 8, 4
_exact_cache = OrderedDict()            # exact loan-age sections (lender + SBA selection), computed when the card opens
EXACT_CACHE = 2
_exact_gate = threading.Lock()          # one exact loan-age calculation at a time (bounded transient memory), outside _lock
log = logging.getLogger("fbx.analysis")
_dq_cache = {}
_status_map = None
CALC_VERSION = "dashboard-1.4 / " + GB.GENERATOR_VERSION   # 1.1: analysis horizon (Step 4); 1.2: disclosures (Step 5); 1.3: horizon-aware portfolio age wording, concise horizon line, Excel under a horizon (Step 6); 1.4: eligibility and population reconciliation section (disclosure only)


def _lru(cache, key, make, size):
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    value = make()
    cache[key] = value
    while len(cache) > size:
        cache.popitem(last=False)
    return value


def status_map():
    global _status_map
    if _status_map is None:
        _status_map = TA.status_map_from_template()
    return _status_map


_template_text = None


def template_text():
    """FalconBridge's own wording from the template (read-only): subprogram display labels (PerformanceSummary A->B,
    the four pairs the generator uses) and the Glossary rows."""
    global _template_text
    if _template_text is None:
        from openpyxl import load_workbook
        wb = load_workbook(C.TEMPLATE_PATH, read_only=True)
        labels = {}
        for a, b in wb[C.SH_SUMMARY].iter_rows(min_row=7, max_row=10, max_col=2, values_only=True):
            if a and b:
                labels[a] = b
        gloss = [tuple(r[1:4]) for r in wb[C.SH_GLOSSARY].iter_rows(min_row=1, max_col=4, values_only=True)]
        wb.close()
        _template_text = {"labels": labels, "glossary": gloss}
    return _template_text


def glossary(first_fy, as_of, bank_label, titles):
    """The Glossary as written in the generated workbook (generator's update_glossary wording), with the section
    headers that are formulas there resolved to their text."""
    quarter = f"Q{(as_of.month - 1) // 3 + 1} {as_of.year}"
    heads = {"=PerformanceSummary!K2": bank_label, "=PerformanceSummary!$AJ$2": titles[0],
             "=PerformanceSummary!$AV$2": titles[1]}
    out, section = [], "Industry exposure"
    for i, (b, c, d) in enumerate(template_text()["glossary"], start=1):
        if c == "Field Name":
            continue
        if i == 5:
            b = "Securitization (FalconBridge loan tape - not available from SBA FOIA data)"
        if i == 26:
            b = "All SBA 7(a) - PRELIMINARY industry-matched SBA benchmark"
        fix = lambda t: t.replace("FY2003", f"FY{first_fy}").replace("Q2 2026", quarter) if isinstance(t, str) else t
        b, c, d = fix(b), fix(c), fix(d)
        if isinstance(b, str) and b in heads:
            b = heads[b]
        if b and c and d:                                  # first row of a section: header in B
            section = b
            out.append({"section": section, "field": c, "definition": d})
        elif c and d:                                      # continuation rows: field in C, definition in D
            out.append({"section": section, "field": c, "definition": d})
        elif b and c and i > 2:                            # general rows: field in B, definition in C
            out.append({"section": section, "field": b, "definition": c})
    return out


class LenderBusy(RuntimeError):
    """Another lender's records are still in use after BANK_WAIT_S: refused (retryable), never a second record set."""


class _Held(dict):
    """A lender's extracted records (ext / lists of bank_data): a plain dict the process can watch (weak reference), so
    it knows when no request holds them any more."""
    __slots__ = ("__weakref__",)


# Lender records (MASTER_EXECUTION_PLAN §9.11.1): Wells Fargo's are about 415 MiB, and freed heap is not returned to the
# OS. At most settings.BANK_CACHE lenders' records are alive in the web process: a request for another lender evicts the
# cached one, then WAITS until every request still using the evicted records has finished, and only then extracts (one
# extraction at a time). A wait that exceeds BANK_WAIT_S (a request holding records for that long) is refused with
# LenderBusy (logged, counted; the app answers 503 with Retry-After): never two lenders' records, never a deadlock.
_bank_cv = threading.Condition()          # guards _bank_cache, _bank_live, _bank_switching
_bank_extract = threading.Lock()          # one extraction at a time
_bank_live = {}                           # key -> (weakref ext, weakref lists) of every extraction not yet freed
_bank_switching = set()                   # keys being replaced: their live records are not cached again
BANK_WAIT_S = 120
bank_stats = {"extractions": 0, "reused_live": 0, "waits": 0, "wait_s": 0.0, "wait_timeouts": 0, "refused": 0}


def _released(_ref):
    with _bank_cv:
        _bank_cv.notify_all()


def _live_pair(key):
    w = _bank_live.get(key)
    pair = (w[0](), w[1]()) if w else (None, None)
    return pair if pair[0] is not None and pair[1] is not None else None


def _others_alive(key):
    for k in [k for k, w in _bank_live.items() if w[0]() is None and w[1]() is None]:
        del _bank_live[k]
    return [k for k in _bank_live if k != key]


def _bank_hit(key):
    """Under _bank_cv: the cached pair, or the still-referenced pair of an evicted lender (no second copy)."""
    if key in _bank_cache:
        _bank_cache.move_to_end(key)
        return _bank_cache[key]
    pair = _live_pair(key)
    if pair is not None:
        bank_stats["reused_live"] += 1
        if not _bank_switching and len(_bank_cache) < max(1, settings.BANK_CACHE):
            _bank_cache[key] = pair
    return pair


def bank_data(period, sel):
    key = (period, sel["bank_name"], sel["bank_state"], sel["cert"], tuple(sel["location_ids"]))
    with _bank_cv:
        hit = _bank_hit(key)
    if hit is not None:
        return hit
    with _bank_extract:
        with _bank_cv:
            hit = _bank_hit(key)
            if hit is not None:
                return hit
            keep = max(1, settings.BANK_CACHE)
            while len(_bank_cache) >= keep:
                _bank_switching.add(_bank_cache.popitem(last=False)[0])
        try:
            if _others_alive(key):
                gc.collect()                                   # records reachable only through reference cycles
            t0 = time.monotonic()
            with _bank_cv:
                if len(_others_alive(key)) >= keep:
                    bank_stats["waits"] += 1
                    while len(_others_alive(key)) >= keep:
                        left = BANK_WAIT_S - (time.monotonic() - t0)
                        if left <= 0:
                            bank_stats["wait_timeouts"] += 1
                            bank_stats["refused"] += 1
                            bank_stats["wait_s"] += time.monotonic() - t0
                            log.warning("lender records of %s still in use after %ss: request for %s refused (retryable)",
                                        [k[1] for k in _others_alive(key)], BANK_WAIT_S, key[1])
                            raise LenderBusy(f"The server is busy with another lender's loan records (memory protection). "
                                             f"Please retry {sel['bank_name']} in a minute.")
                        _bank_cv.wait(min(left, 5))
                    bank_stats["wait_s"] += time.monotonic() - t0
            pair = _bank_extract_pair(period, sel)
            with _bank_cv:
                bank_stats["extractions"] += 1
                _bank_live[key] = (weakref.ref(pair[0], _released), weakref.ref(pair[1], _released))
                _bank_cache[key] = pair
                return pair
        finally:
            with _bank_cv:
                _bank_switching.clear()


def _bank_extract_pair(period, sel):
    folder = GB.periods()[period]
    ext = S.extract_bank(sel["bank_name"], sel["bank_state"], folder, cert=sel["cert"] or None,
                         location_ids=sel["location_ids"], with_excluded=True)   # eligibility reconciliation
    ext["excluded_rows"] = EL.compact(ext["excluded_rows"], LA.loan_ref)          # web memory: needed fields only
    lists = S.build_lists(ext["rows"])
    unknown = sorted({r[C.F_LOAN_STATUS].strip() for r in ext["rows"]} - set(status_map()))
    if unknown:
        raise GB.SourceError(f"LoanStatus values {unknown} are not in the template's Lookup table.")
    return _Held(ext), _Held(lists)


def criteria(h, threshold, segment="total", include_na=False):
    """The analysis horizon h as the consolidated criteria (client approval 2026-12-14, MASTER_EXECUTION_PLAN §9.12)
    when settings.CONSOLIDATED_CRITERIA is on; otherwise h itself (the earlier ApprovalDate horizon)."""
    if not settings.CONSOLIDATED_CRITERIA or h is None:
        return h
    return HZ.consolidate(h, threshold, segment or "total", include_na)


def sba_selection(period, h, floor=False):
    """(release table, selected indices, disclosure) of the SBA loans meeting the criteria h (population.py)."""
    t = POP.release_table(GB.periods()[period], progress=lambda *_: None)
    idx, dis = POP.select_criteria(t, h, floor=floor)
    return t, idx, dis


# One bounded LRU per kind (release R-2026-12-14 correction): with a single shared 3-entry cache, the per-lender "pp"
# grids of dashboards and audit downloads for other lenders evicted the release-wide "bench" / "bsp" sources, which were
# then rebuilt under _lock on the next request (cand8c / cand8r: LenderBusy 503s). Keys are unchanged - release period,
# kind, the complete criteria horizon (HZ.key: window, basis, segment, threshold, N/A) and, for "pp", the lender's
# industries - so an entry is only ever reused for exactly the same release and criteria. Measured retained sizes
# (UBB, Full history): bench 19.2 MiB, bsp 6.0 MiB, pp 6.2 MiB; worst case about 78 MiB in all.
_sba_cache = {"bench": OrderedDict(), "bsp": OrderedDict(), "pp": OrderedDict()}
# Lock order (release R-2026-12-14; cand9r livelock): AN._lock -> lender records (bank_data) and AN._lock -> _sba_lock;
# lender records -> _sba_lock. _sba_lock guards ONLY the SBA source caches and their builds (sba_source, and _bench_cache
# in bench_data / bench_cre_data); nothing taken while holding it waits for lender records or AN._lock (the builders use
# only the mapped release table's own lock). So a request holding a lender's records (audit download, By-industry year)
# never waits for AN._lock, whose holder may be waiting for those records.
_sba_lock = threading.Lock()
SBA_CACHE = {"bench": 2, "bsp": 2, "pp": 4}  # the release table itself is mapped


def sba_source(period, h, kind, industries=None):
    """One SBA source (bench / pp / bsp) for consolidated criteria h, from the release loan table (sba_sources.py).
    industries (pp only): the lender's industries - the prepayment benchmark sums only those, so only they are built.
    Bounded cache per kind; looked up and built under _sba_lock (callers need no other lock)."""
    def make():
        if kind == "bench":
            t, idx, _ = sba_selection(period, h, floor=True)
            return SS.bench_data(t, idx, h["threshold"], files=[p.name for p in S.source_files(GB.periods()[period])],
                                 window_note=[h["start"], h["end"]] if h["filter"] else None)
        if kind == "pp":
            t = POP.release_table(GB.periods()[period], progress=lambda *_: None)
            return SS.pp_release(t, POP.select_criteria(t, h, industries=industries)[0])
        t, idx, _ = sba_selection(period, h)
        return SS.bsp_grid(t, idx)
    key = (period, kind) + HZ.key(h) + ((tuple(industries),) if industries is not None else ())
    with _sba_lock:
        return _lru(_sba_cache[kind], key, make, SBA_CACHE[kind])


def bench_data(period, threshold, h=None):
    """Benchmark grouping at a threshold; with a filtering horizon, only SBA loans approved in its window (Step 4).
    Consolidated criteria: the SBA loans meeting them, from the release loan table (sba_sources.bench_data)."""
    if HZ.is_consolidated(h):
        return sba_source(period, h, "bench")
    folder = GB.periods()[period]
    window = HZ.ordinal_window(h) if h else None

    def make():                    # H1: loans without a readable ApprovalDate are outside every window (disclosed)
        return B.aggregate(folder, progress=lambda *_: None, threshold=threshold, window=window)
    with _sba_lock:
        return _lru(_bench_cache, (period, threshold) + (HZ.key(h) if window else ()), make, 3)


def bench_cre_data(period, threshold, h, months):
    """Stream D: benchmark grouping with the Non-CRE / CRE groups at a CRE term threshold of 180 months (in memory;
    benchmark.aggregate_cre). The 120-month grouping is bench_data() itself."""
    folder = GB.periods()[period]
    window = HZ.ordinal_window(h) if h else None

    def make():
        return B.aggregate_cre(folder, progress=lambda *_: None, threshold=threshold, window=window, months=months)
    with _sba_lock:
        return _lru(_bench_cache, (period, threshold, ("cre", months)) + (HZ.key(h) if window else ()), make, 3)


def horizon(period, kind="full", start=None, end=None):
    """The resolved analysis horizon of a release (reporting date = the release AsOfDate, never the system date)."""
    return HZ.resolve(kind, GB.period_date(period), start, end,
                      earliest=_date_or_none(dq_release(period).get("earliest_approval")))


def _date_or_none(t):
    from datetime import date
    return date.fromisoformat(t) if t else None


def parse_threshold(text):
    """Whole dollars, thousands separators and a leading $ allowed. Returns (value, error message)."""
    t = (text or "").strip().replace(",", "").replace("$", "").replace(" ", "")
    if t == "":
        return C.BENCHMARK_STANDARD_MIN, None
    if not t.isdigit():
        return None, "Enter the threshold as a whole-dollar amount, for example 350,000."
    v = int(t)
    if v > 100_000_000:
        return None, "Enter a threshold of $100,000,000 or less."
    return v, None


def _jsonable(m):
    return {k: (None if v == "" else v) for k, v in m.items()}


def cre_months(provisional=None):
    """Stream D: the CRE term threshold of the bank CRE / Non-CRE split (approved at 120 months, 8 December 2026), or
    None when it is not shown: kill switch (settings.APPROVED_METHODOLOGY off), or provisional=False (saved analyses,
    audit downloads, loan lists: they keep the confirmed payload)."""
    if provisional is False or not M.approved():
        return None
    if settings.CONSOLIDATED_CRITERIA and settings.CRE_TERM_MONTHS != settings.CRE_TERM_APPROVED:
        # §9.12: the unapproved 180-month exploratory grouping is built outside the shared criteria (ApprovalDate
        # window); under the consolidated criteria only the approved 120 months is used (owner, 2026-12-14).
        log.warning("FBX_CRE_TERM_MONTHS=%s ignored under the consolidated criteria: CRE uses the approved %s months",
                    settings.CRE_TERM_MONTHS, settings.CRE_TERM_APPROVED)
        return settings.CRE_TERM_APPROVED
    return settings.CRE_TERM_MONTHS


def exact_options(industries="", na=""):
    """(mode, include_na) of the exact loan-age SBA benchmark from the page's query values: industries 'matched'
    (default: the lender's industries in the analysis horizon) or 'all'; na '1' includes N/A and missing NAICS
    (default excluded, client decision 1). Anything else raises ValueError (never silently replaced)."""
    mode = (industries or "matched").strip()
    if mode not in EX.MODES:
        raise ValueError(f"Unknown benchmark industries '{mode}': choose matched or all.")
    if (na or "0") not in ("0", "1"):
        raise ValueError("The N/A option must be 0 or 1.")
    return mode, na == "1"


def compute(period, sel, threshold, h=None, provisional=None, exact=None):
    """Dashboard payload. h = a resolved analysis horizon (horizon()); None = Full available history (no filter).
    provisional=False, or the kill switch (settings.APPROVED_METHODOLOGY off): the confirmed payload itself (saved
    analyses, audit downloads, loan lists). Otherwise (live dashboards, Compare Lenders) the confirmed payload plus the
    approved sections: the bank CRE / Non-CRE split at 120 months (_extend_cre) and the SBA static pool section
    (benchmark_static_pool). The cached confirmed payload is never modified."""
    with _lock:
        h = h or horizon(period)
        key = (period, sel["bank_name"], sel["bank_state"], sel["cert"], tuple(sel["location_ids"]), threshold) + HZ.key(h)
        base = _lru(_result_cache, key, lambda: _compute(period, sel, threshold, h), 8)
        if provisional is False or not M.approved() or base.get("empty"):
            return base
        p = base
        months = cre_months(provisional)
        if months is not None:
            try:
                p = _apply_cre(base, _lru(_cre_cache, key + (("cre", months),),
                                          lambda: _cre_cached(_extend_cre(base, period, sel, threshold, h, months)), CRE_CACHE))
            except LenderBusy:
                raise                                          # retryable refusal: the whole request answers 503
            except Exception as e:                             # noqa: BLE001 - shown on the page, never hidden
                log.exception("bank CRE / Non-CRE split failed")
                p = dict(base, cre_error=f"{type(e).__name__}: {e}")
        else:
            p = dict(base)
        q4 = M.pending()
        if HZ.is_consolidated(h):              # §9.12: the lender's industries under the same criteria (N/A per h)
            labels = [r["name"] for r in base["bank"]["full"]["total"]["industry"]]
            na = not h["include_na"]
        else:
            cfg = NX.effective_settings()      # decision 1: SBA industry comparisons without N/A / missing NAICS
            na = cfg["benchmark_industry_match"] == "exclude_na"
            labels = NX.benchmark_industries([r["name"] for r in base["bank"]["full"]["total"]["industry"]], cfg)
        p[BA.PAYLOAD_KEY] = _lru(_bsp_cache, (period, tuple(labels), HZ.key(h), na, q4,
                                              json.dumps(_bsp_settings_key(), sort_keys=True, default=str)),
                                 lambda: benchmark_static_pool(period, labels, h, na, q4), BSP_CACHE)
        mode, inc = exact or ("matched", False)
        p[EXACT_KEY] = {"deferred": True, "label": EX.LABEL, "options": {"mode": mode, "include_na": inc}}
        return p      # the section itself is calculated when the card is opened (exact_section), never here


EXACT_KEY = "exact_loan_age"


def exact_loan_age(period, sel, base, horz, mode="matched", include_na=False):
    """Exact loan-age section (webapp/loan_age_exact.py; FalconBridge workbook tabs CumPrepay_by_LoanAge /
    CumChgOff_by_LoanAge): the lender's eligible loans in the analysis horizon, and the SBA benchmark on the same
    approval window with the chosen industries. Live dashboards only (approved methodology on): never in saved analyses,
    audit downloads or workbooks. A failure is reported in the section, never hidden."""
    try:
        ext, _ = bank_data(period, sel)
        rows = HZ.select_disclosed(ext["rows"], horz)[0]
        as_of = date.fromisoformat(base["criteria"]["as_of"])
        industries = [r["name"] for r in base["bank"]["full"]["total"]["industry"]]
        return EX.section(rows, as_of, horz, GB.periods()[period], industries, mode, include_na)
    except LenderBusy:
        raise                                                  # retryable refusal (503), never cached as an error
    except Exception as e:                                     # noqa: BLE001 - shown on the page
        log.exception("exact loan-age section failed")
        return {"label": EX.LABEL, "error": f"{type(e).__name__}: {e}"}


def exact_section(period, sel, threshold, h, mode="matched", include_na=False):
    """The exact loan-age section of one live dashboard, on request (the card's fetch): the confirmed payload comes from
    compute()'s cache under _lock; the section itself is calculated outside _lock, one at a time (_exact_gate), and
    the last EXACT_CACHE sections are kept. Same calculation as before (exact_loan_age)."""
    if HZ.is_consolidated(h):            # §9.12: the N/A option of the analysis criteria
        include_na = h["include_na"]
    base = compute(period, sel, threshold, h, provisional=False)
    if base.get("empty"):
        return {"label": EX.LABEL, "error": "No eligible loans for this lender in the analysis horizon."}
    key = (period, sel["bank_name"], sel["bank_state"], sel["cert"], tuple(sel["location_ids"]), threshold) \
        + HZ.key(h) + ("exact", mode, include_na)
    with _exact_gate:                                          # a second request for the same section waits, then hits
        return _lru(_exact_cache, key, lambda: exact_loan_age(period, sel, base, h, mode, include_na), EXACT_CACHE)


def exact_tables(period, sel, horz, mode="matched", include_na=False):
    """Every exact loan-age table for the CSV download: lender total, vintages and industries (the workbook's tables)
    and the SBA total of the selection, computed on request (not cached)."""
    if HZ.is_consolidated(horz):            # §9.12: the N/A option of the analysis criteria
        include_na = horz["include_na"]
    with _exact_gate:                     # lock order: _exact_gate, then the lender's records (never the reverse)
        ext, _ = bank_data(period, sel)
        rows = HZ.select_disclosed(ext["rows"], horz)[0]
        as_of = GB.period_date(period)
        L = EX.lender(rows, as_of, horz, by=("total", "vintage", "industry"))
        lender_inds = sorted({(r.get("NaicsDescription") or "").strip() or GB.GC.NA_SECTOR for r in rows})
        inds = [n for n in lender_inds if include_na or not EX.POP.is_na(n)]
        B = EX.sba(EX.POP.release_table(GB.periods()[period]), horz, inds, mode, include_na)
    return {"lender": L, "sba": B, "population": EX.describe(horz, mode, include_na, L["na_loans"]), "as_of": as_of}


def exact_industries(period, sel, horz, measure):
    """The lender's exact loan-age industry rows of one measure for the card's By industry view: the same lender
    calculation as the CSV download (workbook Tables 2, 4, 6, 8), on request, not cached."""
    with _exact_gate:                     # lock order: _exact_gate, then the lender's records (never the reverse)
        ext, _ = bank_data(period, sel)
        rows = HZ.select_disclosed(ext["rows"], horz)[0]
        L = EX.lender(rows, GB.period_date(period), horz, by=("industry",))
        return EX.industry_rows(L["industry"], measure)


def _bsp_settings_key():
    try:
        return BA.effective_settings()
    except ValueError as e:
        return str(e)


def _compute(period, sel, threshold, horz):
    ext, lists_all = bank_data(period, sel)
    rows_all = ext["rows"]
    as_of = S.snapshot_as_of(lists_all["as_of_values"], GB.period_date(period))
    rows, excluded = HZ.select_disclosed(rows_all, horz)   # approval-date cohort (Full history: every row, unchanged)
    if not rows:
        return empty_payload(period, sel, threshold, horz, as_of, ext, excluded)
    cons = HZ.is_consolidated(horz)
    floor = (lambda r: HZ.in_floor(r, horz)) if cons else None
    lists = S.build_lists(rows) if (horz["filter"] or cons) else lists_all
    bdata = bench_data(period, threshold, horz)
    sector_labels = [s[0] for s in lists["sectors"]] + ([C.NA_SECTOR] if lists["na"] else [])
    subprograms = [s[0] for s in lists["subprograms"]]
    # F4: vintage years run through the reporting year; loans disbursed after the AsOfDate are Date exceptions
    valid_v = [y for y in lists["vintages"] if y <= as_of.year]
    years = list(range(min([1991] + valid_v), max(2026, as_of.year) + 1))
    res = TA.compute(rows, status_map(), as_of, threshold, years, sector_labels, subprograms, floor=floor)
    tabs = B.tables(bdata, sector_labels, as_of.year)
    bench = TA.benchmark_view(tabs, sector_labels, as_of.year)
    blocks = res["blocks"]
    bank = {h: {g: _block(blocks, h, g, years, sector_labels, subprograms) for g, _ in TA.GROUPS} for h, _ in TA.HISTORIES}
    chg, status = _chg_status(res)
    benchmark = {k: _bench_group(v) for k, v in bench.items()}
    # display-only arrangements, computed here so the browser does no arithmetic: industry share of the bank's
    # original amount (the template's '% of Total Orig.' definition), concentration, and bank minus SBA differences
    concentration = {}
    for h in bank:
        for g, b in bank[h].items():
            tot = b["total"]["orig"]
            for row in b["industry"]:
                row["share"] = row["orig"] / tot if tot else "n/a"
            if h == "full":
                shares = sorted((r["share"] for r in b["industry"] if r["share"] != "n/a"), reverse=True)
                concentration[g] = {"industries": sum(1 for r in b["industry"] if r["loans"]),
                                    "top1": sum(shares[:1]) if tot else "n/a", "top5": sum(shares[:5]) if tot else "n/a",
                                    "top10": sum(shares[:10]) if tot else "n/a"}
    diff = _diff
    comparison, industry_cmp = {}, {}
    for g in ("total", "above", "below"):
        comparison[g], industry_cmp[g] = _comparison(bank["fy2000"][g], benchmark[g])
    # FalconBridge's display labels and NAICS codes (Sector_Pivot "Min of NaicsCode"), as in the workbook
    labels = template_text()["labels"]
    naics = {}
    for r in rows:
        code = r.get("NaicsCode", "").strip()
        if code:
            k = r[C.F_SECTOR]
            naics[k] = min(naics.get(k, code), code, key=lambda x: (len(x), x))
    for h in bank:
        for g in bank[h]:
            for row in bank[h][g]["subprogram"]:
                row["label"] = labels.get(row["name"], row["name"])
            for row in bank[h][g]["industry"]:
                row["naics"] = naics.get(row["name"], "")
    titles = (f"All SBA 7(a) - Standard (Bal > {B.threshold_label(threshold)})",
              f"All SBA 7(a)  - Small (Bal <= {B.threshold_label(threshold)})")
    default_line = []
    for g, name in (("total", "All SBA 7(a)"), ("above", f"Standard (> ${threshold:,})"),
                    ("below", f"Small (<= ${threshold:,})"), ("noncre", "Non-CRE (term <= 10 yrs)"),
                    ("cre", "CRE (term > 10 yrs)")):
        sb = benchmark[g]["total"]
        bk = bank["fy2000"][g]["total"] if g in bank["fy2000"] else None
        default_line.append({"group": g, "name": name, "sba_loans": sb["loans"], "sba_cum_def": sb["cum_def"],
                             "bank_loans": bk["loans"] if bk else None, "bank_cum_def": bk["cum_def"] if bk else None,
                             "diff": diff(bk["cum_def"], sb["cum_def"]) if bk and bk["loans"] else "n/a"})
    gaps = {k.split(": ", 1)[1]: v for k, v in bdata["counts"].items() if k.startswith("definition gap")}
    folder = GB.periods()[period]
    payload = {
        "criteria": {"period": period, "as_of": as_of.isoformat(), "horizon": horz, "bank_name": sel["bank_name"],
                     "bank_state": sel["bank_state"], "cert": sel["cert"], "location_ids": sel["location_ids"],
                     "status": sel["status"], "threshold": threshold, "threshold_label": B.threshold_label(threshold),
                     "default_threshold": threshold == C.BENCHMARK_STANDARD_MIN},
        "identity": {"resolution": GB.RESOLUTION_TEXT[sel["status"]], "selected": sel["selected"],
                     "excluded": sel["excluded"], "records": ext["total_records"], "eligible": len(rows_all),
                     "in_horizon": len(rows),
                     "excluded_counts": ext["excluded"]},
        "bank": bank, "chgoff_by_year": chg, "status": status, "benchmark": benchmark,
        "concentration": concentration, "comparison": comparison, "industry_comparison": industry_cmp,
        "default_line": default_line, "group_titles": titles,
        "glossary": glossary(lists["first_approval_fy"], as_of, f"{sel['bank_name']}, {sel['bank_state']}", titles),
        "benchmark_population": {"loans": B.totals(bdata)[0], "orig": B.totals(bdata)[1],
                                 "industries": len(sector_labels), "definition_gaps": gaps},
        "release": {"folder": str(folder), "files": bdata["files"]},
        "calculation_version": CALC_VERSION,
        "versions": current_versions(),
    }
    payload["seasoning"] = seasoning(payload, as_of.year, horz)
    payload["partial_year"] = partial_year(as_of)
    payload["static_pool"] = static_pool(rows, sector_labels, as_of, payload)
    payload["activity"] = LA.compute(rows, status_map(), as_of)        # Phase 1 lending activity (lending_activity.py)
    payload["prepayment"] = prepayment(period, rows, as_of, horz)       # prepayment analytics (prepayment.py)
    payload["eligibility"] = EL.reconcile(ext, rows, as_of, status_map(), horz, bank["fy2000"]["total"]["total"],
                                          benchmark["total"]["total"], B.totals(bdata), sector_labels)
    payload["source_notes"] = SN.for_bank(period, sel["cert"], payload)
    payload["insights"] = IN.build(payload)          # presentation rules over the figures above
    payload["data_quality"] = data_quality(period, sel, rows_all, as_of, horz, rows)    # disclosure (data_quality.py)
    payload["horizon_disclosure"] = horizon_disclosure(period, sel, horz, rows_all, rows, excluded, bdata, as_of,
                                                       len(sector_labels))
    return payload


def _diff(a, b):
    return a - b if isinstance(a, (int, float)) and isinstance(b, (int, float)) else "n/a"


def _block(blocks, h, g, years, sector_labels, subprograms):
    b = blocks[(h, g)]
    return {"total": _jsonable(b[("total", "TOTAL")]),
            "vintage": [dict(year=y, **_jsonable(b[("v", y)])) for y in years],
            "date_exceptions": _jsonable(b[("v", TA.DX)]),
            "industry": [dict(name=s, **_jsonable(b[("i", s)])) for s in sector_labels],
            "subprogram": [dict(name=s, **_jsonable(b[("s", s)])) for s in subprograms]}


def _chg_status(res):
    chg = {g: {"years": [{"year": y, "loans": v[0], "amount": v[1]} for y, v in d["years"].items()],
               "undated": d["undated"],
               "date_exceptions": {"loans": d["date_exceptions"][0], "amount": d["date_exceptions"][1]}}
           for g, d in res["chgoff_by_year"].items()}
    status = {g: [{"status": s, "loans": v[0], "orig": v[1]} for s, v in d.items()] for g, d in res["status"].items()}
    return chg, status


def _bench_group(v):
    return {"name": v["name"], "total": _jsonable(v["total"]),
            "vintage": [dict(year=y, **_jsonable(m)) for y, m in v["vintage"].items()],
            "date_exceptions": _jsonable(v["date_exceptions"]),
            "sector": [dict(name=s, **_jsonable(m)) for s, m in v["sector"].items()]}


def _comparison(bank_fy, bench):
    """Bank (FY2000 onward) vs SBA benchmark totals of one group, and the industry comparison rows."""
    bt, st = bank_fy["total"], bench["total"]
    comparison = {k: {"bank": bt[k], "sba": st[k], "diff": _diff(bt[k], st[k])}
                  for k in ("loans", "orig", "avg", "chgoff", "cum_def", "severity", "cum_loss", "purch_pct")}
    sec = {r["name"]: r for r in bench["sector"]}
    rows_i = sorted((r for r in bank_fy["industry"] if r["loans"]), key=lambda r: -r["orig"])
    industry = [{"name": r["name"], "loans": r["loans"], "orig": r["orig"], "share": r["share"],
                 "bank_cum_def": r["cum_def"], "sba_cum_def": sec[r["name"]]["cum_def"],
                 "diff_cum_def": _diff(r["cum_def"], sec[r["name"]]["cum_def"]),
                 "bank_cum_loss": r["cum_loss"], "sba_cum_loss": sec[r["name"]]["cum_loss"],
                 "diff_cum_loss": _diff(r["cum_loss"], sec[r["name"]]["cum_loss"]),
                 "sba_loans": sec[r["name"]]["loans"]} for r in rows_i]
    return comparison, industry


# ---------------------------------------------------------------- Stream D: bank CRE / Non-CRE split (approved at 120)
CRE_LABEL = M.APPROVED_LABEL + ": CRE = loan term over 120 months"
CRE_BADGE = "Methodology confirmed 8 December 2026"
CRE_LABEL_EXPLORATORY = (M.EXPLORATORY_LABEL + ": a CRE term threshold other than 120 months is not approved")


def cre_names(months):
    y = B.cre_years(months)
    return {"noncre": f"Non-CRE (term <= {y} yrs)", "cre": f"CRE (term > {y} yrs)"}


def cre_disclosure(months):
    return (f"CRE / Non-CRE is a term proxy (TermInMonths > {months} = CRE), not collateral data; {months}-month and "
            "0-month terms are Non-CRE")


CRE_KEYS = ("concentration", "chgoff_by_year", "status", "benchmark", "comparison", "industry_comparison")


def _apply_cre(base, d):
    """The page payload: the confirmed payload with the bank Non-CRE / CRE entries of delta d added or relabelled.
    Shallow copies only: every confirmed figure is the cached payload's own object, which is never modified."""
    p = dict(base)
    p["bank"] = {h: dict(base["bank"][h], **d["bank"].get(h, {})) for h in base["bank"]}
    for k in CRE_KEYS:
        p[k] = dict(base[k], **d[k])
    p["default_line"] = d["default_line"]
    p["provisional_cre"] = d["provisional_cre"]          # key name kept from the stream (templates, compare)
    if "insights" in d:
        p["insights"] = d["insights"]
    return p


def _extend_cre(base, period, sel, threshold, horz, months):
    """What the bank's Non-CRE / CRE groups (TA.compute_term: the same measures, full history and FY2000 onward, under
    the same analysis horizon) add to the confirmed payload, shown against the SBA benchmark's Non-CRE / CRE groups at
    the same term threshold: a delta for _apply_cre, never a copy of the confirmed payload. The SBA groups at 120 months
    are the confirmed benchmark groups; at 180 months (exploratory, pending switch only) they are regrouped from the
    same benchmark population (benchmark.aggregate_cre)."""
    ext, _ = bank_data(period, sel)
    rows = HZ.select_disclosed(ext["rows"], horz)[0]
    as_of = date.fromisoformat(base["criteria"]["as_of"])
    tot = base["bank"]["full"]["total"]
    years = [r["year"] for r in tot["vintage"]]
    sector_labels = [r["name"] for r in tot["industry"]]
    subprograms = [r["name"] for r in tot["subprogram"]]
    res = TA.compute_term(rows, status_map(), as_of, months, years, sector_labels, subprograms,
                          floor=(lambda r: HZ.in_floor(r, horz)) if HZ.is_consolidated(horz) else None)
    labels, naics = template_text()["labels"], {r["name"]: r["naics"] for r in tot["industry"]}
    names = cre_names(months)
    chg, status = _chg_status(res)
    if months != C.BENCHMARK_CRE_MIN_TERM:
        tabs = B.tables(bench_cre_data(period, threshold, horz, months), sector_labels, as_of.year)
        bench = TA.benchmark_view(tabs, sector_labels, as_of.year)
        for g in ("total", "above", "below"):                 # the CRE bit is the only difference
            if _bench_group(bench[g]) != base["benchmark"][g]:
                raise RuntimeError(f"benchmark group {g} changed with the CRE term threshold")
    d = {"bank": {h: {} for h, _ in TA.HISTORIES}, **{k: {} for k in CRE_KEYS}}
    for g, _ in TA.TERM_GROUPS:
        for h, _ in TA.HISTORIES:
            b = _block(res["blocks"], h, g, years, sector_labels, subprograms)
            o = b["total"]["orig"]
            for row in b["industry"]:
                row["share"] = row["orig"] / o if o else "n/a"
                row["naics"] = naics.get(row["name"], "")
            for row in b["subprogram"]:
                row["label"] = labels.get(row["name"], row["name"])
            d["bank"][h][g] = b
        b = d["bank"]["full"][g]
        o = b["total"]["orig"]
        shares = sorted((r["share"] for r in b["industry"] if r["share"] != "n/a"), reverse=True)
        d["concentration"][g] = {"industries": sum(1 for r in b["industry"] if r["loans"]),
                                 "top1": sum(shares[:1]) if o else "n/a", "top5": sum(shares[:5]) if o else "n/a",
                                 "top10": sum(shares[:10]) if o else "n/a"}
        d["chgoff_by_year"][g], d["status"][g] = chg[g], status[g]
        bg = _bench_group(bench[g]) if months != C.BENCHMARK_CRE_MIN_TERM else dict(base["benchmark"][g])
        bg["name"] = names[g]
        d["benchmark"][g] = bg
        d["comparison"][g], d["industry_comparison"][g] = _comparison(d["bank"]["fy2000"][g], bg)
    line = []
    for x in base["default_line"]:
        g = x["group"]
        if g in names:
            sb, bk = d["benchmark"][g]["total"], d["bank"]["fy2000"][g]["total"]
            x = dict(x, name=names[g], sba_loans=sb["loans"], sba_cum_def=sb["cum_def"], bank_loans=bk["loans"],
                     bank_cum_def=bk["cum_def"], diff=_diff(bk["cum_def"], sb["cum_def"]) if bk["loans"] else "n/a",
                     provisional=True)
        line.append(x)
    d["default_line"] = line
    y = B.cre_years(months)
    ok = months == settings.CRE_TERM_APPROVED
    d["provisional_cre"] = {
        "term_months": months, "years": y, "approved": ok, "label": CRE_LABEL if ok else CRE_LABEL_EXPLORATORY,
        "badge": CRE_BADGE if ok else "Provisional", "disclosure": cre_disclosure(months), "names": names,
        "benchmark_note": (f"The SBA benchmark's Non-CRE / CRE groups use the same {months}-month threshold here, "
                           "regrouped from the same benchmark population; the Excel workbook, audit downloads and saved "
                           "analyses keep FalconBridge's 120-month benchmark groups and no bank split."
                           if not ok else
                           "The SBA benchmark's Non-CRE / CRE groups are FalconBridge's own (TermInMonths > 120). The "
                           "Excel workbook, audit downloads and saved analyses contain no bank split."),
        "defaults_basis": "Bank defaults: LoanStatus CHGOFF (as in the bank headline); SBA benchmark: ChargeOffDate "
                          "present (FalconBridge's benchmark definition)."}
    d["insights"] = IN.build(_apply_cre(base, d))
    return d


def _cre_cached(d):
    """What _cre_cache keeps of an _extend_cre delta (memory, R-2026-12-08b I-7): the FY2000-onward Non-CRE / CRE
    industry rows are consumed inside _extend_cre (comparison, industry_comparison, insights) and read nowhere after."""
    d["bank"]["fy2000"] = {g: {k: v for k, v in blk.items() if k != "industry"} for g, blk in d["bank"]["fy2000"].items()}
    return d


def saved_payload(payload):
    """What a saved analysis stores: never the bank CRE / Non-CRE figures (Stream D) or any other live-only section."""
    if "provisional_cre" in payload:
        raise ValueError("a live-only payload (provisional_cre) must not be saved; compute it with provisional=False")
    return payload


def prepayment(period, rows, as_of, horz):
    """Prepayment and liquidation section: the lender's eligible loans of the analysis (the rows the workbook's hidden
    ChgOffs / CumPrepayments sheets use) and the client-confirmed industry-matched benchmark (all eligible SBA loans
    in the lender's industries). The benchmark has no approval-date dimension, so it is shown for Full history only;
    under an analysis horizon the lender cohort is shown alone (applying the horizon to this benchmark is open
    decision U-7)."""
    if HZ.is_consolidated(horz):           # the SBA loans meeting the same criteria (horizon applied: §9.12)
        return PP.panel(rows, as_of, sba_source(period, horz, "pp", sorted({r[C.F_SECTOR] for r in rows})))
    if horz.get("filter"):
        return PP.panel(rows, as_of, None, benchmark_note="The industry-matched SBA benchmark for prepayments and "
                        "liquidations is shown for Full history only.")
    return PP.panel(rows, as_of, PP.release_grid(GB.periods()[period], progress=lambda *_: None))


def benchmark_static_pool(period, industries, horz, na_excluded=False, q4=False):
    """SBA benchmark static pool section (benchmark_analysis.py; approved 8 December 2026, Q-4 table pending only):
    SBA triangles and pooled loan-age curves from the release grid (its release cache) for the given industries (the
    lender's, N/A excluded on live dashboards). The grid has no approval-date dimension: under a filtering horizon it is
    shown for Full history only, with a note (as the prepayment benchmark, U-7). A failure is reported in the section,
    never hidden."""
    try:
        if HZ.is_consolidated(horz):           # §9.12: the SBA loans meeting the analysis criteria (horizon applied)
            return BA.build(GB.periods()[period], industries, na_excluded=na_excluded, q4=q4,
                            grid=sba_source(period, horz, "bsp"))
        return BA.build(GB.periods()[period], industries, horizon_filtered=bool(horz.get("filter")),
                        na_excluded=na_excluded, q4=q4)
    except Exception as e:                                     # noqa: BLE001 - shown on the panel
        return {"provisional": False, "label": BA.LABEL, "error": f"{type(e).__name__}: {e}"}


def prepayment_industry_year(period, sel, horz, year, as_of=None):
    """The Prepayments By-industry table for one selected year, on request: the same analysis rows (horizon applied)
    and the same benchmark rule as prepayment() above (industry-matched SBA benchmark for Full history only), through
    the same prepayment.py calculations. as_of: a saved analysis's frozen AsOfDate; None = the release's."""
    ext, lists_all = bank_data(period, sel)
    as_of = as_of or S.snapshot_as_of(lists_all["as_of_values"], GB.period_date(period))
    horz = horz or horizon(period)
    cons = HZ.is_consolidated(horz)
    rows = HZ.select_disclosed(ext["rows"], horz)[0] if (horz.get("filter") or cons) else ext["rows"]
    if cons:                     # holds the lender's records: never AN._lock here (sba_source takes _sba_lock itself)
        release = sba_source(period, horz, "pp", sorted({r[C.F_SECTOR] for r in rows}))
    else:
        release = None if horz.get("filter") else PP.release_grid(GB.periods()[period], progress=lambda *_: None)
    return PP.industry_year(rows, as_of, year, release)


RESULT_PEEK_WAIT_S = 2.0      # never wait longer than this for another request's computation: fall back instead


def cached_scope(period, sel, threshold, horz):
    """Release 2.1: the lender's industries under the criteria and the AsOfDate, read from the cached analysis result
    of EXACTLY these criteria (compute()'s own key: release, lender identity, threshold, criteria horizon), or None.
    Never computes, never stores, never waits long for the lock (another request's computation): None means the
    caller takes the original path. The entry is the analysis the page itself displays, so it cannot belong to
    another lender, release or population; its identity fields are checked against the request as well."""
    key = (period, sel["bank_name"], sel["bank_state"], sel["cert"], tuple(sel["location_ids"]), threshold) + HZ.key(horz)
    if not _lock.acquire(timeout=RESULT_PEEK_WAIT_S):
        return None
    try:
        p = _result_cache.get(key)
    finally:
        _lock.release()
    try:
        c = p["criteria"]
        if p.get("empty") or (c["period"], c["bank_name"], c["bank_state"], c["cert"], list(c["location_ids"]),
                              c["threshold"]) != (period, sel["bank_name"], sel["bank_state"], sel["cert"],
                                                  list(sel["location_ids"]), threshold):
            return None
        industries = sorted(r["name"] for r in p["bank"]["full"]["total"]["industry"] if r["loans"] > 0)
        return (industries, date.fromisoformat(str(c["as_of"])[:10])) if industries else None
    except (TypeError, KeyError, ValueError):                # no entry, or not the expected shape: original path
        return None


def sba_industry(period, sel, horz, industry=None, as_of=None, live=True, threshold=None):
    """The SBA-only industry section for one of the lender's industries (None = All Industries), on request: the same
    analysis rows and SBA source as prepayment() / prepayment_industry_year() above (the source is the page's own,
    normally cached), through prepayment.sba_population. Returns (industries, section); section None when the
    selection has no SBA benchmark (earlier criteria with a filtering horizon: Full history only, U-7).
    Release 2.1: a live request with its threshold takes the industries and AsOfDate from the page's cached analysis
    result (cached_scope; identical to the rows' in 80 / 80 checked combinations) instead of reloading the lender's
    records; anything else (no cached result, a saved analysis: as_of given) takes the original path."""
    horz = horz or horizon(period)
    cons = HZ.is_consolidated(horz)
    hit = cached_scope(period, sel, threshold, horz) if (live and as_of is None and threshold is not None) else None
    if hit is not None:
        industries, as_of = hit
    else:
        ext, lists_all = bank_data(period, sel)
        as_of = as_of or S.snapshot_as_of(lists_all["as_of_values"], GB.period_date(period))
        rows = HZ.select_disclosed(ext["rows"], horz)[0] if (horz.get("filter") or cons) else ext["rows"]
        industries = sorted({r[C.F_SECTOR] for r in rows})
        del ext, lists_all, rows    # holds no lender records while the SBA source is looked up
    if cons:                        # sba_source takes _sba_lock itself; never AN._lock here
        release = sba_source(period, horz, "pp", industries)   # N/A per the criteria (h["include_na"])
    elif horz.get("filter"):
        return industries, None
    else:
        release = PP.release_grid(GB.periods()[period], progress=lambda *_: None)
        if live:                    # earlier criteria, live page: the approved R-5 benchmark industries (as the page's)
            industries = NX.benchmark_industries(industries)
    return industries, PP.sba_population(release, industries, industry, as_of)


def horizon_disclosure(period, sel, horz, rows_all, rows, excluded, bdata, as_of, n_industries):
    """Step 5 disclosures of the analysis horizon, from the generator's horizon_report module (Step 6), so the
    workbook's Analysis_Horizon sheet and the dashboard share one implementation."""
    try:
        und = DQ.undisbursed_in_window(dq_release(period), sel, horz)
    except Exception as e:                                     # noqa: BLE001 - shown, never hidden
        und = {"error": f"{type(e).__name__}: {e}"}
    return GB.HR.disclosure(horz, rows_all, rows, excluded, bdata, n_industries, as_of, und)


def current_versions():
    """Version identifiers of the running application (recorded in every payload; compared on reopening a saved
    analysis - a difference is shown, the saved figures are never recalculated)."""
    return {"generator": GB.GENERATOR_VERSION, "financial_methodology": C.FINANCIAL_METHODOLOGY,
            "workbook_layout": C.WORKBOOK_LAYOUT, "validation_methodology": C.VALIDATION_METHODOLOGY,
            "data_quality_classification": DQ.DQ_VERSION, "dashboard": CALC_VERSION.split(" / ")[0],
            "horizon_methodology": HZ.METHODOLOGY}


def empty_payload(period, sel, threshold, h, as_of, ext, excluded=None):
    """No eligible loan of the lender was approved in the horizon: no financial figure is produced (never 0%)."""
    return {"empty": True, "message": f"No loans of {sel['bank_name']} were {HZ.verb(h)} in the selected period "
                                      f"({h['start']} to {h['end']}).",
            "criteria": {"period": period, "as_of": as_of.isoformat(), "horizon": h, "bank_name": sel["bank_name"],
                         "bank_state": sel["bank_state"], "cert": sel["cert"], "location_ids": sel["location_ids"],
                         "status": sel["status"], "threshold": threshold},
            "identity": {"records": ext["total_records"], "eligible": len(ext["rows"]), "in_horizon": 0},
            "horizon_disclosure": {"excluded": {"lender": excluded or {"loans": 0, "orig": 0.0},
                                                "rule": HZ.RULES["missing_approval_date"]},
                                   "undisbursed": DQ.undisbursed_in_window(dq_release(period), sel, h)},
            "calculation_version": CALC_VERSION}


def eligibility_for(period, sel, ext, rows, payload, horz, threshold):
    """Eligibility reconciliation of a saved analysis that predates it, derived from its (verified) source and its
    FROZEN figures: the displayed totals it reconciles to are the saved ones, never recalculated."""
    lists = S.build_lists(rows)
    sector_labels = [s[0] for s in lists["sectors"]] + ([C.NA_SECTOR] if lists["na"] else [])
    bp = payload.get("benchmark_population") or {}
    if bp.get("loans") is None:
        bp = dict(zip(("loans", "orig"), B.totals(bench_data(period, threshold, horz))))
    as_of = date.fromisoformat(payload["criteria"]["as_of"])
    return EL.reconcile(ext, rows, as_of, status_map(), horz, payload["bank"]["fy2000"]["total"]["total"],
                        payload["benchmark"]["total"]["total"], (bp["loans"], bp["orig"]), sector_labels)


def dq_release(period):
    """Release-wide data-quality exceptions (generator's data_quality module; cached on disk and here)."""
    if period not in _dq_cache:
        folder = GB.periods()[period]
        as_of = S.snapshot_as_of(S.lender_directory(folder, progress=lambda *_: None)[1], GB.period_date(period))
        _dq_cache[period] = DQ.release_exceptions(folder, as_of, status_map(), progress=lambda *_: None)
    return _dq_cache[period]


def data_quality(period, sel, rows, as_of, h=None, selected_rows=None):
    """Data-quality section: release-wide, lender and selected-population scopes, loan-level evidence, and the
    comparison with the previous available release. Classification and disclosure only: no figure above depends on
    it. A failure is reported in the section itself, never hidden."""
    try:
        rel = dq_release(period)
        earlier = sorted(p for p in GB.periods() if p < period)
        comparison = None
        if earlier:
            prev = earlier[-1]
            comparison = DQ.compare_releases(GB.periods()[prev], dq_release(prev), GB.periods()[period], rel,
                                             progress=lambda *_: None)
        return DQ.section(rel, sel, rows, status_map(), comparison, horizon=h, selected_rows=selected_rows)
    except Exception as e:                                     # noqa: BLE001 - shown on the panel
        return {"version": DQ.DQ_VERSION, "error": f"{type(e).__name__}: {e}"}


def horizon_bands(bands, horz, first_sba, bank_v, sba_v):
    """Step 5 refinement: the portfolio-age bands for a selected horizon. Bands entirely before the window's first
    approval year are folded into the earliest band that overlaps it (labelled "... or earlier" when it then holds any
    loan disbursed before that year, e.g. disbursed before approval), band starts are clipped to that year, and bands
    with no bank and no SBA loan are dropped. Full history never calls this."""
    sy = max(int(horz["start"][:4]), first_sba)
    kept = [b for b in bands if b[2] >= sy] or [bands[-1]]
    out = []
    for i, (label, lo, hi) in enumerate(kept):
        clo = max(lo, sy)
        lo = first_sba if i == 0 else lo                       # the earliest kept band absorbs every earlier vintage
        earlier = any(r["loans"] for r in bank_v if lo <= r["year"] < clo) or any(
            r["loans"] for y, r in sba_v.items() if lo <= y < clo)
        star = "*" if label.endswith("*") else ""
        span = f"{hi} or earlier" if earlier else (f"{clo}" if clo == hi else f"{clo}-{hi}")
        out.append((f"Disbursed {span}{star}", lo, hi, span))
    return out


def seasoning(p, year, horz=None):
    """Portfolio age context for the headline comparison, from validated measures only: the bank's share of original
    amount by vintage (PerformanceSummary '% of Total Orig.' N on the vintage rows, full history) and the SBA
    benchmark's (Z on the vintage rows: Y / total of vintage rows 1999-2026), grouped into three disbursement-year
    bands, plus the existing vintage-by-vintage % Cum. Defaulted of both. No mix-adjusted benchmark is calculated."""
    bank_v = p["bank"]["full"]["total"]["vintage"]
    sba_v = {r["year"]: r for r in p["benchmark"]["total"]["vintage"]}
    total = p["bank"]["full"]["total"]["total"]
    sba_total = sum(r["orig"] for r in sba_v.values())
    first_sba = min(sba_v)
    bands = [("Disbursed 2008 or earlier", first_sba, 2008), (f"Disbursed 2009-{year - 5}", 2009, year - 5),
             (f"Disbursed {year - 4}-{year}*", year - 4, year)]
    filt = bool(horz and horz.get("filter"))
    bands = horizon_bands(bands, horz, first_sba, bank_v, sba_v) if filt else [b + (None,) for b in bands]
    out = []
    for label, lo, hi, span in bands:
        b = [r for r in bank_v if lo <= r["year"] <= hi]
        s_ = [r for y, r in sba_v.items() if lo <= y <= hi]
        if filt and not (sum(r["loans"] for r in b) or sum(r["loans"] for r in s_)):
            continue                                           # nothing in the selected population: not described
        out.append({"label": label, "from": lo, "to": hi, **({"span": span} if filt else {}),
                    "bank_loans": sum(r["loans"] for r in b), "bank_orig": sum(r["orig"] for r in b),
                    "bank_share": sum(r["orig"] for r in b) / total["orig"] if total["orig"] else "n/a",
                    "sba_loans": sum(r["loans"] for r in s_),
                    "sba_share": sum(r["orig"] for r in s_) / sba_total if sba_total else "n/a"})
    pre = [r for r in bank_v if r["year"] < first_sba and r["loans"]]
    vint = [{"year": r["year"], "bank_loans": r["loans"], "bank_orig": r["orig"], "bank_cum_def": r["cum_def"],
             "sba_loans": sba_v[r["year"]]["loans"], "sba_cum_def": sba_v[r["year"]]["cum_def"],
             "small_sample": r["loans"] < IN.MIN_INDUSTRY_LOANS}
            for r in bank_v if r["loans"] and r["year"] in sba_v]
    above = p["bank"]["full"]["above"]["total"]
    return {"bands": out, "recent_from": year - 4, "recent_to": year, **({"horizon": True} if filt else {}),
            "bank_pre_benchmark_loans": sum(r["loans"] for r in pre),
            "bank_pre_benchmark_share": sum(r["orig"] for r in pre) / total["orig"] if total["orig"] else "n/a",
            "first_benchmark_vintage": first_sba, "bank_age_months": total["age"],
            "bank_outstanding_loans": total["active"], "bank_loans": total["loans"],
            "bank_avg": total["avg"], "sba_avg": p["benchmark"]["total"]["total"]["avg"],
            "bank_share_above": above["orig"] / total["orig"] if total["orig"] else "n/a",
            "vintages": vint}


def static_pool(rows, sector_labels, as_of, p):
    """ChargeOffsByVintage (webapp.static_pool), the Workbook tables of the Static Pool tab; its running totals also
    feed the pooled loan-age curves of Compare Lenders. (The default charted vintages, default_vintages / band_labels,
    went with the Static Pool charts, client request 16 December 2026.)"""
    return SP.compute(rows, sector_labels, as_of, {r["year"]: r["loans"] for r in p["bank"]["full"]["total"]["vintage"]})


def partial_year(as_of):
    """The reporting year is partial unless the release is as of December 31: its vintage holds only the loans first
    disbursed up to the AsOfDate."""
    if (as_of.month, as_of.day) == (12, 31):
        return None
    return {"year": as_of.year, "through": f"{as_of:%B} {as_of.day}, {as_of.year}",
            "label": f"{as_of.year}*", "note": f"* {as_of.year} is a partial year: loans first disbursed through "
                                              f"{as_of:%B} {as_of.day}, {as_of.year}."}


def criteria_only(period, sel, threshold, error):
    """Page frame for a rejected horizon selection: the lender and release only, no financial figure (6A)."""
    as_of = GB.period_date(period)
    return {"empty": True, "message": error, "horizon_rejected": True,
            "criteria": {"period": period, "as_of": as_of.isoformat(), "horizon": None, "bank_name": sel["bank_name"],
                         "bank_state": sel["bank_state"], "cert": sel["cert"], "location_ids": sel["location_ids"],
                         "status": sel["status"], "threshold": threshold},
            "calculation_version": CALC_VERSION}
