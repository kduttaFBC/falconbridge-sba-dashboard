"""Lock order between a lender's records (the "lease") and the analysis lock (release R-2026-12-14).

cand9r livelock: a request that holds lender X's records (ext / lists from analysis.bank_data) and then blocks on
AN._lock, while a dashboard computation holds AN._lock and waits for X's records to be released (bank_data for lender
Y), times the computation out with LenderBusy; AN._lock is not FIFO, so the next computation takes it first and the
request starves. Rule enforced here: no frame holding lender records ever blocks on AN._lock. SBA sources are guarded
by their own analysis._sba_lock (taken inside sba_source / bench_data), ordered AN._lock -> _sba_lock, and nothing
waits for lender records while holding _sba_lock.

Each test forces the exact interleaving with events: the request takes X's records, the computation then takes
AN._lock and asks for lender Y, and only then does the request continue. Correct: the request finishes, releases X,
and the computation gets Y with no LenderBusy. Before the correction it times out (BANK_WAIT_S shortened to 3 s).
Extraction and SBA builders are stubs: only the locking is under test."""
import gc
import tempfile
import threading
import time
import weakref
from datetime import date

import pytest

from webapp import analysis as AN
from webapp import app as A
from webapp import generator_bridge as GB
from webapp import settings

HZ = GB.HZ
P = "20260930"
X = {"bank_name": "Lender X", "bank_state": "CA", "cert": "1", "location_ids": []}
Y = {"bank_name": "Lender Y", "bank_state": "CA", "cert": "2", "location_ids": []}
WAIT = 3


def crit(kind="full"):
    h = {"kind": kind, "label": kind, "filter": kind != "full", "start": "2021-10-01" if kind != "full" else None,
         "end": "2026-09-30", "as_of": "2026-09-30", "description": ""}
    return HZ.consolidate(h, 350000, "total", False)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(AN, "BANK_WAIT_S", WAIT)
    monkeypatch.setattr(settings, "BANK_CACHE", 1)
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(AN, "_bank_extract_pair", lambda period, sel: (
        AN._Held({"rows": [], "excluded_rows": []}), AN._Held({"as_of_values": ["09/30/2026"]})))
    monkeypatch.setattr(AN, "sba_selection", lambda period, h, floor=False: (None, [], {}))
    monkeypatch.setattr(AN.POP, "release_table", lambda folder, progress=None: object())
    monkeypatch.setattr(AN.POP, "select_criteria", lambda t, h, industries=None, floor=False: ([], {}))
    monkeypatch.setattr(AN.SS, "bench_data", lambda *a, **k: {"kind": "bench"})
    monkeypatch.setattr(AN.SS, "pp_release", lambda *a, **k: {"industries": {}})
    monkeypatch.setattr(AN.SS, "bsp_grid", lambda *a, **k: {"kind": "bsp"})
    monkeypatch.setattr(AN.S, "source_files", lambda folder: [])
    monkeypatch.setattr(GB, "periods", lambda: {P: "folder"})
    for c in (AN._bank_cache, AN._bank_live):
        c.clear()
    AN._bank_switching.clear()
    for c in AN._sba_cache.values():
        c.clear()
    yield
    for c in (AN._bank_cache, AN._bank_live):
        c.clear()
    AN._bank_switching.clear()
    for c in AN._sba_cache.values():
        c.clear()


def race(request_fn, hook_target, hook_name, monkeypatch):
    """Run request_fn (it takes X's records, then reaches hook_target.hook_name) against a computation that takes
    AN._lock and asks for lender Y once the request holds X. Returns (computation outcome, request error, seconds)."""
    has_x, comp_waiting = threading.Event(), threading.Event()
    original = getattr(hook_target, hook_name)

    def hooked(*a, **k):
        if threading.current_thread().name == "request":
            has_x.set()
            comp_waiting.wait(5)
            time.sleep(0.3)                                   # the computation is now inside bank_data(Y), waiting
        return original(*a, **k)
    monkeypatch.setattr(hook_target, hook_name, hooked)
    out = {}

    def request():
        try:
            request_fn()
        except Exception as e:                                # noqa: BLE001 - recorded, asserted below
            out["request_error"] = repr(e)

    def computation():
        has_x.wait(5)
        with AN._lock:                                        # as compute() / annual_cpr_population() do
            comp_waiting.set()
            t0 = time.monotonic()
            try:
                AN.bank_data(P, Y)
                out["computation"] = "ok"
            except AN.LenderBusy:
                out["computation"] = "LenderBusy"
            out["seconds"] = time.monotonic() - t0
    AN.bank_data(P, X)                                        # X cached (warm, as in production)
    tr, tc = threading.Thread(target=request, name="request"), threading.Thread(target=computation)
    tr.start(); tc.start()                                    # noqa: E702
    tr.join(WAIT * 4); tc.join(WAIT * 4)                      # noqa: E702
    assert not tr.is_alive() and not tc.is_alive(), "threads still running: deadlock"
    return out.get("computation"), out.get("request_error"), out.get("seconds")


