"""Multiple-lender comparison page: each column is the lender's own dashboard calculation, never aggregated."""
import os
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FBX_APP_DATA", tempfile.mkdtemp(prefix="fbx_compare_test_"))
from fastapi.testclient import TestClient   # noqa: E402

from webapp import analysis as AN            # noqa: E402
from webapp import app as A                  # noqa: E402
from webapp import compare as CMP            # noqa: E402
from webapp import generator_bridge as GB    # noqa: E402

pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / "20260630").exists(), reason="release folder absent")
client = TestClient(A.app)
P = "20260630"


def test_empty_page_and_nav():
    r = client.get("/compare")
    assert r.status_code == 200 and "Add two or more lenders" in r.text
    assert 'href="/compare"' in client.get("/").text


def test_columns_are_each_lenders_own_payload():
    lenders = [("UT", "35323", "FinWise Bank"), ("CA", "58310", "US Metro Bank")]
    r = client.get("/compare", params=[("period", P), ("threshold", "350,000")] +
                   [("l", CMP.lender_key(*x)) for x in lenders])
    assert r.status_code == 200 and "industry-matched to <em>each lender's own</em> industries" in r.text
    for s, c, n in lenders:
        pay = AN.compute(P, GB.resolve(P, n, s, c, None), 350000)
        col = CMP.column(pay, P, c, 350000)
        assert col["cells"]["full"]["cum_def"] in r.text and col["cells"]["all"]["cum_def"] in r.text
        assert f"Matched to {n}:" in r.text
    a, b = (AN.compute(P, GB.resolve(P, n, s, c, None), 350000) for s, c, n in lenders)
    assert a["benchmark"]["total"]["total"]["loans"] != b["benchmark"]["total"]["total"]["loans"]   # not one shared benchmark


def test_ambiguous_lender_is_reported_not_guessed():
    r = client.get("/compare", params=[("period", P), ("l", "MO||Citizens Bank")])
    assert "not shown" in r.text and "FDIC 14488" in r.text and "FDIC 22601" in r.text
    assert '<table class="data score cmp">' not in r.text


def test_formatting_matches_dashboard_rules():
    assert CMP.fmt(1_234_567, "money") == "$1.2M" and CMP.fmt(0.0693, "pct") == "6.93%"
    assert CMP.fmt(-0.0593, "pp") == "−5.93 pp" and CMP.fmt("n/a", "pct") == "n/a" and CMP.fmt(None, "int") == "–"


def test_chart_series_keep_gaps_and_distinct_colours():
    import html
    import json
    lenders = [("UT", "35323", "FinWise Bank"), ("MO", "22601", "Citizens Bank")]
    r = client.get("/compare", params=[("period", P), ("threshold", "350000")] + [("l", CMP.lender_key(*x)) for x in lenders])
    raw = r.text.split('<script id="chart-data" type="application/json">', 1)[1].split("</script>", 1)[0]
    D = json.loads(html.unescape(raw).replace("<\\/", "</"))
    assert [x["color"] for x in D["lenders"]] == list(CMP.COLORS[:2])
    for (s, c, n), L in zip(lenders, D["lenders"]):
        pay = AN.compute(P, GB.resolve(P, n, s, c, None), 350000)
        src = {v["year"]: v for v in pay["bank"]["full"]["total"]["vintage"]}
        for v in L["vintage"]:                       # no loans in the vintage -> no rate (gap), never 0
            assert (v["cum_def"] is None) == (not src[v["year"]]["loans"])
            if src[v["year"]]["loans"]:
                assert v["cum_def"] == src[v["year"]]["cum_def"] and v["cum_loss"] == src[v["year"]]["cum_loss"]
        assert [(m["period"], m["gross"]) for m in pay["activity"]["annual"]] == [(m["year"], m["gross"]) for m in L["annual"]]
    citizens = D["lenders"][1]
    assert any(v["cum_def"] is None for v in citizens["vintage"])      # Citizens Bank has vintages without loans


def test_three_tabs_and_benchmark_categories():
    lenders = [("UT", "35323", "FinWise Bank"), ("CA", "58310", "US Metro Bank")]
    r = client.get("/compare", params=[("period", P), ("threshold", "350000"), ("tab", "benchmark")] +
                   [("l", CMP.lender_key(*x)) for x in lenders])
    for pane in ("tab-lenders", "tab-benchmark", "tab-trends"):
        assert f'id="{pane}"' in r.text
    assert 'let tab = "benchmark"' in r.text
    for g in ("total", "above", "below"):
        assert f'<tbody data-cat="{g}">' in r.text
    assert 'data-basis="full"' in r.text and 'data-basis="fy"' in r.text
    pay = AN.compute(P, GB.resolve(P, "FinWise Bank", "UT", "35323", None), 350000)
    rows = CMP.bench_rows(pay)
    x = pay["comparison"]["above"]["cum_def"]
    assert rows["above"]["measures"]["cum_def"]["actual"] == CMP.fmt(x["bank"], "pct")
    assert rows["above"]["bank_loans"] == pay["bank"]["fy2000"]["above"]["total"]["loans"]
    from webapp import settings
    if settings.APPROVED_METHODOLOGY:                  # approved CRE split (8 December 2026): every column carries it
        assert '<tbody data-cat="cre">' in r.text and 'disabled title="FalconBridge' not in r.text
    else:
        assert 'disabled title="FalconBridge' in r.text        # Non-CRE / CRE: no comparable bank population
