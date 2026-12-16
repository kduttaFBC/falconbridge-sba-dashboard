"""R-5 (APPROVED by FalconBridge, 8 December 2026): N/A and missing NAICS excluded from the industry-analysis views and
from the SBA industry comparisons.

  * kill switch (FBX_APPROVED_METHODOLOGY=0): payloads, dashboard pages, audit downloads, saved analyses and static
    assets identical to the code at 6e99148 (= production e2da3f8 + the Prepayments year selector; run from a
    `git archive` of that commit in a subprocess);
  * approved (default): in every scoped view classified + excluded = the portfolio total for loans, gross and every additive
    measure; shares sum to 100% over the chosen denominator; no excluded industry is left in a scoped view;
  * FBX_NAICS_SETTINGS parsing and refusals (read only with the pending switch); saved analyses and audit downloads
    never carry the display variant.
Temporary application data only (conftest.py)."""
import copy
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import newest_first                    # noqa: E402 - tests/newest_first.py (approved year order)
import f006_baseline                   # noqa: E402 - tests/f006_baseline.py (F-006 equivalent populations)

from webapp import analysis as AN
from webapp import generator_bridge as GB
from webapp import naics_exclusion as NX
from webapp import prepayment as PP
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
BASE_COMMIT = "6e99148"     # e2da3f8 (production) + the Prepayments By-industry year selector
P6, P9 = "20260630", "20260930"
US_METRO = ("US Metro Bank", "CA", "58310")
UBB = ("United Business Bank", "CA", "57716")
HOPE = ("Bank of Hope", "CA", "26610")
C = GB.GC
needs_release = pytest.mark.skipif(not ((ROOT / "source_data" / P6).exists() and (ROOT / "source_data" / P9).exists()),
                                   reason="release folders absent")
ENV_KEYS = ("FBX_ENABLE_PENDING_METHODOLOGY", "FBX_APPROVED_METHODOLOGY", "FBX_NAICS_SETTINGS")


def _j(p):
    return json.loads(json.dumps(p, default=str))


def close(a, b):
    return abs((a or 0) - (b or 0)) <= 1e-6 * max(1.0, abs(a or 0), abs(b or 0))


# ------------------------------------------------------------------ switch and settings
def test_switch_definitions_and_defaults():
    src = (ROOT / "webapp" / "settings.py").read_text()
    line = 'ENABLE_PENDING_METHODOLOGY = os.environ.get("FBX_ENABLE_PENDING_METHODOLOGY","0")=="1"\n'
    approved = 'APPROVED_METHODOLOGY = os.environ.get("FBX_APPROVED_METHODOLOGY","1")=="1"\n'
    lines = src.splitlines(keepends=True)
    i = next(i for i, ln in enumerate(lines) if ln.startswith("BANK_CACHE = "))
    assert lines[i + 1] == line and lines[i + 2] == approved                  # one definition of each switch
    assert src.count("ENABLE_PENDING_METHODOLOGY = ") == 1 and src.count("APPROVED_METHODOLOGY = ") == 1
    env = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    code = ("import webapp.settings as s, webapp.naics_exclusion as n, json; "
            "print(s.APPROVED_METHODOLOGY, s.ENABLE_PENDING_METHODOLOGY, json.dumps(n.effective_settings()))")

    def run(**kw):
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=dict(env, **kw), capture_output=True, text=True)
        a, p, cfg = r.stdout.strip().split(" ", 2)
        return a, p, json.loads(cfg)
    assert run() == ("True", "False", NX.DEFAULTS)
    # pending switch off: the exploratory override is not read
    assert run(FBX_NAICS_SETTINGS='{"share_denominator": "total"}') == ("True", "False", NX.DEFAULTS)
    a, p, cfg = run(FBX_ENABLE_PENDING_METHODOLOGY="1", FBX_NAICS_SETTINGS='{"share_denominator": "total"}')
    assert p == "True" and cfg["share_denominator"] == "total"
    assert run(FBX_APPROVED_METHODOLOGY="0")[0] == "False"


