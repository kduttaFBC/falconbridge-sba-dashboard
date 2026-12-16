"""Stream D: bank CRE / Non-CRE split, APPROVED at 120 months by FalconBridge on 8 December 2026 (180: exploratory only).

  * one shared classifier (benchmark.is_cre), identical to the benchmark's 120-month CRE flag on edge cases;
  * settings: CRE_TERM_MONTHS = 120; FBX_CRE_TERM_MONTHS read only with the pending switch (then 120 or 180, else
    refuses to start); with the pending switch off it is ignored, whatever its value;
  * kill switch (FBX_APPROVED_METHODOLOGY=0): payloads, dashboard and Compare Lenders pages, audit downloads, saved
    analyses and benchmark cache files identical to the code at 6e99148 (run from a `git archive` in a subprocess);
  * approved: bank Non-CRE + CRE = total; 180 months changes classification only for terms 121-180; the SBA groups at
    120 are the existing benchmark groups; saved analyses and audit downloads keep the confirmed figures.
Temporary application data only (conftest.py)."""
import csv
import json
import os
import re
import subprocess
import sys
import tarfile
import io
from pathlib import Path

import pytest
import newest_first                    # noqa: E402 - tests/newest_first.py (approved year order)
import f006_baseline                   # noqa: E402 - tests/f006_baseline.py (F-006 equivalent populations)

from webapp import analysis as AN
from webapp import generator_bridge as GB
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
BASE_COMMIT = "6e99148"   # e2da3f8 (production) + the Prepayments By-industry year selector
P = "20260630"
US_METRO = ("US Metro Bank", "CA", "58310")
FINWISE = ("FinWise Bank", "UT", "35323")
B, C, TA = GB.B, GB.GC, GB.TA
has_release = (ROOT / "source_data" / P).exists()
needs_release = pytest.mark.skipif(not has_release, reason="release folder absent")


# ------------------------------------------------------------------ classifier and settings
EDGE = [0, 0.0, None, "", "   ", "abc", "0", "120", 120, 120.0, "120.0", 121, "121", 180, "180", 181, "181", 240, 1]


def _old_rule(term):
    """The benchmark's rule as written at fe09d16: (_num(TermInMonths) or 0) > 120, blank -> 0."""
    if isinstance(term, str):
        term = term.strip()
        term = float(term) if term else None
    return (term or 0) > C.BENCHMARK_CRE_MIN_TERM


def test_classifier_identical_to_benchmark_flag_at_120():
    for t in EDGE:
        if t == "abc":                                     # the benchmark never sees text (it would raise); bank: Non-CRE
            assert B.is_cre(t) is False
            continue
        assert B.is_cre(t) == _old_rule(t) == B.is_cre(t, 120), t
    assert [B.is_cre(t) for t in (0, "", None, 120, 121, 180, 181)] == [False, False, False, False, True, True, True]


def test_180_changes_only_terms_121_to_180():
    for t in list(range(0, 400)) + EDGE:
        n = B.term_months(t)
        changed = B.is_cre(t, 120) != B.is_cre(t, 180)
        assert changed == (120 < n <= 180), t
    assert [B.is_cre(t, 180) for t in (0, "", 120, 121, 180, 181)] == [False, False, False, False, False, True]


