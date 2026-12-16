"""F-006 (client decision 15 December 2026) baseline helper for the tests that compare the application with an older
commit run from a `git archive` (6e99148). Those commits predate the rule that a loan whose PaidInFullDate or
ChargeOffDate is earlier than its FirstDisbursementDate is excluded from every analysis, so they are run on an ISOLATED
COPY of the release with exactly those loans removed; the original FOIA files are never modified. With equivalent
loan populations the older code and the candidate must agree, apart from the intentional differences listed by the
calling test. The rule is restated here (csv module and dates only), not imported from the application."""
import csv
import shutil
from datetime import date
from pathlib import Path


def _day(t):
    t = (t or "").strip()
    if not t:
        return None
    try:
        if "/" in t:
            m, d, y = t.split("/")
            return date(int(y), int(m), int(d))
        return date.fromisoformat(t[:10])
    except ValueError:
        return None


def excluded_by_f006(row):
    """An otherwise eligible loan (LoanStatus present and not CANCLD, FirstDisbursementDate present) whose payoff or
    charge-off is dated before its first disbursement."""
    st = (row.get("LoanStatus") or "").strip()
    fd = _day(row.get("FirstDisbursementDate"))
    if not st or st == "CANCLD" or fd is None:
        return False
    return any(e is not None and e < fd for e in (_day(row.get("PaidInFullDate")), _day(row.get("ChargeOffDate"))))


def filtered_source_data(src_root, dst_root, periods):
    """dst_root/<period>, for each period: a copy of src_root/<period> without the F-006 loans (every other file as
    published; every other row with the same values); every other release folder is linked unchanged. Returns
    {period: records removed}."""
    src_root, dst_root = Path(src_root), Path(dst_root)
    periods = [periods] if isinstance(periods, str) else list(periods)
    dst_root.mkdir(parents=True, exist_ok=True)
    for p in src_root.iterdir():
        if p.name not in periods and not (dst_root / p.name).exists():
            (dst_root / p.name).symlink_to(p.resolve())
    return {period: _filter_release(src_root / period, dst_root / period) for period in periods
            if (src_root / period).exists()}


def link_tree(d, root, periods):
    """An archived older commit in d: filtered source data (F-006), its OWN output folder (its own caches; the
    validated reference workbooks linked read-only), reference and protected_config linked."""
    removed = filtered_source_data(root / "source_data", d / "source_data", periods)
    (d / "output").mkdir()
    for p in (root / "output").iterdir() if (root / "output").exists() else ():
        if p.is_dir() and p.name.isdigit():
            (d / "output" / p.name).symlink_to(p.resolve())
    for link in ("reference", "protected_config"):
        if (root / link).exists():
            (d / link).symlink_to((root / link).resolve())
    return removed


