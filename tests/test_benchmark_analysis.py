"""SBA static pool section (webapp/benchmark_analysis.py, Stream C): triangles and loan-age curves APPROVED by
FalconBridge on 8 December 2026; the liquidation / charge-off by vintage table (Q-4) stays provisional (pending only).

1. Settings: approved defaults; FBX_BENCHMARK_TRIANGLE_SETTINGS read only with the pending switch; loan-age pooling is
   the bank's (one source, finding 2); unknown keys and values refused.
2. Synthetic grid: liquidation (both measures), gross charge-off % and loss severity by vintage hand-checked; triangle
   rows newest first; pre-2005 payoff-timing flags (the bank's keys and labels); the section equals
   benchmark_triangle / loan_age.panel called directly; industry_matched vs all_sba populations.
3. Real release (US Metro Bank, 2026-06-30): kill switch -> no key, and the dashboard HTML equals the 6e99148
   template's rendering of the same payload; approved -> the key is present, every other key unchanged; Q-4 hidden
   unless pending; the key never reaches a saved analysis or an audit download.
"""
import json
import re
import subprocess
from datetime import date
from pathlib import Path

import pytest
import newest_first                    # noqa: E402 - tests/newest_first.py (approved year order)

from webapp import benchmark_analysis as BA
from webapp import benchmark_static_pool as BSP
from webapp import loan_age as LA
from webapp import settings
from webapp import static_pool as SP

ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 6, 30)


def loan(fd, gross, pif="", co="", amt=0, status="EXEMPT", ind="X"):
    return {"FirstDisbursementDate": fd, "GrossApproval": str(gross), "PaidInFullDate": pif, "ChargeOffDate": co,
            "GrossChargeOffAmount": str(amt), "LoanStatus": status, "NaicsDescription": ind}


LOANS = [
    # vintage 2020, industry X: orig 500,000; charged off (orig.) 200,000; gross charge-offs 50,000
    loan("2020-02-01", 100000, co="2023-05-01", amt=40000, status="CHGOFF"),
    loan("2020-03-01", 300000, pif="2022-01-01", status="P I F"),
    loan("2020-04-01", 100000, co="2024-05-01", amt=10000, status="CHGOFF"),
    # vintage 2003, industry Y: paid in full, dated 2005 (pre-2005 payoff dating)
    loan("2003-06-01", 200000, pif="2005-03-01", status="P I F", ind="Y"),
    loan("2003-07-01", 50000, ind="Y"),
    # vintage 2022, industry Y: nothing charged off (severity n/a)
    loan("2022-01-01", 80000, ind="Y"),
    # charge-off dated after the AsOfDate: a date exception, in no cell
    loan("2021-01-01", 60000, co="2026-08-01", amt=6000, status="CHGOFF"),
]


@pytest.fixture(scope="module")
def grid():
    return BSP.grid_from_rows(LOANS, AS_OF)


def S(**kw):
    """Section settings: the approved ones, with loan-age keys (la_*) and section keys overridden."""
    s = BA.validate({})
    la = {k[3:]: kw.pop(k) for k in list(kw) if k.startswith("la_")}
    s["loan_age"] = dict(s["loan_age"], **la)
    s.update(kw)
    return s


