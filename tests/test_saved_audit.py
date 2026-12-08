"""Excel audit downloads of SAVED analyses: every section, the analysis's own release and reporting date (never the
latest release), the frozen analysis horizon, legacy (pre-Step 7) records, source verification, authorization and
borrower-data protection. Temporary application data only (conftest.py)."""
import json
import os
import re
import tempfile
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from webapp import analysis as AN
from webapp import app as A
from webapp import audit_export as AX
from webapp import generator_bridge as GB
from webapp import saved as SV
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P, P_OLD = "20260930", "20260630"
pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / P).exists() or not (ROOT / "source_data" / P_OLD).exists(),
                                reason="release folders absent")
client = TestClient(A.app)
US_METRO = ("US Metro Bank", "CA", "58310")
NO_JOB = "0" * 32


def _save(bank, period, h=None, owner=None):
    sel = GB.resolve(period, *bank)
    payload = AN.compute(period, sel, 350000, h, provisional=False)   # what the save route stores
    sel_h = {"kind": h["kind"]} if h else None
    return SV.save(owner or settings.LOCAL_USER, payload, NO_JOB, "both", sel_h)


def _legacy(a):
    """The same record as an analysis saved before Step 7 and before the eligibility reconciliation (no basis, no
    schema, no eligibility figures, no data-quality section: source file names without checksums, like the
    analyses saved in November 2026), written in place."""
    rec = {k: v for k, v in a.items() if k not in ("basis", "schema")}
    rec["payload"] = {k: v for k, v in a["payload"].items() if k not in ("eligibility", "data_quality")}   # file names only
    (SV.DIR / a["id"] / "analysis.json").write_text(json.dumps(rec, default=str))
    return rec


def _rewrite(aid, fn):
    f = SV.DIR / aid / "analysis.json"
    rec = json.loads(f.read_text())
    fn(rec)
    f.write_text(json.dumps(rec, default=str))


def _get(aid, section):
    return client.get(f"/analyses/{aid}/audit.xlsx?section={section}")


def _book(r):
    assert r.status_code == 200, r.text[:400]
    return load_workbook(BytesIO(r.content), read_only=True)


def _readme(wb):
    return {r[0]: (r[1] if len(r) > 1 else None) for r in wb["README"].iter_rows(values_only=True) if r and r[0]}


@pytest.fixture(scope="module")
def june():
    """A schema-2 analysis saved from the June release while the September release is the latest one."""
    return _save(US_METRO, P_OLD)


@pytest.mark.parametrize("section", list(AX.SECTIONS))
def test_every_section_of_a_saved_analysis_uses_its_own_release(june, section):
    assert max(GB.periods()) == P != P_OLD                          # a later release exists
    wb = _book(_get(june["id"], section))
    rd = _readme(wb)
    c = june["payload"]["criteria"]
    assert rd["SBA FOIA release"] == f"{P_OLD} (AsOfDate {c['as_of']})" and c["as_of"].startswith("2026-06")
    assert "frozen figures" in rd["Source of application values"]
    assert rd["Source integrity"].startswith("Verified: the 4 source file(s)") and "SHA-256 checksums" in rd["Source integrity"]
    assert "NOT FULLY VERIFIABLE" not in rd["Source integrity"]
    loans = list(wb["Loans"].iter_rows(values_only=True))
    hdr = loans[0]
    asof = {r[hdr.index("AsOfDate")] for r in loans[1:]}
    assert {d.date().isoformat() if hasattr(d, "date") else str(d) for d in asof} == {c["as_of"]}
    ident = june["payload"]["identity"]
    want = ident["records"] if section == "eligibility" else ident["eligible"]
    assert len(loans) - 1 == want
    sept = AN.compute(P, GB.resolve(P, *US_METRO), 350000)["identity"]
    assert (sept["records"], sept["in_horizon"]) != (ident["records"], ident["in_horizon"])   # would differ if mixed up


def test_saved_horizon_window_is_the_frozen_one():
    h = AN.horizon(P, "5y")
    a = _save(US_METRO, P, h)
    wb = _book(_get(a["id"], "headline"))
    rd = _readme(wb)
    b = SV.basis_of(a)["horizon"]
    assert rd["Analysis horizon"].endswith(f"loans approved {b['start']} to {b['end']}")
    loans = list(wb["Loans"].iter_rows(values_only=True))
    i = next(k for k, h in enumerate(loans[0]) if str(h).startswith("In analysis population"))
    ident = a["payload"]["identity"]
    assert len(loans) - 1 == ident["eligible"]                        # every eligible loan, flagged in / out of horizon
    assert sum(1 for r in loans[1:] if r[i] == "Y") == ident["in_horizon"] < ident["eligible"]


