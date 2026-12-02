"""Client requests of 2026-12-01, Workstream B (Excel performance; no workbook content may change): the release-level
disk cache of the SBA benchmark population (exact round trip, invalidation, truncation, atomic concurrent writes,
bounded files); the per-generation memo of the date-control formula rewriting; the template status table read once.
The full before/after workbook comparison is in acceptance/data_quality/reports/client_requests_20261201."""
import threading
from collections import Counter
from pathlib import Path

import pytest

from webapp import analysis as AN
from webapp import generator_bridge as GB

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / P).exists(), reason="release folder absent")
B, TA, C = GB.B, GB.TA, GB.GC
LENDERS = {"boh": ("Bank of Hope", "CA", "26610"), "metro": ("US Metro Bank", "CA", "58310"),
           "grass": ("Grasshopper Bank National Association", "NY", "59113")}


def activity(key, kind="full", threshold=350000):
    sel = GB.resolve(P, *LENDERS[key])
    return AN.compute(P, sel, threshold, AN.horizon(P, kind))["activity"]


def horizon_rows(key, kind):
    sel = GB.resolve(P, *LENDERS[key])
    ext, _ = AN.bank_data(P, sel)
    return GB.HZ.select_disclosed(ext["rows"], AN.horizon(P, kind))[0]


# ------------------------------------------------------------------------------------------------ B: population cache
@pytest.fixture(scope="module")
def scanned():
    folder = GB.periods()["20260630"]
    B._POPULATIONS.clear()
    return folder, B.population(folder, progress=lambda *_: None)


@pytest.fixture
def cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CACHE_DIR", tmp_path)
    return tmp_path


def test_population_cache_round_trip_is_exact(scanned, cache_dir):
    folder, pop = scanned
    B.store_population_cache(folder, pop)
    got = B.load_population_cache(folder, pop["signature"])
    assert got is not None and set(got) == set(pop)
    for k in pop:
        assert got[k] == pop[k], k
    for t, w in ((350000, None), (0, None), (1000000, None), (350000, (737000, 740000))):
        assert B.group(got, t, w) == B.group(pop, t, w)


def test_population_cache_is_used_by_population(scanned, cache_dir, monkeypatch):
    folder, pop = scanned
    B.store_population_cache(folder, pop)
    B._POPULATIONS.clear()
    monkeypatch.setattr(B, "_reader", lambda *a: (_ for _ in ()).throw(AssertionError("release was re-read")))
    assert B.population(folder, progress=lambda *_: None)["counts"] == pop["counts"]
    B._POPULATIONS.clear()


def test_population_cache_rejects_stale_truncated_or_padded_files(scanned, cache_dir):
    folder, pop = scanned
    B.store_population_cache(folder, pop)
    path = B._pop_cache_path(folder)
    stale = [pop["signature"][0]] + [[n, s + 1, m] for n, s, m in pop["signature"][1:]]
    assert B.load_population_cache(folder, stale) is None                       # a source file changed
    raw = path.read_bytes()
    path.write_bytes(raw[:-10])
    assert B.load_population_cache(folder, pop["signature"]) is None             # truncated
    path.write_bytes(raw + b"x")
    assert B.load_population_cache(folder, pop["signature"]) is None             # trailing bytes
    path.write_bytes(b"not json\n")
    assert B.load_population_cache(folder, pop["signature"]) is None             # unreadable


def test_population_cache_concurrent_writers_leave_one_complete_file(scanned, cache_dir):
    folder, pop = scanned
    ts = [threading.Thread(target=B.store_population_cache, args=(folder, pop)) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert [p.name for p in cache_dir.iterdir()] == [B._pop_cache_path(folder).name]
    assert B.load_population_cache(folder, pop["signature"])["counts"] == pop["counts"]


def test_population_cache_is_bounded(cache_dir):
    import os
    import time
    for i in range(7):
        f = cache_dir / f"benchmark_population_2026010{i}.bin"
        f.write_bytes(b"x")
        os.utime(f, (time.time() - 100 + i, time.time() - 100 + i))
    old_tmp = cache_dir / "benchmark_population_x.bin.1.a.tmp"
    old_tmp.write_bytes(b"x")
    os.utime(old_tmp, (time.time() - 7200, time.time() - 7200))
    new_tmp = cache_dir / "benchmark_population_x.bin.2.b.tmp"
    new_tmp.write_bytes(b"x")
    B.prune_population_cache()
    left = sorted(p.name for p in cache_dir.glob("*.bin"))
    assert len(left) == B.POP_CACHE_KEEP and left[-1] == "benchmark_population_20260106.bin"
    assert not old_tmp.exists() and new_tmp.exists()              # an in-progress write is never removed
    just_written = cache_dir / "benchmark_population_20250101.bin"     # oldest mtime, but the file just written
    just_written.write_bytes(b"x")
    os.utime(just_written, (time.time() - 10000, time.time() - 10000))
    B.prune_population_cache(keep=just_written)
    left = sorted(p.name for p in cache_dir.glob("*.bin"))
    assert len(left) == B.POP_CACHE_KEEP and just_written.name in left


# ------------------------------------------------------------------------------------------------ B: formula memo
def _template_formulas(limit=4000):
    from openpyxl import load_workbook
    wb = load_workbook(C.TEMPLATE_PATH, read_only=True)
    out = []
    for name in ("ChgOffs_byNAICs&ChgOffYr", "CumPrepayments", "ChargeOffsByVintage"):
        for row in wb[name].iter_rows(values_only=True):
            out += [v for v in row if isinstance(v, str) and v.startswith("=")]
            if len(out) >= limit:
                break
    wb.close()
    return out[:limit]


def test_formula_memo_returns_exactly_the_uncached_rewrite():
    """Formulas rewritten with the memo active equal the rewrite without it, call after call."""
    import date_controls as DCM
    formulas = _template_formulas()
    modes = ((True, True), (True, False), (False, True))
    plain = [DCM.add_criteria(f, fd, ev) for f in formulas for fd, ev in modes]
    DCM._MEMO = {}
    try:
        memo = [DCM.add_criteria(f, fd, ev) for f in formulas for fd, ev in modes]
        again = [DCM.add_criteria(f, fd, ev) for f in formulas for fd, ev in modes]
        assert DCM._MEMO                                       # formulas and their arguments were memoised
        assert all(DCM._MEMO[k] == DCM._add_criteria(*k) for k in list(DCM._MEMO)[:2000])
    finally:
        DCM._MEMO = None
    assert memo == plain == again
    assert sum(1 for _, n in plain if n) > 100                 # the sample exercises real rewrites


def test_formula_memo_is_released_and_errors_are_not_cached():
    import date_controls as DCM
    assert DCM._MEMO is None
    with pytest.raises(Exception):
        DCM.apply_grids(None, {})                              # fails inside; the memo must still be released
    assert DCM._MEMO is None
    DCM._MEMO = {}
    try:
        with pytest.raises(DCM.DateControlError):
            DCM.add_criteria("=COUNTIF(FOIA!$AO:$AO,2019)")
        assert not DCM._MEMO
    finally:
        DCM._MEMO = None


# ------------------------------------------------------------------------------------------------ B: status map
def test_status_map_is_read_once_and_returned_as_a_copy(monkeypatch):
    a = TA.status_map_from_template()
    assert a == TA._read_status_map(C.TEMPLATE_PATH)
    monkeypatch.setattr(TA, "_read_status_map", lambda p: (_ for _ in ()).throw(AssertionError("read again")))
    b = TA.status_map_from_template()
    assert a == b and a is not b
    b["X"] = "Y"
    assert "X" not in TA.status_map_from_template()