def test_settings_defaults_and_overrides():
    assert NX.parse_settings("") == NX.DEFAULTS == {
        "exclude": ["N/A", "missing"], "scope": ["industries_tab", "lending_activity", "prepayment_industry", "insights"],
        "share_denominator": "classified", "benchmark_industry_match": "exclude_na"}
    assert NX.APPROVED_SETTINGS is NX.DEFAULTS
    s = NX.parse_settings('{"exclude": ["missing", "N/A"], "scope": ["insights"], "share_denominator": "total", '
                          '"benchmark_industry_match": "exclude_na"}')
    assert s == {"exclude": ["N/A", "missing"], "scope": ["insights"], "share_denominator": "total",
                 "benchmark_industry_match": "exclude_na"}
    assert NX.parse_settings('{"scope": []}')["scope"] == []
    assert NX.parse_settings('{"exclude": ["N/A"]}')["exclude"] == ["N/A"]


@pytest.mark.parametrize("text", ['[1]', '{"exclud": ["N/A"]}', 'not json', '{"exclude": []}', '{"exclude": "N/A"}',
                                  '{"exclude": ["N/A", "N/A"]}', '{"exclude": ["blank"]}', '{"scope": ["vintages"]}',
                                  '{"share_denominator": "all"}', '{"benchmark_industry_match": "exclude"}',
                                  '{"scope": ["insights", 3]}'])
def test_settings_refused(text):
    with pytest.raises(NX.SettingsError):
        NX.parse_settings(text)


def test_invalid_override_never_stops_start_up_while_pending_off():
    env = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    bad = dict(FBX_NAICS_SETTINGS='{"unknown": 1}', FBX_LOAN_AGE_SETTINGS="not json", FBX_CRE_TERM_MONTHS="150",
               FBX_BENCHMARK_TRIANGLE_SETTINGS="[1]")
    r = subprocess.run([sys.executable, "-c", "import webapp.app"], cwd=ROOT, capture_output=True, text=True,
                       env=dict(env, **bad))
    assert r.returncode == 0, r.stderr[-2000:]
    lines = [ln for ln in r.stderr.splitlines() if ln.startswith("Methodology:")]
    assert len(lines) == 1 and "IGNORED" in lines[0] and all(k in lines[0] for k in bad)
    r = subprocess.run([sys.executable, "-c", "import webapp.app"], cwd=ROOT, capture_output=True, text=True,
                       env=dict(env, FBX_ENABLE_PENDING_METHODOLOGY="1", FBX_NAICS_SETTINGS='{"unknown": 1}'))
    assert r.returncode != 0 and "FBX_NAICS_SETTINGS" in r.stderr and "not started" in r.stderr


def test_excluded_name_definitions():
    d = NX.DEFAULTS
    assert NX.excluded_name("N/A", d) and NX.excluded_name("", d) and NX.excluded_name("  ", d)
    assert NX.excluded_name(None, d)
    assert not NX.excluded_name("n/a", d) and not NX.excluded_name("Hotels (except Casino Hotels) and Motels", d)
    only_na = dict(d, exclude=["N/A"])
    assert NX.excluded_name("N/A", only_na) and not NX.excluded_name("", only_na)
    only_missing = dict(d, exclude=["missing"])
    assert not NX.excluded_name("N/A", only_missing) and NX.excluded_name("", only_missing)
    assert C.NA_SECTOR == "N/A"


def test_reconcile_text():
    t = NX.reconcile_text(37, 12_345_678, 2252, 1_671_808_845, NX.DEFAULTS)
    assert t == ("Excluded from industry analysis: 37 loans, $12.3M (N/A or missing NAICS). Portfolio totals include "
                 "them: 2,252 loans, $1.67B.")
    assert NX.reconcile_text(0, 0, 10, 5e6, NX.DEFAULTS) == ("Excluded from industry analysis: none (no loan has N/A or "
                                                              "missing NAICS). Portfolio totals: 10 loans, $5.0M.")


