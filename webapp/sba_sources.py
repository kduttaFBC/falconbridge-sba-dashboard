"""SBA benchmark sources from the release loan table (population.py), for one analysis's criteria.

Consolidated selection criteria (client approval 2026-12-14, MASTER_EXECUTION_PLAN §9.12): every SBA calculation
uses the same population specification as the lender - population.select_criteria over the mapped release table
(the shared eligibility rule, source_data.exclusion_reason). This module rebuilds, from the selected loans, the three
calendar-year sources that were read from their own release caches with no date, segment or N/A dimension:

  bench_data    the grouped benchmark rows of benchmark.aggregate (Combined_* metrics by industry, vintage, size,
                CRE) - consumed unchanged by benchmark.tables / totals / write_sheets;
  pp_release    the per-industry prepayment grids of prepayment.release_grid - consumed by prepayment.panel;
  bsp_grid      the static pool grid of benchmark_static_pool.release_grid - consumed by benchmark_analysis.section.

Each builder applies, per loan, exactly the rules of the streaming pass it replaces (the same functions where they
exist: prepayment._add, benchmark_static_pool._Acc.add_values); tests/test_sba_sources.py proves that under the
earlier criteria each one reproduces its release source exactly (counts, amounts, every cell). Only the selection
changes. The table is memory-mapped (no process heap); a selection is an index array (4 bytes per loan); the outputs
are aggregates.
"""
from collections import defaultdict
from datetime import date

from . import benchmark_static_pool as BSP
from . import generator_bridge as GB
from . import population as POP
from . import prepayment as PP

C, HZ, B = GB.GC, GB.HZ, GB.B
ST = POP.STATUS_CODES
_d = date.fromordinal


def _dt(o):
    return _d(o) if o else None


def bench_data(table, idx, threshold, files=(), window_note=None):
    """benchmark.aggregate's data for the loans idx of the table (rows in first-occurrence order, as group())."""
    agg = defaultdict(lambda: [0] * len(B.METRICS))
    names = table.industries
    as_of = table.as_of
    counts = defaultdict(int)
    late = []
    gross_, co_, ind_, fd_, pif_, cod_, st_, term_, km_ = (table.gross, table.coamt, table.ind, table.fd, table.pif,
                                                          table.co, table.st, table.term, table.kmax)
    for i in idx:
        g = round(gross_[i] / 100)                      # benchmark: round(float GrossApproval), whole dollars
        co_amt = round(co_[i] / 100)
        chg, pif = bool(cod_[i]), bool(pif_[i])
        after = km_[i] < 0                              # F4: disbursed after the AsOfDate
        y = _d(fd_[i]).year
        st = st_[i]
        v = agg[(names[ind_[i]], B.DX if after else y, "Standard" if g > threshold else "Small",
                 "CRE" if B.is_cre(term_[i]) else "Non-CRE")]
        v[0] += 1; v[2] += chg; v[3] += g; v[5] += g if chg else 0; v[6] += co_amt; v[7] += g if pif else 0  # noqa: E702
        if not chg and not pif:
            v[1] += 1; v[4] += g                                                                             # noqa: E702
            v[8] += g if st == ST["PURCH(NOT C/O)"] else 0
            v[9] += g if st == ST["LIQUID"] else 0
        counts["loans in benchmark population"] += 1
        if st == ST["CHGOFF"] and not chg:
            counts["definition gap: LoanStatus CHGOFF without ChargeOffDate (benchmark: outstanding)"] += 1
        if st != ST["CHGOFF"] and chg:
            counts[f"definition gap: ChargeOffDate with LoanStatus {POP.STATUS_NAMES.get(st, 'other')} "
                   "(benchmark: defaulted)"] += 1
        if st == ST["EXEMPT"] and pif:
            counts["definition gap: LoanStatus EXEMPT with PaidInFullDate (benchmark: not outstanding)"] += 1
        if st == ST["P I F"] and not pif:
            counts["definition gap: LoanStatus P I F without PaidInFullDate (benchmark: outstanding)"] += 1
        if after:
            late.append(f"FirstDisbursementDate {_d(fd_[i])}; {names[ind_[i]]}; ${g:,}")
    return {"version": B.CACHE_VERSION, "signature": None, "files": list(files), "counts": dict(counts),
            "as_of_values": [f"{as_of:%m/%d/%Y}"], "late_vintage_loans": late,
            "rows": [list(k) + v for k, v in agg.items()], "window": window_note,
            "missing_approval_dates": 0, "missing_approval_orig": 0, "threshold": int(threshold),
            "population_rule": ("FirstDisbursementDate on or after 1 October 1999 (FY2000 onward); LoanStatus not "
                                "CANCLD or blank; FirstDisbursementDate present; and the analysis criteria "
                                "(consolidated criteria, client approval 14 December 2026)")}


def pp_release(table, idx):
    """prepayment.release_grid's {"as_of", "as_of_date", "industries": {name: grid}} for the loans idx."""
    grids = {}
    as_of = table.as_of
    names = table.industries
    for i in idx:
        name = names[table.ind[i]]
        g = grids.get(name)
        if g is None:
            g = grids[name] = PP.new_grid()
        PP._add(g, as_of, _d(table.fd[i]), table.gross[i] / 100, _dt(table.pif[i]), _dt(table.co[i]),
                table.coamt[i] / 100, POP.STATUS_NAMES.get(table.st[i], ""))
    return {"engine": PP.ENGINE_VERSION, "as_of": as_of.isoformat(), "as_of_date": as_of, "industries": grids}


def bsp_grid(table, idx):
    """benchmark_static_pool.release_grid's Grid for the loans idx."""
    acc = BSP._Acc()
    as_of = table.as_of
    names = table.industries
    for i in idx:
        co_amt = table.coamt[i]
        acc.add_values(as_of, names[table.ind[i]], _d(table.fd[i]), table.gross[i], _dt(table.pif[i]),
                       _dt(table.co[i]), lambda a=co_amt: a, POP.STATUS_NAMES.get(table.st[i], ""))
    return acc.finish(as_of, signature=None, records=len(idx), excluded={})
