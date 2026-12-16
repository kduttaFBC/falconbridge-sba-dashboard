"""Early release of the full-history rows during workbook generation (memory optimisation; no workbook change).

The generator needs the lender's full history for the AsOfDate check, the data-quality section, the horizon disclosure,
the original total and the eligible count. Those figures are computed before the template and FOIA phases, where the
job's memory peaks; after them the full-history row list is released. These tests prove that
  * the loans outside the window are no longer reachable while the template phase runs (not merely renamed),
  * every count that used the full-history list still carries the same value,
  * Full-history jobs keep every row (their window IS the full history)."""
import gc
import os
import tempfile
import weakref
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FBX_APP_DATA", tempfile.mkdtemp(prefix="fbx_memrel_test_"))
from openpyxl import load_workbook          # noqa: E402

from webapp import generator_bridge as GB   # noqa: E402

P = "20260930"
HAVE = (ROOT / "source_data" / P).exists()
pytestmark = pytest.mark.skipif(not HAVE, reason="release folder absent")
G, S = GB.G, GB.S


class _Row(dict):
    """A row dict that can be weakly referenced, so the test can see whether it is still alive."""


def _generate_tracked(monkeypatch, tmp_path, name, state, cert, horizon):
    refs = []
    seen = {}
    real_extract, real_build = S.extract_bank, G.build_template_copy

    def extract(*a, **k):
        ext = real_extract(*a, **k)
        ext["rows"] = [_Row(r) for r in ext["rows"]]
        refs.extend(weakref.ref(r) for r in ext["rows"])
        seen["full"] = len(ext["rows"])
        return ext

    def build(out, lists, as_of, info, n_rows, **kw):
        gc.collect()
        seen["alive_in_template_phase"] = sum(1 for w in refs if w() is not None)   # still reachable at the peak
        seen["window"] = n_rows
        return real_build(out, lists, as_of, info, n_rows, **kw)

    monkeypatch.setattr(S, "extract_bank", extract)
    monkeypatch.setattr(G, "build_template_copy", build)
    sel = GB.resolve(P, name, state, cert, None)
    out, info = GB.generate(P, sel, tmp_path, "test", lambda *_: None, horizon=horizon)
    return out, info, seen


def test_out_of_window_rows_released_before_template_phase(monkeypatch, tmp_path):
    out, info, seen = _generate_tracked(monkeypatch, tmp_path, "Bank of Hope", "CA", "26610", {"kind": "5y"})
    assert seen["window"] == info["rows"] == 1343 and seen["full"] == 37287            # F-006: BoH 2028/2005 loan
    assert seen["alive_in_template_phase"] == seen["window"]       # only the window's loans remain reachable
    assert info["extract"]["rows"] is None and info["extract"]["eligible"] == 37287
    gi = {str(r[0]): r[1] for r in load_workbook(out, read_only=True)["Generation_Info"].iter_rows(min_row=3, max_col=2,
                                                                                                   values_only=True) if r[0]}
    assert any(str(v).replace(",", "").find("37287") >= 0 for v in gi.values())   # full-history count still disclosed


def test_full_history_keeps_every_row(monkeypatch, tmp_path):
    out, info, seen = _generate_tracked(monkeypatch, tmp_path, "US Metro Bank", "CA", "58310", {"kind": "full"})
    assert seen["window"] == seen["full"] == seen["alive_in_template_phase"] == info["extract"]["eligible"] == 1009


def test_worker_reports_eligible_count_from_the_released_extract(tmp_path):
    from webapp import worker
    src = Path(worker.__file__).read_text()
    assert "ext['eligible']" in src and "len(ext['rows'])" not in src
