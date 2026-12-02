"""Exact documented-difference check of a Step 3 workbook against a validated (stage1-1.2) deliverable.

Rows of PerformanceSummary move in Step 3 (a Date exceptions row follows the reporting year), so cells are matched by row
label and every reference to a PerformanceSummary row is normalised to that row's label before comparison. Each
validated cell must be unchanged or EXACTLY one documented transformation of its validated formula (F1 / F2 / F4 rules of
date_controls, whose outputs are pinned by literal strings in tests/test_date_controls.py). Cells that exist only in the
generated workbook are allowed only in the documented Date exceptions rows / columns and the new Validation sections.
Returns a list of violations (empty = only documented differences)."""
import re

from openpyxl.formula.translate import Translator
from openpyxl.utils import column_index_from_string as CI, get_column_letter as L

import date_controls as DC

PS = "PerformanceSummary"
GRIDS = {"ChargeOffsByVintage": {"rows": {42, 85}, "cols": {"AQ"}},
         "Status_by_Vintage": {"rows": {13}, "cols": set()},
         "OrigAmt_ChgOffs_byNAICs&Vintage": {"rows": set(), "cols": {"DP", "DQ"}},
         "CumPrepayments": {"rows": set(), "cols": {"DP", "DQ"}},
         "ChgOffs_byNAICs&ChgOffYr": {"rows": set(), "cols": {L(CI("NB") + i) for i in range(6)}}}
REF = re.compile(r"(?<![A-Za-z_])((?:'[^']+'|[A-Za-z_][\w.&]*)!)?(\$?[A-Z]{1,3})(\$?)(\d+)(?!\d)")


def _cells(ws):
    return {c.coordinate: c.value for row in ws.iter_rows() for c in row if c.value is not None}


def ps_labels(ws):
    """{row: label} of PerformanceSummary: column A (years resolved through the =A<r-1>+1 chain), else column B."""
    out, year = {}, {}
    for r in range(1, ws.max_row + 1):
        a, b = ws.cell(r, 1).value, ws.cell(r, 2).value
        m = re.fullmatch(r"=A(\d+)\+1", a) if isinstance(a, str) else None
        if isinstance(a, int):
            year[r] = a
        elif m and int(m.group(1)) in year:
            year[r] = year[int(m.group(1))] + 1
        lab = year.get(r, a if a not in (None, "") else b)
        out[r] = f"{lab}"
    seen, uniq = {}, {}
    for r, lab in out.items():
        seen[lab] = seen.get(lab, 0) + 1
        uniq[r] = f"{lab}#{seen[lab]}"
    return uniq


