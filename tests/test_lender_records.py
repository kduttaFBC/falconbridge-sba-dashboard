"""Lender records in the web process (analysis.bank_data, MASTER_EXECUTION_PLAN §9.11.1): at most settings.BANK_CACHE
lenders' extracted records alive at once, counting records still held by active requests; one extraction at a time;
never a deadlock (a holder past BANK_WAIT_S lets the waiter proceed, counted); every caller gets its own lender."""
import gc
import random
import threading
import time
import weakref

import pytest

from webapp import analysis as AN
from webapp import settings

P = "20260930"


def sel(name):
    return {"bank_name": name, "bank_state": "XX", "cert": "", "location_ids": []}


@pytest.fixture
def fake(monkeypatch):
    """bank_data with a fake extraction that records how many lenders' records are alive at once."""
    monkeypatch.setattr(settings, "BANK_CACHE", 1)
    AN._bank_cache.clear()
    AN._bank_live.clear()
    st = {"alive": 0, "max_alive": 0, "extractions": [], "lock": threading.Lock(), "fail": set()}

    def gone():
        with st["lock"]:
            st["alive"] -= 1

    def extract(period, s):
        if s["bank_name"] in st["fail"]:
            raise RuntimeError("extraction failed")
        time.sleep(0.02)
        ext, lists = AN._Held(rows=[s["bank_name"]] * 3), AN._Held(name=s["bank_name"])
        with st["lock"]:
            st["alive"] += 1
            st["max_alive"] = max(st["max_alive"], st["alive"])
            st["extractions"].append(s["bank_name"])
        weakref.finalize(ext, gone)
        return ext, lists

    monkeypatch.setattr(AN, "_bank_extract_pair", extract)
    yield st
    AN._bank_cache.clear()
    gc.collect()


def test_switching_lenders_concurrently_keeps_one_lender_alive_and_the_right_records(fake):
    errors, times = [], []

    def user(i):
        rnd = random.Random(i)
        for _ in range(15):
            name = rnd.choice(["Wells", "BofA", "Chase"])
            t = time.monotonic()
            ext, lists = AN.bank_data(P, sel(name))
            times.append(time.monotonic() - t)
            if ext["rows"][0] != name or lists["name"] != name:
                errors.append((name, ext["rows"][0]))
            time.sleep(rnd.random() * 0.01)                 # the request keeps using its records
            del ext, lists

    th = [threading.Thread(target=user, args=(i,)) for i in range(6)]
    for t in th:
        t.start()
    for t in th:
        t.join(60)
    assert not any(t.is_alive() for t in th), "deadlock"
    assert not errors
    assert fake["max_alive"] == 1                            # never two lenders' records at once
    assert AN.bank_stats["wait_timeouts"] == 0 and max(times) < 5


def test_a_request_waits_for_the_holder_of_the_previous_lender_then_proceeds(fake):
    held = AN.bank_data(P, sel("Wells"))
    got = {}

    def other():
        t = time.monotonic()
        got["pair"], got["s"] = AN.bank_data(P, sel("Chase")), time.monotonic() - t

    th = threading.Thread(target=other)
    th.start()
    time.sleep(0.3)
    assert th.is_alive() and fake["alive"] == 1            # waiting: Wells still in use, Chase not yet extracted
    assert AN.bank_data(P, sel("Wells"))[0] is held[0]      # its holder asking again: the same records, no copy
    assert fake["extractions"] == ["Wells"]
    del held
    th.join(10)
    assert not th.is_alive() and got["pair"][0]["rows"][0] == "Chase" and 0.3 <= got["s"] < 5
    assert fake["max_alive"] == 1


def test_a_holder_past_the_wait_limit_gets_a_retryable_refusal_not_a_second_record_set(fake, monkeypatch):
    monkeypatch.setattr(AN, "BANK_WAIT_S", 0.5)
    before = dict(AN.bank_stats)
    held = AN.bank_data(P, sel("Wells"))                     # never released during the call below
    t = time.monotonic()
    with pytest.raises(AN.LenderBusy, match="memory protection"):
        AN.bank_data(P, sel("Chase"))
    assert 0.5 <= time.monotonic() - t < 5
    assert fake["extractions"] == ["Wells"] and fake["max_alive"] == 1          # Chase was never loaded
    assert AN.bank_stats["refused"] == before["refused"] + 1
    assert AN.bank_stats["wait_timeouts"] == before["wait_timeouts"] + 1
    assert not AN._bank_switching and not AN._bank_extract.locked()             # locks and state released
    assert AN.bank_data(P, sel("Wells"))[0] is held[0]                          # the holder's lender still served
    del held
    gc.collect()
    assert AN.bank_data(P, sel("Chase"))[0]["rows"][0] == "Chase"              # retry succeeds once released
    assert fake["max_alive"] == 1