def test_legacy_saved_analysis_is_audited_with_a_derived_reconciliation():
    a = _legacy(_save(US_METRO, P_OLD))
    _rewrite(a["id"], lambda r: r["payload"].pop("activity"))         # saved before Lending Activity existed
    r = _get(a["id"], "activity")
    assert r.status_code == 409 and "before Lending Activity existed" in r.text
    for section in [s for s in AX.SECTIONS if s != "activity"]:
        wb = _book(_get(a["id"], section))
        rd = _readme(wb)
        src = rd["Source of application values"]
        assert "frozen figures" in src
        assert rd["Source integrity"].startswith("NOT FULLY VERIFIABLE") and "not establish integrity" in rd["Source integrity"]
        assert "Verified" not in rd["Source integrity"]
        if section == "eligibility":
            assert "derived at download from the verified source (not saved)" in src
    assert "eligibility" not in SV.load(a["id"])["payload"]          # the saved record is never rewritten
    page = client.get(f"/analyses/{a['id']}").text
    assert "Source integrity not fully verifiable" in page
    assert "Source integrity not fully verifiable" not in client.get(f"/analyses/{_save(US_METRO, P_OLD)['id']}").text


def test_refused_when_the_source_population_differs_from_the_saved_one(june):
    a = _save(US_METRO, P_OLD)
    _rewrite(a["id"], lambda r: r["payload"]["identity"].__setitem__("eligible", r["payload"]["identity"]["eligible"] + 1))
    r = _get(a["id"], "headline")
    assert r.status_code == 409 and "the saved analysis" in r.text and "eligible loans" in r.text


def test_refused_when_a_source_file_changed(june, monkeypatch):
    real = AN.dq_release(P_OLD)
    fake = dict(real, files=[dict(f, sha256="0" * 64) for f in real["files"]])
    monkeypatch.setattr(AN, "dq_release", lambda period: fake if period == P_OLD else real)
    r = _get(june["id"], "status")
    assert r.status_code == 409 and "has changed since the analysis was saved" in r.text


def test_refused_when_the_saved_record_is_inconsistent():
    a = _save(US_METRO, P_OLD)
    _rewrite(a["id"], lambda r: r["basis"].__setitem__("threshold", 1))
    r = _get(a["id"], "status")
    assert r.status_code == 409 and "cannot be audited" in r.text


def test_authorization(june, monkeypatch):
    other = _save(US_METRO, P_OLD, owner="someone-else")
    assert _get(other["id"], "headline").status_code == 403
    assert _get("f" * 32, "headline").status_code == 404
    assert _get("../../etc", "headline").status_code == 404
    assert _get(june["id"], "BorrName").status_code == 400


def test_public_mode_serves_every_download_without_sign_in(monkeypatch):
    """Client decision 2026-12-02: no sign-in; the audit downloads work in public mode, logged and memory-guarded,
    and analyses saved by named users stay out of reach."""
    monkeypatch.setattr(settings, "AUTH_MODE", "public")
    pub = _save(US_METRO, P_OLD, owner=settings.PUBLIC_USER)
    named = _save(US_METRO, P_OLD, owner="fbreview")
    q = "period=20260630&name=US+Metro+Bank&state=CA&cert=58310"
    page = client.get("/dashboard?" + q).text
    assert "Excel audit downloads" in page and "/dashboard/audit.xlsx?" in page
    for section in AX.SECTIONS:
        for r in (client.get(f"/dashboard/audit.xlsx?{q}&section={section}"), _get(pub["id"], section)):
            assert r.status_code == 200 and r.content[:2] == b"PK" and r.headers["cache-control"] == "no-store"
    assert _get(named["id"], "headline").status_code == 403                 # a named user's analysis: not public
    log = [json.loads(x) for x in settings.AUDIT_LOG.read_text().splitlines()]
    mine = [x for x in log if x["action"] == "audit_download" and x["user"] == settings.PUBLIC_USER]
    assert len(mine) >= 2 * len(AX.SECTIONS)
    monkeypatch.setattr(A.MG, "audit_check", lambda records: {"ok": False, "estimate_mib": 999})
    r = client.get(f"/dashboard/audit.xlsx?{q}&section=headline")
    assert r.status_code == 503                                          # memory safeguard unchanged in public mode


INTERNAL = re.compile(r"\bdecision D-\d\d|Orig_v2|loan sheet|written approval|sign-off located|pooled alternative|"
                      r"by the user|investigation_2026|PRIVATE_loan_level", re.I)