def norm(formula, sheet, labels):
    """Replace the row number of every PerformanceSummary reference by its row label (references on that sheet only)."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return formula

    def sub(m):
        target = (m.group(1) or "").rstrip("!").strip("'") or sheet
        if target != PS:
            return m.group(0)
        return f"{m.group(1) or ''}{m.group(2)}{m.group(3)}<{labels.get(int(m.group(4)), m.group(4))}>"
    return REF.sub(sub, formula)


def candidates(old):
    out = {old}
    try:
        for fd, ev in ((True, True), (True, False), (False, True)):
            a = DC.add_criteria(old, fd, ev)[0]
            out.add(a)
            f2 = DC.f2_age(a)
            if f2:
                out.add(f2)
        if "SUMIF(" in old:
            out.add(DC.add_criteria(DC.sumif_to_sumifs(old))[0])
    except DC.DateControlError:
        pass
    return out


def check_ps(gen, val):
    bad = []
    lg, lv = ps_labels(gen), ps_labels(val)
    rg = {lab: r for r, lab in lg.items()}
    g, v = _cells(gen), _cells(val)
    last_year = max((int(lab.split("#")[0]) for lab in lv.values() if lab.split("#")[0].isdigit()), default=None)
    last_row = next((r for r, lab in lv.items() if lab == f"{last_year}#1"), None)
    for ref, old in v.items():
        col, row = re.match(r"([A-Z]+)(\d+)", ref).groups()
        gr = rg.get(lv[int(row)])
        if gr is None:
            bad.append((PS, ref, "row missing", lv[int(row)]))
            continue
        new = g.get(f"{col}{gr}")
        no, nn = norm(old, PS, lv), norm(new, PS, lg)
        if no == nn:
            continue
        if isinstance(old, str) and old.startswith("=") and any(norm(c, PS, lv) == nn for c in candidates(old)):
            continue
        # the benchmark vintage total (row 20) now ends at the Date exceptions row instead of the last year row
        if isinstance(old, str) and no.replace(f"<{last_year}#1>", f"<{DC.LABEL}#1>") == nn:
            continue
        # P-03 (approved 2026-12-02): LIQUID (%) on a vintage-year row is exactly the template's own LIQUID formula of
        # its last vintage row, translated to this row (with the documented F4 criteria)
        if col == P03_COL and lv[int(row)].split("#")[0].isdigit() and last_row and \
                any(norm(c, PS, lv) == nn for c in candidates(Translator(v[f"{col}{last_row}"], f"{col}{last_row}")
                                                              .translate_formula(ref))):
            continue
        bad.append((PS, ref, old, new))
    dx = rg.get(f"{DC.LABEL}#1")
    known = {rg[lab] for lab in lv.values() if lab in rg}
    for ref, new in g.items():
        col, row = re.match(r"([A-Z]+)(\d+)", ref).groups()
        if int(row) in known:
            continue
        if int(row) != dx:
            bad.append((PS, ref, "unexpected new cell", new))
        elif CI(col) in range(CI("K"), CI("W") + 1) and isinstance(new, str) and DC.VINTAGE in new:
            bad.append((PS, ref, "Date exceptions row still keyed on the vintage year", new))
    return bad


BUILDERS = {"ChargeOffsByVintage": lambda ws: DC.charge_offs_by_vintage(ws),
            "Status_by_Vintage": lambda ws: DC.status_by_vintage(ws),
            "OrigAmt_ChgOffs_byNAICs&Vintage": lambda ws: DC.vintage_columns(
                ws, [("E", "AN", "charge-off amount by vintage"), ("AR", "CA", "origination volume by vintage")], ["DP", "DQ"], ""),
            "CumPrepayments": lambda ws: DC.vintage_columns(
                ws, [("E", "AN", "prepayments by vintage"), ("AR", "CA", "origination volume by vintage")], ["DP", "DQ"], ""),
            "ChgOffs_byNAICs&ChgOffYr": lambda ws: DC.charge_off_years(ws)}


def check_grid(name, gen, expected, lg, lv):
    """`expected` = the validated sheet with the documented F4 builder applied: the generated sheet must equal it cell
    for cell (references to PerformanceSummary rows compared by row label) - no other change, no other new cell, and
    every Date exceptions cell exactly as documented."""
    BUILDERS[name](expected)
    g, e = _cells(gen), _cells(expected)
    return [(name, ref, e.get(ref), g.get(ref)) for ref in sorted(set(g) | set(e))
            if norm(g.get(ref), name, lg) != norm(e.get(ref), name, lv)]


def check_foia(gen, val):
    bad = []
    at = CI("AT")
    for r in range(2, val.max_row + 1):
        old, new = val.cell(r, at).value, gen.cell(r, at).value
        if old is None:
            continue
        want = Translator(DC.AT_F1, "AT2").translate_formula(f"AT{r}")
        if new != want:
            bad.append(("FOIA", f"AT{r}", old, new))
        for c in range(1, val.max_column + 1):
            if c != at and gen.cell(r, c).value != val.cell(r, c).value:
                bad.append(("FOIA", f"{L(c)}{r}", val.cell(r, c).value, gen.cell(r, c).value))
        if len(bad) > 20:
            break
    return bad


P03_COL = "V"
# P-03 (approved 2026-12-02): % Cum. Loss and LIQUID (%) checked on every vintage row and the Date exceptions row
P03_CHECKS = ("% Cum. Loss", "LIQUID (%)")
NEW_VALIDATION_SECTIONS = ("Reconciliation (F5)",)
NEW_VALIDATION_CHECKS = ("Date exceptions row",)
F2_CHECKS = {"Avg. Loan Age (mths)": "Avg. Loan Age (mths) - active loans with a valid age"}


def check_validation(gen, val, gen_ps, val_ps, f3_cells):
    """Rows keyed by (section, check, occurrence). Columns A-G equal (row references normalised; the F2 label and its
    expected value / template formula documented); H-J exactly the F3 formulas at the generated row."""
    bad = []
    lg, lv = ps_labels(gen_ps), ps_labels(val_ps)

    def rows(ws):
        out, seen = {}, {}
        for r in range(6, ws.max_row + 1):
            k = (ws.cell(r, 1).value, ws.cell(r, 2).value)
            if k == (None, None):
                continue
            seen[k] = seen.get(k, 0) + 1
            out[k + (seen[k],)] = r
        return out
    rg, rv = rows(gen), rows(val)
    exp_f3 = f3_cells(gen.max_row)
    last_year = max((int(x.split("#")[0]) for x in lv.values() if x.split("#")[0].isdigit()), default=None)
    # F4 (documented): the benchmark vintage-total checks now include the Date exceptions row
    rename = lambda sec: re.sub(r"\(vintages 1999-(\d{4}), lender's industries\)",                   # noqa: E731
                                r"(vintages 1999-\1 and Date exceptions, lender's industries)", str(sec))
    for k, r in rv.items():
        k2 = (rename(k[0]) if k[0] else k[0], F2_CHECKS.get(k[1], k[1]), k[2])
        if k2 not in rg:
            bad.append(("Validation", f"row {r}", "check missing", k))
            continue
        q = rg[k2]
        for c in range(1, 8):
            old, new = val.cell(r, c).value, gen.cell(q, c).value
            if c == 2 and k2[1] != k[1]:
                continue                                                  # documented F2 label
            if c == 7:
                old, new = norm(old, "Validation", lv), norm(new, "Validation", lg)
            if c == 3:
                old, new = norm("=" + str(old), "Validation", lv), norm("=" + str(new), "Validation", lg)
            if c == 5 and old != new:                                     # the PerformanceSummary formula shown
                nn = norm("=" + str(new), PS, lg)
                if any(norm(x, PS, lv) == nn for x in candidates("=" + str(old))):
                    continue                                              # same formula (rows by label), or F2 / F4
                if k2[0] != k[0] and norm("=" + str(old), PS, lv).replace(f"<{last_year}#1>", f"<{DC.LABEL}#1>") == nn:
                    continue                                              # vintage total now ends at Date exceptions
            if c == 1 and k2[0] != k[0]:
                continue                                                  # documented section rename (F4)
            if c == 6 and (k2[1] != k[1] or k2[0] != k[0]):
                continue                                                  # F2 / F4 expected values
            if c == 4 and isinstance(old, str) and new == old.replace("FirstDisbursementDate (year)",
                                                                       "FirstDisbursementDate (year), on or before the AsOfDate"):
                continue                                                  # F4 wording of the vintage-row source fields
            if old != new:
                bad.append(("Validation", f"{L(c)}{q}", old, new))
    for k, q in rg.items():
        if not any(k[:1] == (sec,) or str(k[0]).startswith(sec) for sec in NEW_VALIDATION_SECTIONS) and \
                (k[0], k[1]) not in {(rename(a) if a else a, F2_CHECKS.get(b, b)) for a, b, _ in rv} and \
                not any(str(k[0]).startswith(x) for x in NEW_VALIDATION_CHECKS) and \
                not (k[1] in P03_CHECKS and str(k[0]).startswith("Vintage ")):
            bad.append(("Validation", f"row {q}", "unexpected new check", k))
    for ref, want in exp_f3.items():
        if gen[ref].value != want:
            bad.append(("Validation", ref, "F3 cell", gen[ref].value))
    return bad


def check_combined_vintage(name, gen, val):
    """Combined_Vintage*: rows keyed by column G (vintage year); every validated row unchanged; one new row keyed by the
    Date exceptions label (SBA loans disbursed after the AsOfDate)."""
    def rows(ws):
        out = {}
        for r in range(4, ws.max_row + 1):
            k = ws.cell(r, 7).value
            if k is not None:
                out[k] = (r, [ws.cell(r, c).value for c in range(8, 30)])
        return out
    rg, rv = rows(gen), rows(val)
    bad = []
    report_year = max(k for k in rg if isinstance(k, int))
    # documented F4 move: rows of years after the reporting year, and loans of the reporting year disbursed after the
    # AsOfDate, become the Date exceptions row - column by column the amounts must add up exactly
    if DC.LABEL in rg:
        dx = rg[DC.LABEL][1]
        later = [v for k, (_, v) in rv.items() if isinstance(k, int) and k > report_year]
        moved = [(a - b) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else 0
                 for a, b in zip(rv.get(report_year, (0, [0] * 22))[1], rg.get(report_year, (0, [0] * 22))[1])]
        for i, x in enumerate(dx):
            if isinstance(x, (int, float)):
                want = sum(v[i] for v in later if isinstance(v[i], (int, float))) + moved[i]
                if abs(x - want) > 1e-6 * max(1, abs(want)):
                    bad.append((name, f"{DC.LABEL} col {i}", want, x))
    for k, (r, vals) in rv.items():
        if k not in rg:
            if not (isinstance(k, int) and k > report_year):
                bad.append((name, f"G{r}", "row missing", k))
            continue
        if k == report_year:
            continue                                                       # checked through the Date exceptions sum
        rr, gvals = rg[k]
        if [norm(x, name, {}) for x in gvals] != [Translator(x, f"H{r}").translate_formula(f"H{rr}") if isinstance(x, str)
                                                   and x.startswith("=") else x for x in vals]:
            bad.append((name, f"row {r}", vals[:4], gvals[:4]))
    extra = set(rg) - set(rv)
    if extra != {DC.LABEL}:
        bad.append((name, "rows", "unexpected new rows", sorted(map(str, extra))))
    return bad


BENCH_NOTE_OLD = "Loans disbursed after the template's last vintage row (2026)"
BENCH_NOTE_NEW = "Loans disbursed after the reporting date (Date exceptions row)"


def check_benchmark_notes(gen, val, lg=None, lv=None):
    rg = [[c for c in row] for row in gen.iter_rows(values_only=True)]
    rv = [[c for c in row] for row in val.iter_rows(values_only=True)]
    bad = []
    if len(rg) != len(rv):
        return [("Benchmark_Notes", "rows", len(rv), len(rg))]
    for i, (a, b) in enumerate(zip(rv, rg), start=1):
        if a == b:
            continue
        if a and a[0] == BENCH_NOTE_OLD and b[0] == BENCH_NOTE_NEW and a[1] == b[1] and \
                str(b[2]).startswith("Published dates kept; included in sector rows and row 6"):
            continue                                                       # documented F4 wording (same loan list)
        if lg and len(a) == len(b) and all(x == y or (isinstance(x, str) and isinstance(y, str) and
                                                      norm("=" + x, PS, lv) == norm("=" + y, PS, lg)) for x, y in zip(a, b)):
            continue                                                       # flagged cell ranges moved with their rows
        bad.append(("Benchmark_Notes", f"row {i}", a, b))
    return bad


def violations(generated, validated, f3_cells):
    from openpyxl import load_workbook
    g, v = load_workbook(generated), load_workbook(validated)
    x = load_workbook(validated)                                           # transformed copy (expected grids)
    bad = check_ps(g[PS], v[PS])
    lg, lv = ps_labels(g[PS]), ps_labels(v[PS])
    for name in GRIDS:
        bad += check_grid(name, g[name], x[name], lg, lv)
    bad += check_foia(g["FOIA"], v["FOIA"])
    for name in v.sheetnames:
        if name.startswith("Combined_Vintage"):
            bad += check_combined_vintage(name, g[name], v[name])
    bad += check_benchmark_notes(g["Benchmark_Notes"], v["Benchmark_Notes"], lg, lv)
    bad += check_validation(g["Validation"], v["Validation"], g[PS], v[PS], f3_cells)
    return bad