def _filter_release(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    removed = 0
    for f in sorted(src.iterdir()):
        if not (f.suffix.lower() == ".csv" and "7a" in f.name):
            shutil.copy2(f, dst / f.name)
            continue
        with open(f, newline="", encoding="utf-8-sig") as fin, open(dst / f.name, "w", newline="", encoding="utf-8") as fo:
            rd = csv.reader(fin)
            head = next(rd)
            w = csv.writer(fo, lineterminator="\r\n")
            w.writerow(head)
            for vals in rd:
                if excluded_by_f006(dict(zip(head, vals))):
                    removed += 1
                    continue
                w.writerow(vals)
    return removed


# ---------------------------------------------------------------- intentional F-006 differences (each asserted exactly)
# 1. data_quality: the candidate still classifies (and discloses) the 641 excluded loans - categories D (4) and E (637;
#    one also A: disbursed 2028-06-18) with the treatment "Excluded from every analysis"; the filtered copy holds none.
#    Its version is dq-1.2, and its file checksums are those of the original files (the copy's differ).
# 2. Wording: the audit Filters rule names the new exclusion; the README "Versions" row lists dq-1.2; the dashboard's
#    status provenance names "paid in full / charged off before it".
# Everything else - every financial figure, page and workbook cell - must be identical.
EXCLUDED_LOANS, EXCLUDED_D, EXCLUDED_E, EXCLUDED_FY2000 = 641, 4, 637, 637
OLD_STATUS_NOTE = "; records without FirstDisbursementDate excluded (application rule)"
NEW_STATUS_NOTE = ("; records without FirstDisbursementDate, or paid in full / charged off before it, excluded "
                   "(application rule)")


def check_data_quality(new, old):
    """The only data_quality differences are the disclosed F-006 loans, the version and the file checksums."""
    assert new["version"].startswith("dq-1.2") and old["version"].startswith("dq-1.1")
    cat = {c["code"]: c for c in new["categories"]}
    for code in ("D", "E"):
        assert cat[code]["treatment"] == "Excluded from every analysis; counted and disclosed here"
    n, o = new["scopes"]["release"], old["scopes"]["release"]
    assert n["categories"]["D"]["loans"] - o["categories"]["D"]["loans"] == EXCLUDED_D
    assert n["categories"]["E"]["loans"] - o["categories"]["E"]["loans"] == EXCLUDED_E
    assert n["eligible"] - o["eligible"] == EXCLUDED_LOANS
    nc, oc = new["classification"]["release"], old["classification"]["release"]
    assert nc["all"]["loans"] - oc["all"]["loans"] == EXCLUDED_LOANS
    assert nc["fy2000"]["loans"] - oc["fy2000"]["loans"] == EXCLUDED_FY2000
    assert [f["name"] for f in new["files"]] == [f["name"] for f in old["files"]]


def without(d, *keys):
    return {k: v for k, v in d.items() if k not in keys}


def same_payload(new, old):
    """Every key but data_quality identical, apart from two asserted texts (the status-provenance sentence of the
    eligibility reconciliation and the data-quality version stamp); data_quality differs only as documented."""
    import copy
    n = copy.deepcopy(without(new, "data_quality"))
    o = without(old, "data_quality")
    if n.get("versions", {}).get("data_quality_classification"):
        assert n["versions"]["data_quality_classification"].startswith("dq-1.2")
        assert o["versions"]["data_quality_classification"].startswith("dq-1.1")
        n["versions"]["data_quality_classification"] = o["versions"]["data_quality_classification"]
    for e in (n.get("eligibility") or {}).get("status_map", []):
        if e.get("source", "").endswith(NEW_STATUS_NOTE):
            e["source"] = e["source"][:-len(NEW_STATUS_NOTE)] + OLD_STATUS_NOTE
    if isinstance(o.get("static_pool"), dict) and isinstance(n.get("static_pool"), dict):
        # Static Pool simplification (client request 16 December 2026): the chart-only keys left the payload; every
        # other static-pool value is still compared
        assert not {"default_vintages", "band_labels"} & set(n["static_pool"])
        o = dict(o, static_pool={k: v for k, v in o["static_pool"].items() if k not in ("default_vintages", "band_labels")})
    assert n == o
    check_data_quality(new["data_quality"], old["data_quality"])


def norm_page(t):
    """A dashboard page with its JSON payload removed (compared through same_payload) and the F-006 status wording
    restored to the earlier sentence (asserted present)."""
    import re
    if NEW_STATUS_NOTE in t:
        t = t.replace(NEW_STATUS_NOTE, OLD_STATUS_NOTE)
    t = without_static_pool(t)
    return re.sub(r'<script id="payload" type="application/json">.*?</script>', "<payload>", t, flags=re.S)


STATIC_POOL_REGIONS = (
    ('<div class="sub" id="sub-staticpool">', "<!-- ============================================================ Benchmark Analysis -->"),
    ("  const SP = P.static_pool || null;", "  // ------------------------------------------------------------ Benchmark Analysis"))
OLD_STATIC_POOL_COMMENT = (
    "  // static pool (ChargeOffsByVintage): every figure comes from the payload; curves are the running totals computed\n"
    "  // server-side, so nothing is calculated here. Colour follows the vintage (older = darker), never the selection.\n")


def without_static_pool(html):
    """A dashboard page minus the Static Pool sub-tab's markup and script, the region the Static Pool simplification
    (client request 16 December 2026) rewrote; pages without the region are returned unchanged. The region itself is
    tested in tests/test_webapp.py (test_static_pool_page_keeps_existing_sub_tabs_and_labels)."""
    for a, b in STATIC_POOL_REGIONS:
        if a in html and b in html:
            i, j = html.index(a), html.index(b)
            html = html[:i] + html[j:]
    html = html.replace(OLD_STATIC_POOL_COMMENT, "")
    # Release 2 (owner, 16 December 2026): the dashboard filter-bar label "Analysis horizon" reads "Loan Origination";
    # the only wording change, mapped back so the rest of the page is still compared byte for byte
    return html.replace(NEW_FILTER_LABEL, OLD_FILTER_LABEL)


OLD_FILTER_LABEL = '<span class="inline">Analysis horizon</span>'
NEW_FILTER_LABEL = '<span class="inline">Loan Origination</span>'


def same_book(new, old):
    """Audit workbooks: every cell identical except the Filters eligibility rule (names F-006) and the README
    Versions row (dq-1.2)."""
    assert set(new) == set(old)
    for sheet in new:
        a, b = new[sheet], old[sheet]
        assert len(a) == len(b), sheet
        for i, (ra, rb) in enumerate(zip(a, b)):
            if ra == rb:
                continue
            if sheet == "Filters" and ra[0] == "Eligible":
                assert "PaidInFullDate / ChargeOffDate is earlier than FirstDisbursementDate" in ra[1]
                continue
            if sheet == "README" and ra[0] == "Versions":
                assert "dq-1.2" in ra[1] and "dq-1.1" in rb[1]
                assert ra[1].replace("dq-1.2", "dq-1.1").split(" (categories")[0] == rb[1].split(" (categories")[0]
                continue
            raise AssertionError((sheet, i, ra, rb))


def same_view(key, new, old):
    """A page (text), an audit workbook (sheet -> rows) or a JSON view, compared as documented above."""
    if isinstance(new, str):
        assert norm_page(new) == norm_page(old), key
    elif isinstance(new, dict) and "README" in new:
        same_book(new, old)
    else:
        assert new == old, key


# ---------------------------------------------------------------- workbook attribution (validated deliverable -> new)
SECTOR_SHEETS = {"Combined_Sector": lambda g, t: True, "Combined_Sector_Small": lambda g, t: g <= 350000,
                 "Combined_Sector_Standard": lambda g, t: g > 350000, "Combined_Sector_CRE": lambda g, t: t > 120,
                 "Combined_Sector_Non-CRE": lambda g, t: t <= 120}
COLS = (8, 9, 11, 14, 15, 17, 20, 23)       # loans, outstanding loans, charge-off loans, $, outstanding $, charge-off $,
                                            # charge-off amount, paid-in-full $ (benchmark.py Orig_v2 layout)


def _num(t):
    t = (t or "").strip()
    return float(t) if t else 0.0


def excluded_benchmark_loans(foia_dir, as_of):
    """The F-006 loans of the workbook benchmark population (ApprovalFiscalYear >= 2000), read from the raw files."""
    out = []
    for f in sorted(Path(foia_dir).glob("FOIA*7a*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                fy = r.get("ApprovalFiscalYear") or ""
                if excluded_by_f006(r) and fy.strip() and float(fy) >= 2000:
                    out.append(r)
    return out


def _contribution(rows, key):
    exp = {}
    for r in rows:
        g = round(_num(r.get("GrossApproval")))
        hasp, hasc = bool((r.get("PaidInFullDate") or "").strip()), bool((r.get("ChargeOffDate") or "").strip())
        e = exp.setdefault(key(r), dict.fromkeys(COLS, 0.0))
        e[8] += 1
        e[14] += g
        if not hasp and not hasc:
            e[9] += 1
            e[15] += g
        if hasc:
            e[11] += 1
            e[17] += g
            e[20] += round(_num(r.get("GrossChargeOffAmount")))
        if hasp:
            e[23] += g
    return exp


def _sheet_rows(ws):
    out = {}
    for row in ws.iter_rows(min_row=4, values_only=True):
        if len(row) > 6 and row[6] is not None:
            out[row[6]] = {c: (row[c - 1] or 0) for c in COLS}
    return out


def unexplained_benchmark_changes(generated, validated, foia_dir, bank_industries, as_of, dx_label):
    """Every changed cell of the Combined_Sector* and Combined_Vintage* sheets and of the benchmark population totals
    (PerformanceSummary row 5) must equal the contribution of the F-006 loans removed, computed from the raw files.
    Returns the cells that it does not explain (empty = every difference is the approved exclusion)."""
    from openpyxl import load_workbook
    g, v = load_workbook(generated, read_only=True), load_workbook(validated, read_only=True)
    loans = excluded_benchmark_loans(foia_dir, as_of)
    ind = lambda r: r.get("NaicsDescription") or "N/A"                                         # noqa: E731
    bad = []

    def check(name, rows, vintage):
        o, n = _sheet_rows(v[name]), _sheet_rows(g[name])
        if vintage:     # loans disbursed after the AsOfDate: the Date exceptions row, or (a deliverable from before
            dx = dx_label in o or dx_label in n          # that row existed, F4) their own vintage row
            key = lambda r: (dx_label if dx and _day(r["FirstDisbursementDate"]) > as_of     # noqa: E731
                             else _day(r["FirstDisbursementDate"]).year)
            if dx and dx_label not in o:
                key = lambda r: _day(r["FirstDisbursementDate"]).year                       # noqa: E731
        else:
            key = ind
        exp = _contribution(rows, key)
        for k in set(o) | set(n):
            for c in COLS:
                delta = (o.get(k, {}).get(c, 0) or 0) - (n.get(k, {}).get(c, 0) or 0)
                if abs(delta - exp.get(k, {}).get(c, 0)) > 0.5:
                    bad.append((name, k, c, delta, exp.get(k, {}).get(c, 0)))
    for name, keep in SECTOR_SHEETS.items():
        rows = [r for r in loans if keep(round(_num(r["GrossApproval"])), _num(r["TermInMonths"]))]
        check(name, rows, False)
        vname = name.replace("Combined_Sector", "Combined_Vintage")
        if vname in g.sheetnames:
            check(vname, [r for r in rows if ind(r).casefold() in bank_industries], True)
    ps_g, ps_v = g["PerformanceSummary"], v["PerformanceSummary"]
    n_ex, d_ex = len(loans), sum(round(_num(r["GrossApproval"])) for r in loans)
    for col in ("X", "AJ", "AV", "BH", "BT"):
        from openpyxl.utils import column_index_from_string as CI, get_column_letter as L
        y = L(CI(col) + 1)
        for c, want in ((col, n_ex), (y, d_ex)):
            a, b = ps_v[f"{c}5"].value, ps_g[f"{c}5"].value
            if a != b and (a or 0) - (b or 0) != want:
                bad.append(("PerformanceSummary", f"{c}5", a, b, want))
    return bad


def bank_industries(foia_dir, name, state, cert=""):
    """Industries (casefold) of a lender's eligible loans after F-006: the industry-matched benchmark's industries."""
    out = set()
    for f in sorted(Path(foia_dir).glob("FOIA*7a*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                if r["BankName"] != name or r["BankState"] != state or (cert and r["BankFDICNumber"].strip().lstrip("0") != cert):
                    continue
                if (r["LoanStatus"] or "").strip() in ("", "CANCLD") or not r["FirstDisbursementDate"].strip():
                    continue
                if not excluded_by_f006(r):
                    out.add((r["NaicsDescription"] or "N/A").casefold())
    return out


PS_BENCHMARK_TOTALS = {f"{c}5" for c in ("X", "Y", "AJ", "AK", "AV", "AW", "BH", "BI", "BT", "BU")}


def attributed_violation(v):
    """A Step 3 checker finding inside the benchmark cells that unexplained_benchmark_changes has attributed to F-006."""
    return str(v[0]).startswith("Combined_Vintage") or (v[0] == "PerformanceSummary" and v[1] in PS_BENCHMARK_TOTALS)


GROUP_SHEETS = {"All SBA 7(a)": "Combined_Vintage", "Standard": "Combined_Vintage_Standard",
                "Small": "Combined_Vintage_Small", "Non-CRE": "Combined_Vintage_Non-CRE", "CRE": "Combined_Vintage_CRE"}


def unexplained_derived_cells(generated, findings, foia_dir, as_of):
    """The Validation and Benchmark_Notes findings that are NOT derived from the attributed benchmark cells.
    Validation: a benchmark reconciliation row equals the total recomputed from the generated (attributed) sheets -
    row 5 = Combined_Sector totals, row 6 per group = the Combined_Vintage* sheet's loans, $ and defaulted $ / $.
    Benchmark_Notes: the population sentence quotes those totals and the F-006 exclusion; the 'disbursed after the
    reporting date' line named a loan that F-006 excludes (and now says none)."""
    from openpyxl import load_workbook
    wb = load_workbook(generated, read_only=True)
    tot = {}
    for name in ["Combined_Sector"] + list(GROUP_SHEETS.values()):
        rows = [r for r in wb[name].iter_rows(min_row=4, values_only=True) if len(r) > 6 and r[6] is not None]
        tot[name] = {c: sum((r[c - 1] or 0) for r in rows) for c in (8, 14, 17)}
    val = {i: r for i, r in enumerate(wb["Validation"].iter_rows(values_only=True), 1)}
    loans = excluded_benchmark_loans(foia_dir, as_of)
    out = []
    for f in findings:
        sheet, ref = f[0], f[1]
        if sheet == "Validation":
            row = val[int(ref[1:])]
            section, label, value = str(row[0]), str(row[1]), row[5]
            if section.startswith("Benchmark population"):
                want = tot["Combined_Sector"][8] if "loans" in label.lower() else tot["Combined_Sector"][14]
            else:
                grp = next((g for g in GROUP_SHEETS if section.startswith(f"Benchmark {g}:")), None)
                t = tot[GROUP_SHEETS[grp]] if grp else None
                want = None if t is None else (t[8] if label.startswith("# of Loans") else t[14] if
                                               label.startswith("Orig. Bal.") else t[17] / t[14] if
                                               label.startswith("% Cum. Defaulted") else None)
            if want is None or abs(float(value) - want) > 1e-9 * max(1.0, abs(want)):
                out.append(f)
        elif sheet == "Benchmark_Notes" and ref == "row 9":
            text = " ".join(str(x) for x in f[3] if x)
            if f"{tot['Combined_Sector'][8]:,} loans" not in text or f"${tot['Combined_Sector'][14]:,}" not in text:
                out.append(f)
        elif sheet == "Benchmark_Notes" and ref == "row 30":
            old_text, new_text = " ".join(str(x) for x in f[2] if x), " ".join(str(x) for x in f[3] if x)
            named = [r for r in loans if f"FirstDisbursementDate {r['FirstDisbursementDate'][:10]}" in old_text]
            if not named or "none" not in new_text:
                out.append(f)
        else:
            out.append(f)
    return out