@pytest.mark.parametrize("section", list(AX.SECTIONS))
def test_no_confidential_client_content_in_downloads(section):
    """FinWise, June release: the lender with a protected, client-specific source note (FalconBridge workbook figures
    and named loans). No download carries the note, its borrower names, FalconBridge's own figures or internal
    project wording."""
    from webapp import source_notes as SN
    sel = GB.resolve(P_OLD, "FinWise Bank", "UT", "35323")
    payload = AN.compute(P_OLD, sel, 350000, provisional=False)
    raw = SN.notes().get((P_OLD, "35323"))
    if not raw:
        pytest.skip("protected source-notes file absent (kept outside Git)")
    secret = {raw["title"], raw["falconbridge_source"]} | {x["borrower"] for x in raw["loans"]}
    secret |= {f"{raw['falconbridge_benchmark_cum_def'] * 100:.2f}%", f"{raw['falconbridge_benchmark_loans']:,}"}
    secret = {s for s in secret if s and len(str(s)) > 4}
    a = SV.save(settings.LOCAL_USER, payload, NO_JOB, "both")
    wb = _book(_get(a["id"], section))
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for v in row:
                if isinstance(v, str):
                    assert not any(str(x) in v for x in secret), (ws.title, v[:80])
                    assert not INTERNAL.search(v), (ws.title, v[:120])


def test_dashboard_traceability_and_eligibility_text_is_public_safe():
    page = client.get("/dashboard?period=20260930&name=Shoreham+Bank&state=RI&cert=27417").text
    i, j = page.index('id="elig-card"') if 'id="elig-card"' in page else 0, page.index('id="trace-card"')
    section = page[i:page.index("</details>", j)]
    assert not INTERNAL.search(section), INTERNAL.search(section)


def test_preview_mode_requires_sign_in_for_both_audit_routes(june, monkeypatch):
    import secrets as _s
    from webapp import preview_auth as PA
    pw = _s.token_urlsafe(18)
    monkeypatch.setattr(settings, "AUTH_MODE", "preview")
    monkeypatch.setattr(A, "PREVIEW_USERS", {settings.LOCAL_USER: PA.hash_password(pw, _s.token_bytes(16))})
    PA._failures.clear(); PA._verified.clear()
    q = "period=20260630&name=US+Metro+Bank&state=CA&cert=58310&section=headline"
    for i, path in enumerate((f"/analyses/{june['id']}/audit.xlsx?section=headline", f"/dashboard/audit.xlsx?{q}")):
        r = client.get(path, headers={"X-Forwarded-For": f"203.0.113.{i}"})
        assert r.status_code == 401 and not r.content.startswith(b"PK")
    import base64
    ok = {"Authorization": "Basic " + base64.b64encode(f"{settings.LOCAL_USER}:{pw}".encode()).decode()}
    r = client.get(f"/analyses/{june['id']}/audit.xlsx?section=headline", headers=ok)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    PA._failures.clear(); PA._verified.clear()


@pytest.mark.parametrize("section", list(AX.SECTIONS))
def test_no_borrower_data_in_any_sheet_of_a_saved_analysis_download(june, section):
    sel = GB.resolve(P_OLD, *US_METRO)
    ext, _ = AN.bank_data(P_OLD, sel)
    full = GB.S.extract_bank(sel["bank_name"], sel["bank_state"], GB.periods()[P_OLD], cert=sel["cert"] or None,
                             location_ids=sel["location_ids"], with_excluded=True)
    secret = {r.get(f, "").strip() for r in full["rows"] + full["excluded_rows"]
              for f in ("BorrName", "BorrStreet", "BorrCity")}
    secret = {s for s in secret if len(s) > 6}
    zips = {r.get("BorrZip", "").strip() for r in full["rows"] + full["excluded_rows"]} - {""}
    assert secret and zips
    wb = _book(_get(june["id"], section))
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for v in row:
                if isinstance(v, str):
                    assert v.strip() not in secret, (ws.title, v)
    hdr = next(wb["Loans"].iter_rows(values_only=True))
    assert not any(f in str(h) for h in hdr for f in AX.FORBIDDEN_FIELDS)
    for row in wb["Loans"].iter_rows(min_row=2, values_only=True):
        assert not any(isinstance(v, str) and v in zips for v in row[1:5])   # ZIP never in the identity columns
    # the web cache never holds borrower fields of excluded records
    assert all(not ({"BorrName", "BorrStreet", "BorrCity", "BorrZip"} & set(r)) for r in ext["excluded_rows"])


def test_download_is_logged_and_not_stored(june):
    before = set(Path(tempfile.gettempdir()).glob("audit_*.xlsx"))
    _book(_get(june["id"], "status"))
    assert set(Path(tempfile.gettempdir()).glob("audit_*.xlsx")) <= before
    log = settings.AUDIT_LOG.read_text().splitlines()
    assert any('"audit_download"' in x and june["id"] in x for x in log)
    assert not list((SV.DIR / june["id"]).glob("*.xlsx"))