@pytest.fixture
def pending(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", True)


# ---------------------------------------------------------------- 1. settings
def test_defaults_and_overrides(pending, monkeypatch):
    monkeypatch.delenv(LA.SETTINGS_ENV, raising=False)
    s = BA.effective_settings({})
    assert s == {"population": "industry_matched", "liquidation_measure": "original_amount", "loan_age": LA.SETTINGS}
    assert BA.is_approved(s)
    s = BA.effective_settings({BA.ENV_VAR: json.dumps({"population": "all_sba", "liquidation_measure":
                                                       "charge_off_amount"})})
    assert s["population"] == "all_sba" and s["liquidation_measure"] == "charge_off_amount" and not BA.is_approved(s)
    assert BA.SETTINGS["population"] == "industry_matched"           # module defaults never mutated


def test_overrides_not_read_with_pending_off(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_PENDING_METHODOLOGY", False)
    assert BA.effective_settings({BA.ENV_VAR: '{"population": "all_sba"}'})["population"] == "industry_matched"
    assert BA.effective_settings({BA.ENV_VAR: "not json"}) == BA.validate({})            # never refused, not read


def test_loan_age_settings_are_the_banks(pending, monkeypatch):
    """Finding 2: one source - an override of the bank's loan-age settings reaches the SBA curves identically; the
    triangle settings cannot set loan-age keys."""
    monkeypatch.setenv(LA.SETTINGS_ENV, '{"min_vintages": 3}')
    assert BA.effective_settings({})["loan_age"] == LA.effective_settings() == dict(LA.SETTINGS, min_vintages=3)
    with pytest.raises(BA.SettingsError, match="bank's settings"):
        BA.effective_settings({BA.ENV_VAR: '{"loan_age_min_vintages": 3}'})


@pytest.mark.parametrize("text", [
    '{"populaton": "all_sba"}', '{"population": "everything"}', '{"liquidation_measure": "net"}',
    '{"loan_age_method": "median"}', '["population"]', "not json"])
def test_refused(pending, text):
    with pytest.raises(BA.SettingsError):
        BA.effective_settings({BA.ENV_VAR: text})


def test_refused_settings_show_an_error_and_no_figures(pending, tmp_path):
    out = BA.build(tmp_path, ["X"], environ={BA.ENV_VAR: '{"bad": 1}'})
    assert out["provisional"] is True and out["error"].startswith("Settings refused") and "triangle" not in out


# ---------------------------------------------------------------- 2. synthetic grid
def test_by_vintage_hand_checked(grid):
    assert "by_vintage" not in BA.section(grid, ["X", "Y"], S())          # Q-4: only when asked (pending switch)
    s = BA.section(grid, ["X", "Y"], S(), q4=True)
    assert s["q4"]["label"] == "Provisional — pending client confirmation"
    bv = {r["year"]: r for r in s["by_vintage"]}
    r = bv[2020]
    assert r["orig_mm"] == pytest.approx(0.5) and r["orig_n"] == 3 and r["co_n"] == 2
    assert r["co_orig_mm"] == pytest.approx(0.2) and r["co_mm"] == pytest.approx(0.05)
    assert r["liq_pct"] == pytest.approx(0.4)                 # 200,000 / 500,000 (original amount)
    assert r["co_pct"] == pytest.approx(0.1)                  # 50,000 / 500,000
    assert r["severity"] == pytest.approx(0.25)               # 50,000 / 200,000
    assert r["pif_mm"] == pytest.approx(0.3) and r["pif_n"] == 1 and r["pif_cum"] == pytest.approx(0.6)
    assert bv[2022]["severity"] is None and bv[2022]["liq_pct"] == 0 and bv[2022]["co_n"] == 0
    assert bv[2021]["co_mm"] == 0 and bv[2021]["co_n"] == 0  # charge-off after the AsOfDate: date exception
    c = BA.section(grid, ["X", "Y"], S(liquidation_measure="charge_off_amount"), q4=True)
    assert {r["year"]: r for r in c["by_vintage"]}[2020]["liq_pct"] == pytest.approx(0.1)
    assert [r["year"] for r in s["by_vintage"]] == [2022, 2021, 2020, 2003]


def test_triangle_newest_first_and_pre2005_flags(grid):
    s = BA.section(grid, ["X", "Y"], S(la_min_vintages=1), q4=True)
    years = [r["year"] for r in s["triangle"]]
    assert years == sorted(years, reverse=True) == [2022, 2021, 2020, 2003]
    flags = {r["year"]: r["pif_timing_unreliable"] for r in s["triangle"]}
    assert flags == {2022: False, 2021: False, 2020: False, 2003: True} and s["pif_dates_from"] == SP.PIF_DATES_FROM == 2005
    assert {r["year"]: r["pif_timing_unreliable"] for r in s["by_vintage"]}[2003] is True
    la = s["loan_age"]
    for a, f in zip(la["curves"]["ages"], la["flags"]):
        has_pre = 2003 in a["vintages"]
        assert f["n_pre_pif_vintages"] == int(has_pre) and f["pre_pif_vintages"] == has_pre
        assert f["pif_dated_2005"] == (has_pre and 2003 + a["age"] < 2005)
    assert la["flags"][0]["pif_dated_2005"] and not la["flags"][2]["pif_dated_2005"]
    ind = la["indicators"]                                   # the bank's keys and labels (finding 2)
    assert ind == {k: {"label": l, "text": t} for k, (l, t) in LA.indicator_texts(s["pif_dates_from"]).items()}
    assert ind["pre_pif_vintages"]["label"] == "Includes pre-2005 vintages"
    assert ind["pif_dated_2005"]["label"] == "Payoffs dated 2005 — understated"
    assert "timing of early payoffs is approximate" in ind["pre_pif_vintages"]["text"]
    assert "cumulative prepayment at this age is understated" in ind["pif_dated_2005"]["text"]


def test_understated_boundary_v_plus_age_2004_vs_2005():
    """V + age = 2004: the window ends before 2005 -> understated; V + age = 2005 -> not (only informational)."""
    g = BSP.grid_from_rows([loan("2004-03-01", 100000, pif="2005-02-01", status="P I F"),
                            loan("2006-03-01", 100000)], AS_OF)
    la = BA.section(g, ["X"], S(la_min_vintages=1))["loan_age"]
    a = {x["age"]: (x, f) for x, f in zip(la["curves"]["ages"], la["flags"])}
    assert a[0][0]["vintages"] == [2004, 2006] and a[0][1]["pif_dated_2005"] and a[0][1]["pre_pif_vintages"]
    assert a[1][0]["vintages"] == [2004, 2006] and not a[1][1]["pif_dated_2005"] and a[1][1]["pre_pif_vintages"]
    g2 = BSP.grid_from_rows([loan("2005-03-01", 100000), loan("2006-03-01", 100000)], AS_OF)
    for f in BA.section(g2, ["X"], S(la_min_vintages=1))["loan_age"]["flags"]:
        assert not f["pre_pif_vintages"] and not f["pif_dated_2005"]


def test_min_vintages_setting_and_suppression(grid):
    assert BA.validate({})["loan_age"]["min_vintages"] == 5
    s1 = BA.section(grid, ["X", "Y"], S(la_min_vintages=1))
    s3 = BA.section(grid, ["X", "Y"], S(la_min_vintages=3))
    assert s3["loan_age"]["settings"]["min_vintages"] == 3
    assert s1["loan_age"]["curves"] == s3["loan_age"]["curves"]                       # nothing dropped or changed
    for f1, f3, a in zip(s1["loan_age"]["flags"], s3["loan_age"]["flags"], s3["loan_age"]["curves"]["ages"]):
        assert f1["suppressed"] is False and f3["suppressed"] == (a["n_vintages"] < 3)
    sup = [f["suppressed"] for f in s3["loan_age"]["flags"]]
    assert any(sup) and not all(sup)
    assert s1["label"].startswith("Provisional — exploratory") and BA.section(grid, ["X"], S())["approved"]


def test_view_discloses_suppressed_ages_and_indicators():
    src = (ROOT / "webapp" / "templates" / "dashboard.html").read_text()
    assert "LG.suppression_text" in src and "!LG.flags[i].suppressed" in src and "tag-w" in src and "tag-i" in src
    assert "${esc(Q.label)}" in src and "open client questions; not final" not in src


@pytest.mark.parametrize("pop", ["industry_matched", "all_sba"])
@pytest.mark.parametrize("method,partial", [("weighted_observed", False), ("simple_average", True)])
def test_section_equals_direct_calls(grid, pop, method, partial):
    st = S(population=pop, la_method=method, la_include_partial=partial, la_min_loans=2)
    s = BA.section(grid, ["X"], st)
    tri = BSP.benchmark_triangle(grid, ["X"] if pop == "industry_matched" else None)
    direct = {v["year"]: v for v in tri["vintages"]}
    assert len(s["triangle"]) == len(direct)
    for r in s["triangle"]:
        v = direct[r["year"]]
        for k in ("orig_mm", "orig_n", "loans", "pif_mm", "co_mm", "pif_cum", "co_cum", "co_total_mm"):
            assert r[k] == v[k], k
        assert r["pif_n_total"] == sum(v["pif_n"]) and r["co_n_total"] == sum(v["co_n"])
    pc = LA.pooled_curves(tri, method=method, include_partial=partial, min_loans=2)
    la = s["loan_age"]
    assert la["curves"] == pc and la == LA.panel(tri, st["loan_age"], pif_dates_from=tri["pif_dates_from"])
    for a, f in zip(pc["ages"], la["flags"]):
        assert f["suppressed"] == (a["n_vintages"] < 5)
    assert s["provisional"] is True and s["population"]["kind"] == pop
    assert s["settings"] == {k: v for k, v in st.items() if k != "liquidation_measure"}
    if pop == "industry_matched":
        assert s["population"]["industries"] == 1 and s["population"]["loans"] == 4          # X: 2020 x3, 2021 x1
    else:
        assert s["population"]["industries"] == 2 and s["population"]["loans"] == len(LOANS)


def test_horizon_note_and_strip(grid):
    assert BA.section(grid, ["X"], S())["horizon_note"] is None
    assert BA.section(grid, ["X"], S(), horizon_filtered=True)["horizon_note"].startswith("Full history only")
    p = {"a": 1, BA.PAYLOAD_KEY: {"x": 1}}
    assert BA.strip(p) == {"a": 1} and BA.PAYLOAD_KEY in p
    q = {"a": 1}
    assert BA.strip(q) is q


# ---------------------------------------------------------------- 3. real release, dashboard, saved, audit
SEL = ("20260630", "US Metro Bank", "CA")


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    from webapp import analysis as AN, generator_bridge as GB, settings
    sel = GB.resolve(SEL[0], SEL[1], SEL[2], None, None)
    t = GB.GC.BENCHMARK_STANDARD_MIN
    saved_flags = settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY
    try:
        settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY = False, False
        off = AN.compute(SEL[0], sel, t)
        settings.APPROVED_METHODOLOGY = True
        on = AN.compute(SEL[0], sel, t)
        on_confirmed = AN.compute(SEL[0], sel, t, provisional=False)
        settings.ENABLE_PENDING_METHODOLOGY = True
        pend = AN.compute(SEL[0], sel, t)
    finally:
        settings.APPROVED_METHODOLOGY, settings.ENABLE_PENDING_METHODOLOGY = saved_flags
    return {"sel": sel, "t": t, "off": off, "on": on, "on_confirmed": on_confirmed, "pending": pend}


def test_kill_switch_no_key_approved_other_keys_unchanged(real):
    off, on = real["off"], real["on"]
    assert BA.PAYLOAD_KEY not in off
    sec = on[BA.PAYLOAD_KEY]
    assert sec["approved"] is True and "error" not in sec and sec["label"] == "Methodology confirmed by FalconBridge, 8 December 2026"
    assert "by_vintage" not in sec and "q4" not in sec and "liquidation_measure" not in sec["settings"]     # Q-4 hidden
    assert "liquidation" not in sec["settings_text"]
    pend = real["pending"][BA.PAYLOAD_KEY]
    assert pend["by_vintage"] and pend["q4"]["label"] == "Provisional — pending client confirmation"
    # integration (Streams B-D merged): the flag also adds Stream D's provisional bank CRE split to the live payload,
    # so the invariant is checked on the confirmed payload: identical to flag off, without this section
    assert json.dumps(real["on_confirmed"], default=str) == json.dumps(off, default=str)
    assert BA.PAYLOAD_KEY not in real["on_confirmed"]
    assert len(json.dumps(sec)) < 150_000
    from webapp import analysis as AN, generator_bridge as GB
    g = BSP.release_grid(GB.periods()[SEL[0]], progress=lambda *_: None)
    labels = [r["name"] for r in off["bank"]["full"]["total"]["industry"]]
    direct = BSP.benchmark_triangle(g, labels)
    assert [r["year"] for r in sec["triangle"]] == sorted((v["year"] for v in direct["vintages"]), reverse=True)
    assert sec["loan_age"]["curves"]["prepay_curve"] == LA.pooled_curves(direct)["prepay_curve"]
    assert sec["population"]["industry_list"] == sorted(labels) and "N/A" not in labels        # US Metro: no N/A
    assert AN.CALC_VERSION.startswith("dashboard-1.4 ")


def _render(source, payload):
    from webapp import app as A
    from starlette.requests import Request
    req = Request({"type": "http", "method": "GET", "path": "/dashboard", "headers": [], "query_string": b"",
                   "server": ("testserver", 80), "scheme": "http", "root_path": "", "app": A.app})
    ctx = dict(request=req, payload=payload, data=json.dumps(payload, default=str), view="both", tab="benchmark",
               threshold_error=None, saved=None, horizon_error=None, horizon_kinds=[], form={
                   "period": SEL[0], "name": SEL[1], "state": SEL[2], "cert": "", "loc": [], "threshold": "150,000",
                   "horizon": "full", "hstart": "", "hend": ""}, query="", token=A.FORM_TOKEN, version=A.GB.GENERATOR_VERSION)
    env = A.templates.env
    return env.from_string(source).render(**ctx) if source is not None else env.get_template("dashboard.html").render(**ctx)


def test_dashboard_html_kill_switch_equals_6e99148_template(real):
    try:
        base = newest_first.apply("templates/dashboard.html", subprocess.run(  # + approved year order only
            ["git", "show", "6e99148:webapp/templates/dashboard.html"], cwd=ROOT, check=True, capture_output=True,
            text=True).stdout)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history of 6e99148 not available")
    from webapp import app as A
    env = A.templates.env
    orig_loader = env.loader
    # Static Pool simplification (16 December 2026, every configuration): the region it rewrote is compared in
    # test_webapp; the rest of the kill-switch page is still byte-for-byte the 6e99148 page
    import f006_baseline as F6
    off_new, off_old = _render(None, real["off"]), _render(base, real["off"])
    assert 'id="sp-chips"' in off_old and 'id="sp-chips"' not in off_new
    assert F6.without_static_pool(off_new) == F6.without_static_pool(off_old)
    html_on = _render(None, real["on"])
    assert 'id="bsp-card"' in html_on and "SBA static pool</h2>" in html_on and 'id="bsp-liq"' not in html_on
    assert "Methodology confirmed by FalconBridge, 8 December 2026" in html_on and "pending client confirmation" not in html_on
    html_p = _render(None, real["pending"])
    assert 'id="bsp-liq"' in html_p and "Provisional — pending client confirmation" in html_p
    assert 'id="bsp-card"' not in _render(None, real["off"]) and "bspPanel" not in _render(None, real["off"])
    assert env.loader is orig_loader


def test_saved_analysis_and_audit_never_hold_the_section(real, monkeypatch):
    from webapp import app as A, saved as SV
    with pytest.raises(ValueError):                           # finding 3: a live payload (CRE split) is refused
        SV.save("local", real["on"], "job0", "both")
    a = SV.save("local", {k: v for k, v in real["on"].items() if k != "provisional_cre"}, "job0", "both")
    stored = json.loads((SV.DIR / a["id"] / "analysis.json").read_text())
    assert BA.PAYLOAD_KEY not in stored["payload"] and BA.PAYLOAD_KEY not in json.dumps(stored)
    assert BA.PAYLOAD_KEY in real["on"]                        # the live payload is not changed
    seen = {}

    def fake_build(section, payload, *a, **k):
        seen["payload"] = payload
        raise RuntimeError("stop")
    monkeypatch.setattr(A.AX, "build", fake_build)
    with pytest.raises(Exception):
        A._audit_response("local", SEL[0], real["sel"], "vintages", real["on"], None, real["t"], "test", "dashboard")
    assert "payload" in seen and BA.PAYLOAD_KEY not in seen["payload"]