def test_refusal_under_concurrency_releases_everything(fake, monkeypatch):
    monkeypatch.setattr(AN, "BANK_WAIT_S", 0.3)
    held = AN.bank_data(P, sel("Wells"))
    out = []

    def other(name):
        try:
            out.append(AN.bank_data(P, sel(name))[0]["rows"][0])
        except AN.LenderBusy:
            out.append("busy")
    th = [threading.Thread(target=other, args=(n,)) for n in ("Chase", "BofA", "Chase", "Wells")]
    for t in th:
        t.start()
    for t in th:
        t.join(20)
    assert not any(t.is_alive() for t in th)
    assert sorted(out) == ["Wells", "busy", "busy", "busy"] and fake["max_alive"] == 1
    assert not AN._bank_extract.locked() and not AN._bank_switching
    del held


def test_a_failed_extraction_leaves_no_stuck_state(fake):
    fake["fail"].add("Bad")
    with pytest.raises(RuntimeError):
        AN.bank_data(P, sel("Bad"))
    assert not AN._bank_switching
    assert AN.bank_data(P, sel("Wells"))[0]["rows"][0] == "Wells"


def test_cached_lender_is_served_without_waiting_or_extracting(fake):
    AN.bank_data(P, sel("Wells"))
    n = len(fake["extractions"])
    t = time.monotonic()
    for _ in range(100):
        AN.bank_data(P, sel("Wells"))
    assert len(fake["extractions"]) == n and time.monotonic() - t < 0.5


def test_exact_requests_for_different_lenders_never_wait_on_each_other(fake, monkeypatch):
    """Lock order (stress run 2026-12-10: a 120 s wait per request): the exact loan-age gate is always taken BEFORE a
    lender's records, so a section, an industry view and a CSV for different lenders queue without a circular wait."""
    base = {"criteria": {"as_of": "2026-09-30"}, "bank": {"full": {"total": {"industry": []}}}, "empty": False}
    monkeypatch.setattr(AN, "compute", lambda *a, **k: base)
    monkeypatch.setattr(AN.HZ, "select_disclosed", lambda rows, h: ([{"NaicsDescription": r} for r in rows], {}))
    who = lambda rows: rows[0]["NaicsDescription"]
    monkeypatch.setattr(AN.EX, "section", lambda rows, *a, **k: (time.sleep(0.05), {"who": who(rows)})[1])
    monkeypatch.setattr(AN.EX, "lender", lambda rows, *a, **k: (time.sleep(0.05), {"industry": {who(rows): who(rows)},
                                                                                     "na_loans": 0})[1])
    monkeypatch.setattr(AN.EX, "describe", lambda *a: "")
    monkeypatch.setattr(AN.EX, "industry_rows", lambda groups, m: list(groups))
    monkeypatch.setattr(AN.EX, "sba", lambda *a, **k: {})
    monkeypatch.setattr(AN.EX.POP, "release_table", lambda folder: None)
    monkeypatch.setattr(AN.GB, "periods", lambda: {P: "folder"})
    monkeypatch.setattr(AN.GB, "period_date", lambda p: None)
    monkeypatch.setattr(AN, "BANK_WAIT_S", 2)
    AN._exact_cache.clear()
    before, errors = AN.bank_stats["wait_timeouts"], []

    def user(i):
        for n in range(8):
            name = ["Wells", "BofA", "Chase"][(i + n) % 3]
            kind = (i + n) % 3
            if kind == 0:
                r = AN.exact_section(P, sel(name), 350000, {"filter": False}, "all", bool(n % 2))
                ok = r["who"] == name
            elif kind == 1:
                ok = AN.exact_industries(P, sel(name), None, "cpr") == [name]
            else:
                ok = AN.exact_tables(P, sel(name), None)["lender"]["industry"] == {name: name}
            if not ok:
                errors.append((i, n, name))

    monkeypatch.setattr(AN.HZ, "key", lambda h: ("h",))
    t0 = time.monotonic()
    th = [threading.Thread(target=user, args=(i,)) for i in range(6)]
    for t in th:
        t.start()
    for t in th:
        t.join(60)
    assert not any(t.is_alive() for t in th) and not errors
    assert AN.bank_stats["wait_timeouts"] == before and time.monotonic() - t0 < 15   # no circular wait, no refusal
    assert fake["max_alive"] == 1


def test_the_app_answers_a_refusal_with_a_retryable_503(monkeypatch):
    """The 503 the analyst (and the load test) sees: JSON for the card's fetches, the error page otherwise; Retry-After."""
    from fastapi.testclient import TestClient
    from webapp import app as A, generator_bridge as GB
    try:
        GB.resolve(P, "United Business Bank", "CA", "57716")
    except Exception:                                               # noqa: BLE001
        pytest.skip("release data not available")
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    def busy(*a, **k):
        raise AN.LenderBusy("The server is busy with another lender's loan records (memory protection). Retry.")
    monkeypatch.setattr(AN, "bank_data", busy)
    for c in (AN._result_cache, AN._exact_cache, AN._cre_cache):
        c.clear()
    client = TestClient(A.app)
    q = {"period": P, "name": "United Business Bank", "state": "CA", "cert": "57716"}
    r = client.get("/dashboard/exact-loan-age/industries", params=dict(q, m="cpr"))
    assert r.status_code == 503 and r.headers["retry-after"] == "30" and r.json()["retryable"] is True
    r = client.get("/dashboard", params=q)
    assert r.status_code == 503 and r.headers["retry-after"] == "30" and "memory protection" in r.text
    AN._result_cache.clear()