# ------------------------------------------------------------------ code at 6e99148 (subprocess)
@pytest.fixture(scope="module")
def old_tree(tmp_path_factory):
    d = tmp_path_factory.mktemp("c6e99148")
    raw = subprocess.run(["git", "-C", str(ROOT), "archive", BASE_COMMIT], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
        t.extractall(d, filter="data")
    # F-006 (15 December 2026): the older code runs on an isolated copy of the release(s) without the loans paid in
    # full or charged off before their first disbursement (tests/f006_baseline.py; the FOIA files are not modified)
    removed = f006_baseline.link_tree(d, ROOT, [P6, P9])
    assert all(n == 641 for n in removed.values()), removed
    newest_first.apply_tree(d)          # + the approved newest-first year presentation only (tests/newest_first.py)
    return d


def _run_old(old_tree, code):
    env = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    r = subprocess.run([sys.executable, "-c", code], cwd=old_tree, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]
    out = r.stdout.strip().splitlines()[-1]
    for d in {str(old_tree.resolve()), str(old_tree)}:      # the checkout path itself is not an output difference
        out = out.replace(json.dumps(d)[1:-1], json.dumps(str(ROOT))[1:-1])
    return json.loads(out)


VIEWS = """
import sys, json
from io import BytesIO
from fastapi.testclient import TestClient
from webapp import app as A, analysis as AN, generator_bridge as GB
from openpyxl import load_workbook
c = TestClient(A.app)
norm = lambda t: t.replace(A.FORM_TOKEN, "TOKEN")
def book(r):
    assert r.status_code == 200, r.text[:300]
    wb = load_workbook(BytesIO(r.content))
    return {ws.title: [[str(v) for v in row] for row in ws.iter_rows(values_only=True) if row and row[0] != "Generated"]
            for ws in wb}
out = {}
for key, P, (name, state, cert) in %(CASES)r:
    sel = GB.resolve(P, name, state, cert, None)
    out[key + "_payload_full"] = json.loads(json.dumps(AN.compute(P, sel, 350000), default=str))
    out[key + "_payload_10y"] = json.loads(json.dumps(AN.compute(P, sel, 500000, AN.horizon(P, "10y")), default=str))
    q = dict(period=P, name=name, state=state, cert=cert, threshold="350,000")
    out[key + "_dashboard"] = norm(c.get("/dashboard", params=dict(q, tab="analysis")).text)
    out[key + "_dashboard_activity"] = norm(c.get("/dashboard", params=dict(q, tab="activity")).text)
    out[key + "_dashboard_10y"] = norm(c.get("/dashboard", params=dict(q, horizon="10y", threshold="500,000")).text)
    for s in ("headline", "industries", "activity", "prepayment"):
        out[key + "_audit_" + s] = book(c.get("/dashboard/audit.xlsx", params=dict(q, section=s)))
    out[key + "_loans_na"] = c.get("/dashboard/loans", params=dict(q, dim="industry", value="N/A")).json()
out["compare"] = norm(c.get("/compare", params=[("period", %(P6)r), ("threshold", "350000")]
                                         + [("l", x) for x in ("CA|58310|US Metro Bank", "CA|57716|United Business Bank")]).text)
print(json.dumps(out, default=str))
"""
CASES = [("um", P6, US_METRO), ("ubb", P9, UBB)]


@pytest.fixture(scope="module")
def old_views(old_tree):
    return _run_old(old_tree, VIEWS % {"CASES": CASES, "P6": P6})


def _client():
    from fastapi.testclient import TestClient
    from webapp import app as A
    return A, TestClient(A.app)


def _book(r):
    from openpyxl import load_workbook
    assert r.status_code == 200, r.text[:300]
    wb = load_workbook(io.BytesIO(r.content))
    return {ws.title: [[str(v) for v in row] for row in ws.iter_rows(values_only=True) if row and row[0] != "Generated"]
            for ws in wb}


def _views(client, A):
    norm = lambda t: t.replace(A.FORM_TOKEN, "TOKEN")
    out = {}
    for key, P, (name, state, cert) in CASES:
        q = dict(period=P, name=name, state=state, cert=cert, threshold="350,000")
        out[key + "_dashboard"] = norm(client.get("/dashboard", params=dict(q, tab="analysis")).text)
        out[key + "_dashboard_activity"] = norm(client.get("/dashboard", params=dict(q, tab="activity")).text)
        out[key + "_dashboard_10y"] = norm(client.get("/dashboard", params=dict(q, horizon="10y", threshold="500,000")).text)
        for s in ("headline", "industries", "activity", "prepayment"):
            out[key + "_audit_" + s] = _book(client.get("/dashboard/audit.xlsx", params=dict(q, section=s)))
        out[key + "_loans_na"] = client.get("/dashboard/loans", params=dict(q, dim="industry", value="N/A")).json()
    out["compare"] = norm(client.get("/compare", params=[("period", P6), ("threshold", "350000")]
                                     + [("l", x) for x in ("CA|58310|US Metro Bank", "CA|57716|United Business Bank")]).text)
    return out


@needs_release
def test_kill_switch_identical_to_6e99148(old_views, old_tree, monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", False)
    for key, P, lender in CASES:
        sel = GB.resolve(P, *lender, None)
        # equivalent loan populations (F-006): intentional differences asserted exactly by tests/f006_baseline.py
        f006_baseline.same_payload(_j(AN.compute(P, sel, 350000)), old_views[key + "_payload_full"])
        f006_baseline.same_payload(_j(AN.compute(P, sel, 500000, AN.horizon(P, "10y"))), old_views[key + "_payload_10y"])
    A, client = _client()
    new = _views(client, A)
    assert set(new) <= set(old_views)
    for k in new:
        f006_baseline.same_view(k, new[k], old_views[k])
    assert "provisional_naics" not in new["ubb_dashboard"] and "nx-note" not in new["ubb_dashboard"]
    # static assets (activity.js, CSS) are untouched, except the three vintage-chip rules of the removed Static Pool
    # charts (client request 16 December 2026), asserted line for line
    gone = [b".sp-sel { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 10px; }",
            b".sp-chip .sw { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 5px; vertical-align: baseline; }",
            b".sp-chip.on .sw { box-shadow: 0 0 0 1.5px #fff; }"]
    for f in sorted((ROOT / "webapp" / "static").rglob("*")):
        if f.is_file():
            old = (old_tree / f.relative_to(ROOT)).read_bytes()
            if f.name == "style.css":
                lines = old.split(b"\n")
                assert all(lines.count(g) == 1 for g in gone)
                old = b"\n".join(x for x in lines if x not in gone)
            assert f.read_bytes() == old, f


# ------------------------------------------------------------------ switch on
@pytest.fixture(scope="module")
def payloads():
    out = {}
    for key, P, lender in (("ubb", P9, UBB), ("um", P6, US_METRO), ("hope", P9, HOPE)):
        ext = _ = None                     # release the previous lender's records first (one lender at a time, §9.11.2)
        sel = GB.resolve(P, *lender, None)
        for hk in ("full", "10y"):
            h = AN.horizon(P, hk)
            p = AN.compute(P, sel, 350000, h)
            ext, _ = AN.bank_data(P, sel)
            rows, _ = GB.HZ.select_disclosed(ext["rows"], h)
            out[(key, hk)] = (P, sel, h, p, rows)
    return out


def _build(entry, cfg=NX.DEFAULTS, release=None):
    P, sel, h, p, rows = entry
    from datetime import date
    before = json.dumps(p, default=str)
    d = NX.build(p, rows, date.fromisoformat(p["criteria"]["as_of"]), cfg, release)
    assert json.dumps(p, default=str) == before                   # the cached confirmed payload is never modified
    return p, d


CFGS = [NX.DEFAULTS, dict(NX.DEFAULTS, share_denominator="total"), dict(NX.DEFAULTS, exclude=["N/A"]),
        dict(NX.DEFAULTS, benchmark_industry_match="unchanged")]


@needs_release
@pytest.mark.parametrize("key", [("ubb", "full"), ("ubb", "10y"), ("um", "full"), ("hope", "full"), ("hope", "10y")])
@pytest.mark.parametrize("cfg", CFGS)
def test_switch_on_classified_plus_excluded_equals_portfolio(payloads, key, cfg):
    p, d = _build(payloads[key], cfg)
    V = d["provisional_naics"]["views"]
    assert set(V) == {"industries_tab", "lending_activity", "prepayment_industry", "insights"} | (
        {"benchmark_industry_comparison"} if cfg["benchmark_industry_match"] == "exclude_na" else set())
    for g, rows in d["industry_comparison"].items():                  # Benchmark tab industry comparison
        if cfg["benchmark_industry_match"] == "exclude_na":
            assert rows == [r for r in p["industry_comparison"][g] if not NX.excluded_name(r["name"], cfg)]
        else:
            assert rows is p["industry_comparison"][g]
    tot = p["bank"]["full"]["total"]["total"]
    # Industries tab and Lending Activity table: every additive measure
    for view in ("industries_tab", "lending_activity"):
        rec = V[view]["reconcile"]
        for m in NX.ADDITIVE:
            assert close(rec["classified"][m] + rec["excluded"][m], tot[m]), (view, m)
            assert rec["portfolio"][m] == tot[m]
        rows = V[view]["rows" if view == "industries_tab" else "table_rows"]
        assert not any(NX.excluded_name(r["name"], cfg) for r in rows)
        for m in NX.ADDITIVE:
            assert close(sum(r[m] or 0 for r in rows), rec["classified"][m]), (view, m)
        s = sum(r["share"] for r in rows if r["share"] != "n/a")
        if cfg["share_denominator"] == "classified":
            assert close(s, 1.0)
        else:
            assert close(s + rec["excluded_share"], 1.0)
    na = [r for r in p["bank"]["full"]["total"]["industry"] if r["name"] == "N/A"]
    assert V["industries_tab"]["reconcile"]["excluded"]["loans"] == (na[0]["loans"] if na else 0)
    # Lending Activity: industry-by-year cells and the concentration series, year by year
    act, nact = p["activity"], d["activity"]
    rec = V["lending_activity"]["reconcile"]
    annual = {m["period"]: m for m in act["annual"]}
    for y in rec["by_year"]:
        a = annual[y["year"]]
        for m in NX.LA_ADDITIVE:
            assert close(y["classified"][m] + y["excluded"][m], a[m]), (y["year"], m)
    iy_all = NX._sum(act["industry_year"]["industries"], NX.LA_ADDITIVE)
    for m in NX.LA_ADDITIVE:
        assert close(rec["industry_year"]["classified"][m] + rec["industry_year"]["excluded"][m], iy_all[m])
    assert close(iy_all["loans"] + act["date_exceptions"]["originations"]["loans"], act["totals"]["loans"])
    assert not any(NX.excluded_name(r["name"], cfg) for r in nact["industry_year"]["industries"])
    for c, y in zip(nact["concentration_by_year"], rec["by_year"]):
        assert not any(NX.excluded_name(t["name"], cfg) for t in c["top"])
        if c["gross"]:
            top = sorted([v for v in (r["cells"].get(str(c["year"])) for r in nact["industry_year"]["industries"]) if v],
                         key=lambda v: -v["gross"])
            assert close(c["top5"], sum(v["gross"] for v in top[:5]) / c["gross"])
            den = y["classified"]["gross"] + (y["excluded"]["gross"] if cfg["share_denominator"] == "total" else 0)
            assert close(c["gross"], den)
            if cfg["share_denominator"] == "classified":
                assert close(sum(v["gross"] for v in top) / c["gross"], 1.0)
    # Prepayments & liquidations: last complete year, every additive measure
    ppd = d["prepayment"]
    rec = V["prepayment_industry"]["reconcile"]
    for m in NX.PP_ADDITIVE + ("loans", "gross"):
        assert close(rec["classified"][m] + rec["excluded"][m], rec["portfolio"][m]), m
    assert rec["portfolio"]["loans"] == tot["loans"] and close(rec["portfolio"]["gross"], tot["orig"])
    assert not any(NX.excluded_name(r["name"], cfg) for r in ppd["industries"])
    assert [r for r in ppd["industries"]] == [r for r in p["prepayment"]["industries"]
                                              if not NX.excluded_name(r["name"], cfg)]
    assert ppd["benchmark"] == p["prepayment"]["benchmark"]           # no release grid given: benchmark unchanged
    # Insights: per group, the reconciling line and the industry observation over classified rows
    for g, rec in V["insights"]["reconcile"].items():
        gt = p["bank"]["full"][g]["total"]
        for m in NX.ADDITIVE:
            assert close(rec["classified"][m] + rec["excluded"][m], gt[m]), (g, m)
        lines = d["insights"]["groups"][g]["lines"]
        if any(ln["kind"] == "industry" for ln in p["insights"]["groups"][g]["lines"]):
            assert any(ln["label"] == NX.INSIGHT_LABEL and NX.label(cfg) in ln["text"] for ln in lines)
        assert not any("Not classified" in ln["text"] for ln in lines if ln["kind"] == "industry")
        others = lambda ls: [ln for ln in ls if ln["kind"] != "industry" and ln.get("label") != NX.INSIGHT_LABEL]
        assert others(lines) == others(p["insights"]["groups"][g]["lines"])   # every other line unchanged
    # everything outside the scoped sections is the confirmed payload itself
    for k in p:
        if k not in ("activity", "prepayment", "insights", "industry_comparison"):
            assert d[k] is p[k], k
    for k in act:
        if k not in ("industry_year", "concentration_by_year"):
            assert nact[k] is act[k], k
    assert d["provisional_naics"]["blank_code_in_named_industry"] == 0


@needs_release
def test_known_counts(payloads):
    """Step-1 counts: N/A loans of the three acceptance lenders (eligible, full history)."""
    want = {"ubb": (76, 18_510_800.0, 2252), "hope": (1029, 259_938_153.0, 37287), "um": (0, 0.0, 937)}
    for key, (n, amt, total) in want.items():
        _, d = _build(payloads[(key, "full")])
        rec = d["provisional_naics"]["views"]["industries_tab"]["reconcile"]
        assert (rec["excluded"]["loans"], rec["excluded"]["orig"], rec["portfolio"]["loans"]) == (n, amt, total), key
    _, d = _build(payloads[("um", "full")])
    um = d["provisional_naics"]["views"]["industries_tab"]
    assert um["rows"] == payloads[("um", "full")][3]["bank"]["full"]["total"]["industry"]   # no N/A: shares unchanged


@needs_release
def test_scope_and_benchmark_settings(payloads):
    entry = payloads[("ubb", "full")]
    p, d = _build(entry, dict(NX.DEFAULTS, scope=["insights"], benchmark_industry_match="unchanged"))
    assert set(d["provisional_naics"]["views"]) == {"insights"}
    assert d["activity"] is p["activity"] and d["prepayment"] is p["prepayment"]
    release = PP.release_grid(GB.periods()[P9], progress=lambda *_: None)
    p, d = _build(entry, dict(NX.DEFAULTS, benchmark_industry_match="exclude_na"), release)
    b = d["provisional_naics"]["views"]["prepayment_benchmark"]
    assert b["industries_after"] == b["industries_before"] - 1
    assert b["loans_before"] - b["loans_after"] == release["industries"]["N/A"]["loans"]
    assert d["prepayment"]["benchmark"]["loans"] == b["loans_after"]
    assert d["prepayment"]["lender"] is p["prepayment"]["lender"]


@needs_release
def test_approved_dashboard_saved_and_audit(old_views, monkeypatch):
    monkeypatch.setattr(settings, "APPROVED_METHODOLOGY", True)
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", False)   # approved sections only (Q-4 hidden), whatever the environment
    A, client = _client()
    new = _views(client, A)
    for k in new:                                     # audit downloads, loan drill-downs and Compare Lenders unchanged
        if "_dashboard" not in k and k != "compare":   # Compare shows the approved CRE rows and loan age
            f006_baseline.same_view(k, new[k], old_views[k])
    for k in ("ubb_dashboard", "ubb_dashboard_activity", "ubb_dashboard_10y"):
        t = new[k]
        assert t != old_views[k] and "Methodology confirmed by FalconBridge, 8 December 2026" in t
        assert "pending client confirmation" not in t                     # Q-4 hidden: nothing provisional shown
        for idd in ("nx-ind", "nx-act", "nx-pp"):
            assert f'id="{idd}"' in t, (k, idd)
        assert "Excluded from industry analysis: 76 loans, $18.5M (N/A or missing NAICS)" in t or k.endswith("10y")
    assert "Portfolio totals include them: 2,252 loans, $1.67B." in new["ubb_dashboard"]
    assert "Excluded from industry analysis: none (no loan has N/A or missing NAICS)" in new["um_dashboard"]
    # saved analysis: the POST /analyses route stores the confirmed payload only
    monkeypatch.setattr(A, "submit_job", lambda *a, **k: {"id": "0" * 32})
    q = dict(period=P9, name=UBB[0], state="CA", cert="57716", threshold="350,000")
    r = client.post("/analyses", data=dict(q, token=A.FORM_TOKEN, view="both"), follow_redirects=False)
    assert r.status_code == 303, r.text[:300]
    from webapp import saved as SV
    rec = SV.load(r.headers["location"].rsplit("/", 1)[1])
    f006_baseline.same_payload(_j(rec["payload"]), old_views["ubb_payload_full"])
    assert "provisional_naics" not in json.dumps(rec)
    opened = client.get(r.headers["location"])                       # reopened: the confirmed figures, no variant
    assert opened.status_code == 200 and "nx-note" not in opened.text and "provisional_naics" not in opened.text
    sel = GB.resolve(P9, *UBB, None)
    disp = NX.display_payload(P9, sel, AN.compute(P9, sel, 350000), AN.horizon(P9))
    with pytest.raises(ValueError):
        SV.save("u", disp, "0" * 32, "both")