def test_audit_download_never_waits_for_the_analysis_lock_while_holding_records(env, monkeypatch):
    """B1: app._audit_response (benchmark section: SBA benchmark build)."""
    monkeypatch.setattr(A.MG, "audit_check", lambda records: {"ok": True})
    monkeypatch.setattr(GB.B, "tables", lambda *a, **k: {})
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
    tmp.close()
    monkeypatch.setattr(A.AX, "build", lambda *a, **k: (tmp.name, {"loans": 0}))
    payload = {"criteria": {"as_of": "2026-09-30"}, "bank": {"full": {"total": {"industry": []}}},
               "prepayment": {"available": False}}
    result = race(lambda: A._audit_response("local", P, X, "benchmark", payload, crit(), 350000, "test", "dashboard"),
                  A.GB.HZ, "select_disclosed", monkeypatch)
    assert result[0] == "ok" and result[1] is None and result[2] < WAIT, result


def test_industry_year_never_waits_for_the_analysis_lock_while_holding_records(env, monkeypatch):
    """B2: analysis.prepayment_industry_year (SBA prepayment grid). The stub has no loans, so the request ends with the
    calculation's own ValueError after the SBA step - which it must reach without blocking."""
    result = race(lambda: AN.prepayment_industry_year(P, X, crit("5y"), 2024, as_of=date(2026, 9, 30)),
                  AN.HZ, "select_disclosed", monkeypatch)
    assert result[0] == "ok" and result[2] < WAIT, result
    assert result[1] is None or "ValueError" in result[1], result


def test_saved_annual_cpr_releases_the_records_before_the_population(env, monkeypatch):
    """B3: app.annual_cpr_saved drops every reference to the lender's records before annual_cpr_population (which
    takes AN._lock) is entered."""
    refs = []
    real = AN.bank_data

    def tracked(period, sel):
        pair = real(period, sel)
        refs.extend(weakref.ref(x) for x in pair)
        return pair
    monkeypatch.setattr(AN, "bank_data", tracked)
    monkeypatch.setattr(A.GB, "resolve", lambda *a, **k: X)
    monkeypatch.setattr(A, "saved_source_problems", lambda *a, **k: ([], ""))
    seen = {}

    def population(period, sel, h, as_of=None, live=True):
        AN._bank_cache.clear()                                # the cache's own reference is not a request's
        gc.collect()
        seen["alive"] = [r() is not None for r in refs]
        return {"available": False}
    monkeypatch.setattr(AN, "annual_cpr_population", population)
    a = {"criteria": {"period": P, "bank_name": "Lender X", "bank_state": "CA", "cert": "1", "location_ids": [],
                      "status": "ALL"},
         "payload": {"criteria": {"as_of": "2026-09-30", "horizon": crit("5y")}, "prepayment": {"available": True}}}
    A.annual_cpr_saved(a)
    assert refs and seen["alive"] == [False] * len(refs), seen


def test_sba_lock_order(env):
    """_sba_lock exists, is taken inside sba_source and the non-consolidated bench_data / bench_cre_data paths, and is
    never held while waiting for lender records or AN._lock (it is free when those callers run)."""
    import inspect
    assert isinstance(AN._sba_lock, type(threading.Lock()))
    for fn in (AN.sba_source, AN.bench_data, AN.bench_cre_data):
        assert "_sba_lock" in inspect.getsource(fn), fn.__name__
    src_app = inspect.getsource(A._audit_response) + inspect.getsource(AN.prepayment_industry_year)
    assert "with AN._lock" not in src_app and "with _lock" not in src_app
    with AN._lock:                                            # order AN._lock -> _sba_lock: allowed, no deadlock
        assert AN.sba_source(P, crit(), "bench") == {"kind": "bench"}
    assert not AN._sba_lock.locked() and not AN._lock.locked()