def test_invalid_threshold_refused():
    for bad in (0, 119, 121, 150, 179, 181, 240, "120"):
        with pytest.raises(ValueError):
            B.is_cre(130, bad)
    for bad in ("150", "0", "abc", "120.0", "-120", "181"):
        with pytest.raises(SystemExit) as e:
            settings.parse_cre_term(bad)
        assert "must be 120 or 180 months" in str(e.value)
    assert settings.parse_cre_term("120") == 120 and settings.parse_cre_term("180") == 180
    assert settings.parse_cre_term("") == 120
    assert settings.CRE_TERM_CHOICES == C.CRE_TERM_CHOICES == (120, 180)
    env = dict(os.environ, FBX_CRE_TERM_MONTHS="150", FBX_ENABLE_PENDING_METHODOLOGY="1")
    r = subprocess.run([sys.executable, "-c", "import webapp.settings"], cwd=ROOT, env=env, capture_output=True,
                       text=True)
    assert r.returncode != 0 and "must be 120 or 180 months" in r.stderr and "was not started" in r.stderr
    env = dict(os.environ, FBX_CRE_TERM_MONTHS="150", FBX_ENABLE_PENDING_METHODOLOGY="0")   # not read: starts, 120
    r = subprocess.run([sys.executable, "-c", "import webapp.settings as s; print(s.CRE_TERM_MONTHS)"], cwd=ROOT,
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.split() == ["120"], r.stderr


def test_switch_defaults_and_cre_threshold():
    keys = ("FBX_ENABLE_PENDING_METHODOLOGY", "FBX_APPROVED_METHODOLOGY", "FBX_CRE_TERM_MONTHS")
    env = {k: v for k, v in os.environ.items() if k not in keys}
    code = "import webapp.settings as s; print(s.APPROVED_METHODOLOGY, s.ENABLE_PENDING_METHODOLOGY, s.CRE_TERM_MONTHS)"
    run = lambda **kw: subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,  # noqa: E731
                                      env=dict(env, **kw)).stdout.split()
    assert run() == ["True", "False", "120"]
    assert run(FBX_CRE_TERM_MONTHS="180") == ["True", "False", "120"]          # not approved, not read
    assert run(FBX_ENABLE_PENDING_METHODOLOGY="1", FBX_CRE_TERM_MONTHS="180") == ["True", "True", "180"]
    assert run(FBX_APPROVED_METHODOLOGY="0") == ["False", "False", "120"]
    assert settings.CRE_TERM_APPROVED == 120


