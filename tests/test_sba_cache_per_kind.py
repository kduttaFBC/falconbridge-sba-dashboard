"""SBA source caches (analysis.sba_source), release R-2026-12-14 correction: one bounded LRU per kind instead of one
shared 3-entry cache; every SBA source cache guarded by analysis._sba_lock (never AN._lock while a request holds
lender records - see tests/test_lock_order.py).

Stub builders replace the expensive release-table work, so these tests check only the caching rules: an entry is
reused only for exactly the same release period, kind, complete criteria (window, basis, segment, threshold, N/A) and,
for "pp", the same industry list; per-lender "pp" entries no longer evict the release-wide "bench" / "bsp" entries;
each kind keeps its bound; the audit download builds its benchmark under _sba_lock only."""
import threading

import pytest

from webapp import analysis as AN
from webapp import generator_bridge as GB

HZ = GB.HZ
P = "20260930"


@pytest.fixture
def stubs(monkeypatch):
    calls = []

    def sel(period, h, floor=False):
        calls.append(("select", period, HZ.key(h), floor))
        return None, [], {}

    monkeypatch.setattr(AN, "sba_selection", sel)
    monkeypatch.setattr(AN.POP, "release_table", lambda folder, progress=None: object())
    monkeypatch.setattr(AN.POP, "select_criteria", lambda t, h, industries=None, floor=False: ([], {}))
    monkeypatch.setattr(AN.SS, "bench_data", lambda *a, **k: calls.append("bench") or {"kind": "bench"})
    monkeypatch.setattr(AN.SS, "pp_release", lambda *a, **k: calls.append("pp") or {"kind": "pp"})
    monkeypatch.setattr(AN.SS, "bsp_grid", lambda *a, **k: calls.append("bsp") or {"kind": "bsp"})
    monkeypatch.setattr(AN.S, "source_files", lambda folder: [])
    monkeypatch.setattr(GB, "periods", lambda: {P: "folder", "20260630": "folder2"})
    for c in AN._sba_cache.values():
        c.clear()
    yield calls
    for c in AN._sba_cache.values():
        c.clear()


def crit(kind="full", seg="total", na=False, threshold=350000, period=P):
    h = {"kind": kind, "label": kind, "filter": kind != "full", "start": "2021-10-01" if kind != "full" else None,
         "end": "2026-09-30", "as_of": "2026-09-30", "description": ""}
    return HZ.consolidate(h, threshold, seg, na)


def builds(calls, kind):
    return sum(1 for c in calls if c == kind)


def test_reuse_only_for_exactly_the_same_release_and_criteria(stubs):
    base = crit()
    a = AN.sba_source(P, base, "bench")
    assert AN.sba_source(P, crit(), "bench") is a and builds(stubs, "bench") == 1            # same criteria: reused
    for other in (crit(na=True), crit(seg="below"), crit(seg="above"), crit(kind="5y"), crit(threshold=500000)):
        assert AN.sba_source(P, other, "bench") is not a                                       # any difference: own entry
    assert builds(stubs, "bench") == 6
    assert AN.sba_source("20260630", base, "bench") is not a and builds(stubs, "bench") == 7  # another release
    p1 = AN.sba_source(P, base, "pp", ["A", "B"])
    assert AN.sba_source(P, base, "pp", ["A", "B"]) is p1
    assert AN.sba_source(P, base, "pp", ["A", "C"]) is not p1                                  # another industry list


def test_lender_pp_entries_do_not_evict_release_wide_sources(stubs):
    h = crit()
    bench, bsp = AN.sba_source(P, h, "bench"), AN.sba_source(P, h, "bsp")
    for i in range(10):                                   # ten lenders' dashboards / audits
        AN.sba_source(P, h, "pp", [f"industry {i}"])
    assert AN.sba_source(P, h, "bench") is bench and AN.sba_source(P, h, "bsp") is bsp
    assert (builds(stubs, "bench"), builds(stubs, "bsp"), builds(stubs, "pp")) == (1, 1, 10)


def test_each_kind_keeps_its_bound(stubs):
    for kind, n in AN.SBA_CACHE.items():
        for i in range(n + 3):
            AN.sba_source(P, crit(threshold=100000 + i), kind, [f"x{i}"] if kind == "pp" else None)
        assert len(AN._sba_cache[kind]) == n
    assert AN.SBA_CACHE == {"bench": 2, "bsp": 2, "pp": 4}


def test_audit_benchmark_build_holds_only_the_sba_lock(stubs, monkeypatch):
    """The audit route's bench_data call (app._audit_response) runs while the request holds the lender's records, so it
    must NOT take AN._lock (cand9r livelock; tests/test_lock_order.py); the SBA source is built under _sba_lock only."""
    import inspect
    from webapp import app as A
    src = inspect.getsource(A._audit_response)
    assert "AN.bench_data(" in src and "with AN._lock" not in src
    seen = []
    real = AN.SS.bench_data
    monkeypatch.setattr(AN.SS, "bench_data", lambda *a, **k: seen.append((AN._sba_lock.locked(), AN._lock.locked()))
                        or real(*a, **k))
    t = threading.Thread(target=lambda: AN.bench_data(P, 350000, crit()))
    t.start()
    t.join(5)
    assert not t.is_alive() and seen == [(True, False)]