# ------------------------------------------------------------------ code at 6e99148 (subprocess)
@pytest.fixture(scope="module")
def old_tree(tmp_path_factory):
    d = tmp_path_factory.mktemp("c6e99148")
    raw = subprocess.run(["git", "-C", str(ROOT), "archive", BASE_COMMIT], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
        t.extractall(d, filter="data")
    # F-006 (15 December 2026): the older code runs on an isolated copy of the release(s) without the loans paid in
    # full or charged off before their first disbursement (tests/f006_baseline.py; the FOIA files are not modified)
    removed = f006_baseline.link_tree(d, ROOT, [P])
    assert all(n == 641 for n in removed.values()), removed
    newest_first.apply_tree(d)          # + the approved newest-first year presentation only (tests/newest_first.py)
    return d


def _run_old(old_tree, code):
    env = {k: v for k, v in os.environ.items() if k not in ("FBX_ENABLE_PENDING_METHODOLOGY", "FBX_CRE_TERM_MONTHS",
                                                             "FBX_APPROVED_METHODOLOGY")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    r = subprocess.run([sys.executable, "-c", code], cwd=old_tree, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]
    out = r.stdout.strip().splitlines()[-1]
    for d in {str(old_tree.resolve()), str(old_tree)}:      # the checkout path itself is not an output difference
        out = out.replace(json.dumps(d)[1:-1], json.dumps(str(ROOT))[1:-1])
    return json.loads(out)


# ------------------------------------------------------------------ benchmark caches (synthetic release, both codes)
HEAD = ["AsOfDate", "BorrName", "BankName", "BankState", "LocationID", "BankFDICNumber", "BankCity", "BankStreet",
        "Subprogram", "ApprovalDate", "ApprovalFiscalYear", "FirstDisbursementDate", "GrossApproval",
        "TermInMonths", "NaicsDescription", "LoanStatus", "PaidInFullDate", "ChargeOffDate", "GrossChargeOffAmount"]


def _synthetic_release(folder):
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    terms = ["0", "", "120", "121", "180", "181", "240", "60", "120.0", "300"]
    for i in range(60):
        t = terms[i % len(terms)]
        status = ["P I F", "CHGOFF", "EXEMPT", "CANCLD", "PURCH(NOT C/O)", "LIQUID"][i % 6]
        rows.append(["06/30/2026", f"B{i}", "Bank X", "CA", "1", "1", "City", "Street", "Guaranty", "2015-03-01", str(1998 + i % 25),
                     "" if i % 13 == 0 else f"{2000 + i % 26}-05-01", str(100000 + 37500 * i), t,
                     ["Retail", "Hotels", ""][i % 3], status, "2020-01-01" if status == "P I F" else "",
                     "2019-06-01" if status == "CHGOFF" else "", "12345" if status == "CHGOFF" else "0"])
    with open(folder / "FOIA - 7a(FY2020-Present).csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEAD)
        w.writerows(rows)
    return rows


def test_benchmark_cache_files_byte_identical_to_6e99148(old_tree, tmp_path, monkeypatch):
    """The benchmark caches of the candidate equal those of 6e99148 for an equivalent loan population: 6e99148 reads a
    copy of the synthetic release without its F-006 loans (paid in full / charged off before disbursement), the
    candidate reads the release itself. The cache CONTENTS are compared (decoded); the documented differences are the
    cache version (F-006 re-versioning), the file signature, the records read and the F-006 exclusion count."""
    rel = tmp_path / "rel" / "20991231"
    _synthetic_release(rel)
    relf = tmp_path / "relf" / "20991231"
    n_ex = f006_baseline._filter_release(rel, relf)
    assert n_ex > 0                                         # the synthetic release holds such loans
    old_cache, new_cache = tmp_path / "old_cache", tmp_path / "new_cache"
    dump = """
from array import array
def plain(v):
    return v.tolist() if isinstance(v, array) else v
"""
    old = _run_old(old_tree, f"""
import sys, json; sys.path.insert(0, "bank_workbook_generator")
import config as C; from pathlib import Path
C.CACHE_DIR = Path({str(old_cache)!r})
import benchmark as B
{dump}
B.aggregate({str(relf)!r}, progress=lambda *_: None)
B.aggregate({str(relf)!r}, progress=lambda *_: None, threshold=500000)
pop = B.population({str(relf)!r}, progress=lambda *_: None)
print(json.dumps({{"files": sorted(p.name for p in C.CACHE_DIR.iterdir()),
                  "agg": json.loads((C.CACHE_DIR / "benchmark_20991231.json").read_text()),
                  "pop": {{k: plain(v) for k, v in pop.items() if k != "signature"}}}}))""")
    monkeypatch.setattr(C, "CACHE_DIR", new_cache)
    monkeypatch.setattr(B, "_POPULATIONS", {})
    monkeypatch.setattr(B, "_TERMBANDS", {})
    B.aggregate(str(rel), progress=lambda *_: None)
    d500 = B.aggregate(str(rel), progress=lambda *_: None, threshold=500000)
    assert old["files"] == sorted(p.name for p in new_cache.iterdir()) == ["benchmark_20991231.json",
                                                                           "benchmark_population_20991231.bin"]
    excl = "excluded: " + GB.S.DATE_ORDER_REASON
    gone = [r for r in _rows(rel) if f006_baseline.excluded_by_f006(r)]
    early = sum(1 for r in gone if not r["ApprovalFiscalYear"] or float(r["ApprovalFiscalYear"]) < 2000)
    n_bench = len(gone) - early                 # benchmark.population tests the FY2000 start first
    fy_key = "excluded: ApprovalFiscalYear before benchmark start"

    def same_counts(new, old_):
        for k in set(new) | set(old_):
            if k == "records":
                assert new[k] - old_[k] == n_ex, k
            elif k == fy_key:
                assert new[k] - old_.get(k, 0) == early, k
            elif k == excl:
                assert new[k] == n_bench and k not in old_
            else:
                assert new.get(k) == old_.get(k), k
    agg_new = json.loads((new_cache / "benchmark_20991231.json").read_text())
    agg_old = old["agg"]
    assert (agg_old["version"], agg_new["version"]) == (2, 3)                       # F-006 re-versioning
    for k in set(agg_new) | set(agg_old):
        if k in ("version", "signature"):
            continue
        if k == "counts":
            same_counts(agg_new[k], agg_old[k])
        else:
            assert agg_new.get(k) == agg_old.get(k), k
    pop_new = B.population(str(rel), progress=lambda *_: None)
    for k, v in old["pop"].items():
        got = pop_new[k].tolist() if hasattr(pop_new[k], "tolist") else pop_new[k]
        if k == "counts":
            same_counts(got, v)
        else:
            assert json.loads(json.dumps(got)) == v, k
    # classifier = the cached CRE bit on every loan
    pop = B.population(str(rel), progress=lambda *_: None)
    included = [r for r in _rows(rel) if r["ApprovalFiscalYear"] and float(r["ApprovalFiscalYear"]) >= 2000
                and r["LoanStatus"] != "CANCLD" and r["FirstDisbursementDate"] and not f006_baseline.excluded_by_f006(r)]
    assert len(included) == len(pop["flags"]) > 20
    assert [bool(f & 1) for f in pop["flags"]] == [B.is_cre(r["TermInMonths"]) for r in included]
    # flag on, 120: exactly aggregate(), no new file; 180: a NEW term-band file only, existing files untouched
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in new_cache.iterdir()}
    assert B.aggregate_cre(str(rel), progress=lambda *_: None, threshold=500000, months=120) == d500
    assert {p.name for p in new_cache.iterdir()} == set(before)
    d180 = B.aggregate_cre(str(rel), progress=lambda *_: None, threshold=500000, months=180)
    after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in new_cache.iterdir()}
    assert set(after) - set(before) == {"benchmark_termband_20991231.bin"}
    assert all(after[n] == before[n] for n in before)
    cre180 = sum(1 for r in included if B.term_months(r["TermInMonths"]) > 180)
    assert sum(r[4] for r in d180["rows"] if r[3] == "CRE") == cre180
    assert sum(r[4] for r in d500["rows"] if r[3] == "CRE") == sum(1 for r in included if B.is_cre(r["TermInMonths"]))
    agg = lambda d: {k: [sum(x) for x in zip(*[r[4:] for r in d["rows"] if r[2] == k])] for k in ("Standard", "Small")}
    assert agg(d180) == agg(d500) and cre180 > 0                                   # size groups unchanged
    # the term-band file is reloaded (not rebuilt) and checked against the population
    monkeypatch.setattr(B, "_TERMBANDS", {})
    assert B.term_bands(str(rel), progress=lambda *_: None).tolist() == [
        2 if B.is_cre(r["TermInMonths"], 180) else 1 if B.is_cre(r["TermInMonths"]) else 0 for r in included]


def _rows(rel):
    with open(next(rel.glob("FOIA*.csv")), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------ kill switch: identical to 6e99148 (real release)
OLD_VIEWS = """
import sys, json, os, re
from io import BytesIO
from fastapi.testclient import TestClient
from webapp import app as A, analysis as AN, generator_bridge as GB
from openpyxl import load_workbook
P = %(P)r
c = TestClient(A.app)
def norm(t):
    return t.replace(A.FORM_TOKEN, "TOKEN")
def book(r):
    wb = load_workbook(BytesIO(r.content))
    return {ws.title: [[str(v) for v in row] for row in ws.iter_rows(values_only=True) if row and row[0] != "Generated"]
            for ws in wb}
out = {}
sel = GB.resolve(P, *%(UM)r)
h10 = AN.horizon(P, "10y")
out["payload_full"] = json.loads(json.dumps(AN.compute(P, sel, 350000), default=str))
out["payload_10y"] = json.loads(json.dumps(AN.compute(P, sel, 500000, h10), default=str))
q = dict(period=P, name=%(UM)r[0], state="CA", cert="58310", threshold="350,000")
out["dashboard"] = norm(c.get("/dashboard", params=dict(q, tab="benchmark")).text)
out["dashboard_10y"] = norm(c.get("/dashboard", params=dict(q, horizon="10y", threshold="500,000")).text)
L = ["CA|58310|US Metro Bank", "UT|35323|FinWise Bank"]
out["compare"] = norm(c.get("/compare", params=[("period", P), ("threshold", "350000"), ("tab", "benchmark")] + [("l", x) for x in L]).text)
out["audit_benchmark"] = book(c.get("/dashboard/audit.xlsx", params=dict(q, section="benchmark")))
out["audit_headline"] = book(c.get("/dashboard/audit.xlsx", params=dict(q, section="headline")))
print(json.dumps(out, default=str))
"""


@pytest.fixture(scope="module")
def old_views(old_tree):
    return _run_old(old_tree, OLD_VIEWS % {"P": P, "UM": US_METRO})


def _client():
    from fastapi.testclient import TestClient
    from webapp import app as A
    return A, TestClient(A.app)


def _book(r):
    from io import BytesIO
    from openpyxl import load_workbook
    assert r.status_code == 200, r.text[:300]
    wb = load_workbook(BytesIO(r.content))
    return {ws.title: [[str(v) for v in row] for row in ws.iter_rows(values_only=True) if row and row[0] != "Generated"]
            for ws in wb}


def _j(p):
    return json.loads(json.dumps(p, default=str))


Q = dict(period=P, name=US_METRO[0], state="CA", cert="58310", threshold="350,000")
LENDERS = ["CA|58310|US Metro Bank", "UT|35323|FinWise Bank"]


def _views(client, A):
    norm = lambda t: t.replace(A.FORM_TOKEN, "TOKEN")
    return {"dashboard": norm(client.get("/dashboard", params=dict(Q, tab="benchmark")).text),
            "dashboard_10y": norm(client.get("/dashboard", params=dict(Q, horizon="10y", threshold="500,000")).text),
            "compare": norm(client.get("/compare", params=[("period", P), ("threshold", "350000"), ("tab", "benchmark")]
                                       + [("l", x) for x in LENDERS]).text),
            "audit_benchmark": _book(client.get("/dashboard/audit.xlsx", params=dict(Q, section="benchmark"))),
            "audit_headline": _book(client.get("/dashboard/audit.xlsx", params=dict(Q, section="headline")))}


@needs_release
def test_kill_switch_identical_to_6e99148(old_views, monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    sel = GB.resolve(P, *US_METRO)
    # equivalent loan populations (6e99148 on the release without the F-006 loans); intentional F-006 differences
    # are asserted exactly by tests/f006_baseline.py
    F6 = f006_baseline
    F6.same_payload(_j(AN.compute(P, sel, 350000)), old_views["payload_full"])
    F6.same_payload(_j(AN.compute(P, sel, 500000, AN.horizon(P, "10y"))), old_views["payload_10y"])
    A, client = _client()
    new = _views(client, A)
    for k in ("dashboard", "dashboard_10y", "compare"):
        assert F6.norm_page(new[k]) == F6.norm_page(old_views[k]), k
    for k in ("audit_benchmark", "audit_headline"):
        F6.same_book(new[k], old_views[k])
    assert "Bank: not split by loan term" in new["dashboard"] and "provisional_cre" not in new["dashboard"]


@needs_release
@pytest.mark.parametrize("months", [120, 180])
def test_approved_saved_and_audit_keep_confirmed_figures(old_views, monkeypatch, months):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", months != 120)      # 180: exploratory only
    monkeypatch.setattr(settings, "CRE_TERM_MONTHS", months)
    A, client = _client()
    sel = GB.resolve(P, *US_METRO)
    assert "provisional_cre" in AN.compute(P, sel, 350000)
    f006_baseline.same_payload(_j(AN.compute(P, sel, 350000, provisional=False)), old_views["payload_full"])
    new = _views(client, A)
    f006_baseline.same_book(new["audit_benchmark"], old_views["audit_benchmark"])    # audit downloads unchanged
    f006_baseline.same_book(new["audit_headline"], old_views["audit_headline"])
    assert new["dashboard"] != old_views["dashboard"]
    want = "Methodology confirmed by FalconBridge, 8 December 2026: CRE = loan term over 120 months" if months == 120 \
        else "Provisional — exploratory settings"
    assert want in new["dashboard"]
    # saved analysis: the POST /analyses route stores the confirmed payload only
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "0" * 32})
    r = client.post("/analyses", data=dict(Q, token=A.FORM_TOKEN, view="both"), follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    from webapp import saved as SV
    rec = SV.load(r.headers["location"].rsplit("/", 1)[1])
    f006_baseline.same_payload(_j(rec["payload"]), old_views["payload_full"])
    assert "provisional_cre" not in json.dumps(rec)
    with pytest.raises(ValueError):
        AN.saved_payload(AN.compute(P, sel, 350000))


# ------------------------------------------------------------------ approved: the bank split
ADDITIVE = ("loans", "orig", "guar", "unguar", "active", "active_orig", "chgoff", "chgoff_orig", "chgoff_amt",
            "pif_orig", "purch_orig", "age_loans", "age_excluded")


@needs_release
@pytest.mark.parametrize("h", [None, "10y"])
def test_approved_bank_groups_sum_to_total(monkeypatch, h):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "CRE_TERM_MONTHS", 120)
    sel = GB.resolve(P, *US_METRO)
    p = AN.compute(P, sel, 350000, AN.horizon(P, h) if h else None)
    base = AN.compute(P, sel, 350000, AN.horizon(P, h) if h else None, provisional=False)
    full_delta = AN._extend_cre(base, P, sel, 350000, AN.horizon(P, h) if h else AN.horizon(P), 120)
    assert "industry" not in p["bank"]["fy2000"]["cre"] and full_delta["bank"]["fy2000"]["cre"]["industry"]
    for hist in ("full", "fy2000"):
        bk = p["bank"][hist]
        for part in ("total", "date_exceptions"):
            for k in ADDITIVE:
                assert abs(bk["noncre"][part][k] + bk["cre"][part][k] - bk["total"][part][k]) < 1e-6, (hist, part, k)
        for kind in ("vintage", "industry", "subprogram"):
            # FY2000-onward Non-CRE / CRE industry rows are not kept in the cache (memory): checked on the delta itself
            src = (full_delta["bank"][hist] if kind == "industry" and hist == "fy2000" else bk)
            for a_, b_, t_ in zip(src["noncre"][kind], src["cre"][kind], bk["total"][kind]):
                for k in ADDITIVE:
                    assert abs(a_[k] + b_[k] - t_[k]) < 1e-6, (hist, kind, k)
        for g in ("total", "above", "below"):                 # confirmed groups unchanged
            assert _j(bk[g]) == _j(base["bank"][hist][g])
    for g in ("total", "above", "below"):
        assert _j(p["benchmark"][g]) == _j(base["benchmark"][g])
    # SBA groups at 120 under the flag = the existing benchmark groups exactly (only the label shows the threshold)
    for g, name in (("noncre", "Non-CRE (term <= 10 yrs)"), ("cre", "CRE (term > 10 yrs)")):
        assert p["benchmark"][g]["name"] == name
        assert _j({**p["benchmark"][g], "name": None}) == _j({**base["benchmark"][g], "name": None})
    tiles = {d["group"]: d for d in p["default_line"]}
    assert tiles["cre"]["bank_loans"] == p["bank"]["fy2000"]["cre"]["total"]["loans"] and tiles["cre"]["provisional"]
    assert p["provisional_cre"]["disclosure"] == ("CRE / Non-CRE is a term proxy (TermInMonths > 120 = CRE), not "
                                                 "collateral data; 120-month and 0-month terms are Non-CRE")
    assert p["provisional_cre"]["label"] == ("Methodology confirmed by FalconBridge, 8 December 2026: CRE = loan term "
                                            "over 120 months") and p["provisional_cre"]["approved"]
    assert {"noncre", "cre"} <= set(p["insights"]["groups"])
    assert any(l["label"] == "Loan term" for l in p["insights"]["groups"]["total"]["lines"])
    assert not any("provisional" in l["label"].lower() for g in p["insights"]["groups"].values() for l in g["lines"])


@needs_release
def test_threshold_180_moves_only_terms_121_to_180(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    sel = GB.resolve(P, *US_METRO)
    out = {}
    for m in (120, 180):
        monkeypatch.setattr(settings, "CRE_TERM_MONTHS", m)
        out[m] = AN.compute(P, sel, 350000)
    ext, _ = AN.bank_data(P, sel)
    moved = [r for r in ext["rows"] if TA.in_fy2000(r) and 120 < B.term_months(r["TermInMonths"]) <= 180]
    for r in ext["rows"]:
        assert (TA.is_cre(r, 120) != TA.is_cre(r, 180)) == (120 < B.term_months(r["TermInMonths"]) <= 180)
    a, b = out[120]["bank"]["fy2000"], out[180]["bank"]["fy2000"]
    assert b["noncre"]["total"]["loans"] - a["noncre"]["total"]["loans"] == len(moved) > 0
    assert a["cre"]["total"]["loans"] - b["cre"]["total"]["loans"] == len(moved)
    assert out[180]["provisional_cre"]["names"] == {"noncre": "Non-CRE (term <= 15 yrs)", "cre": "CRE (term > 15 yrs)"}
    assert "TermInMonths > 180 = CRE" in out[180]["provisional_cre"]["disclosure"]
    assert "180-month and 0-month terms are Non-CRE" in out[180]["provisional_cre"]["disclosure"]
    sa, sb = out[120]["benchmark"], out[180]["benchmark"]
    assert sa["noncre"]["total"]["loans"] + sa["cre"]["total"]["loans"] == \
        sb["noncre"]["total"]["loans"] + sb["cre"]["total"]["loans"] == sa["total"]["total"]["loans"]
    assert sb["cre"]["total"]["loans"] < sa["cre"]["total"]["loans"]


@needs_release
def test_dashboard_and_compare_show_bank_split(monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "CRE_TERM_MONTHS", 180)
    A, client = _client()
    r = client.get("/dashboard", params=dict(Q, tab="benchmark"))
    assert r.status_code == 200
    t = r.text
    assert "Bank: not split by loan term" in t                 # the JS fallback string stays for legacy payloads
    assert 'id="cre-note"' in t and 'id="t-cresplit"' in t and "CRE (term &gt; 15 yrs)" in t
    assert "The bank is not split by loan term in FalconBridge's method" not in t
    assert "TermInMonths &gt; 180 = CRE" in t
    from webapp import compare as CMP
    r = client.get("/compare", params=[("period", P), ("threshold", "350000"), ("tab", "benchmark")]
                   + [("l", x) for x in LENDERS])
    assert r.status_code == 200
    assert 'data-cat="noncre"' in r.text and 'data-cat="cre"' in r.text and 'id="cre-provisional"' in r.text
    assert "disabled title=\"FalconBridge's method does not split" not in r.text
    for name, state, cert in (US_METRO, FINWISE):
        p = AN.compute(P, GB.resolve(P, name, state, cert, None), 350000)
        rows = CMP.bench_rows(p)
        assert rows["cre"]["bank_loans"] == p["bank"]["fy2000"]["cre"]["total"]["loans"]
        assert rows["cre"]["measures"]["cum_def"]["actual"] in r.text
    assert CMP.bench_groups([]) == CMP.BENCH_GROUPS
