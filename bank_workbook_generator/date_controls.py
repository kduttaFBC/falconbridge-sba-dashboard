"""F1 / F2 / F4 workbook controls (approved locally 2026-11-29), applied to the GENERATED COPY only.

F1  loan age: FOIA!AT gives an age only for an active loan whose FirstDisbursementDate is a date on or before the
    AsOfDate (FOIA!$AW$2); otherwise "" (never 0 and never an error). A valid age of 0 months stays 0.
F2  every average loan age divides by the number of active loans WITH a valid age (COUNTIFS(FOIA!$AT:$AT,">=0",...))
    and is "n/a" when there is none.
F4  Date exceptions. A year row or column holds a loan only when its FirstDisbursementDate is on or before the AsOfDate
    and - for payoff / charge-off year columns - the event date too. Every other record goes to a separately labelled
    "Date exceptions" row or column, so the year grids plus the exceptions reconcile to the complete population (F5).
    Source dates are never changed: the FOIA tab and the Data_Quality_Exceptions sheet keep the published values.

Criteria are added inside SUMIFS / COUNTIFS with the formula tokenizer (exact round trip checked for every formula;
any formula that does not round-trip, or a vintage / event criterion inside a function that cannot take more criteria,
stops generation instead of being changed approximately).
"""
import re

from openpyxl.formula.tokenizer import Token, Tokenizer

AS_OF = "FOIA!$AW$2"
FD, PIF_DATE, CO_DATE = "FOIA!$S:$S", "FOIA!$AJ:$AJ", "FOIA!$AK:$AK"
VINTAGE, PIF_YEAR, CO_YEAR = "FOIA!$AO:$AO", "FOIA!$AP:$AP", "FOIA!$AQ:$AQ"
ON_OR_BEFORE, AFTER = f'"<="&{AS_OF}', f'">"&{AS_OF}'
LABEL = "Date exceptions"
ROW_LABEL = "Date exceptions: disbursed after the reporting date (published dates; see Data_Quality_Exceptions)"
COL_LABEL = "Date exceptions: event or disbursement after the reporting date"

AT_ORIGINAL = '=IF(AX2="EXEMPT",DATEDIF(S2,$AW$2,"m"),"")'
AT_F1 = '=IF(AX2="EXEMPT",IF(ISNUMBER(S2),IF(S2<=$AW$2,DATEDIF(S2,$AW$2,"m"),""),""),"")'
Q_PATTERN = re.compile(r'^=IF\(L(\d+)=0,0,SUMIFS\(FOIA!\$AT:\$AT,(.+)\)/L\1\)$')


class DateControlError(RuntimeError):
    pass


def patch_age_helper(helper_formula):
    """F1 for the FOIA!AT helper (template row 2). Guarded: the template must hold the known original formula."""
    if helper_formula != AT_ORIGINAL:
        raise DateControlError(f"Template FOIA!AT2 is {helper_formula!r}, expected {AT_ORIGINAL!r}; F1 not applied.")
    return AT_F1


def f2_age(formula):
    """F2 for a PerformanceSummary Q cell: '=IF(L<r>=0,0,SUMIFS(AT,crit)/L<r>)' -> valid-age average or "n/a"."""
    m = Q_PATTERN.match(formula)
    if not m:
        return None
    crit = m.group(2)
    n = f'COUNTIFS(FOIA!$AT:$AT,">=0",{crit})'
    return f'=IF({n}=0,"n/a",SUMIFS(FOIA!$AT:$AT,{crit})/{n})'


# ------------------------------------------------------------------ criteria insertion
def _tokens(formula):
    items = Tokenizer(formula).items
    if "=" + "".join(t.value for t in items) != formula:
        raise DateControlError(f"Formula does not round-trip through the tokenizer: {formula[:120]}")
    return items


def _args(items, start):
    """Indices of the top-level argument separators and the closing token of the function opened at items[start]."""
    depth, seps = 0, []
    for i in range(start + 1, len(items)):
        t = items[i]
        if t.subtype == Token.OPEN:
            depth += 1
        elif t.subtype == Token.CLOSE:
            if depth == 0:
                return seps, i
            depth -= 1
        elif t.type == Token.SEP and t.subtype == Token.ARG and depth == 0:
            seps.append(i)
    raise DateControlError("Unbalanced formula")


_MEMO = None          # {(formula, fd, events): result} while apply_grids runs (Workstream B), otherwise None


def add_criteria(formula, fd=True, events=True):
    """add_criteria with per-generation memoisation: the rewrite is a pure text -> text function, and the template's
    grids repeat the same formulas and arguments many thousands of times. The memo exists only during apply_grids and
    is released afterwards; an error is never cached (it propagates as before)."""
    memo = _MEMO
    if memo is None:
        return _add_criteria(formula, fd, events)
    key = (formula, fd, events)
    out = memo.get(key)
    if out is None:
        out = memo[key] = _add_criteria(formula, fd, events)
    return out


def _add_criteria(formula, fd=True, events=True):
    """mode 'valid': every SUMIFS / COUNTIFS with a vintage, PIF-year or charge-off-year criterion also requires the
    disbursement (and that event) on or before the AsOfDate. Returns (new formula, number of functions changed).
    SUMIF(range, crit, sum) on a vintage criterion is rewritten as the equivalent SUMIFS first."""
    items = _tokens(formula)
    out, i, changed = [], 0, 0
    while i < len(items):
        t = items[i]
        name = t.value.upper() if t.type == Token.FUNC and t.subtype == Token.OPEN else None
        if name in ("SUMIFS(", "COUNTIFS(", "SUMIF(", "COUNTIF("):
            seps, close = _args(items, i)
            bounds = [i] + seps + [close]
            args = ["".join(x.value for x in items[a + 1:b]) for a, b in zip(bounds, bounds[1:])]
            ranges = set(args)
            keys = [k for k in (VINTAGE, PIF_YEAR, CO_YEAR) if k in ranges]
            if keys:
                if name in ("SUMIF(", "COUNTIF("):
                    if name == "COUNTIF(" or len(args) != 3:
                        raise DateControlError(f"Cannot add date criteria to {name} in {formula[:120]}")
                    args = [args[2], args[0], args[1]]                 # SUMIF(r,c,s) -> SUMIFS(s,r,c)
                    name = "SUMIFS("
                extra = [FD, ON_OR_BEFORE] if fd else []
                if events and PIF_YEAR in keys:
                    extra += [PIF_DATE, ON_OR_BEFORE]
                if events and CO_YEAR in keys:
                    extra += [CO_DATE, ON_OR_BEFORE]
                if not extra:
                    out.append("".join(x.value for x in items[i:close + 1]))
                    i = close + 1
                    continue
                inner = ",".join(add_criteria("=" + a, fd, events)[0][1:] for a in args + extra)
                out.append(f"{name[:-1]}({inner})")
                changed += 1
                i = close + 1
                continue
        out.append(t.value)
        i += 1
    return "=" + "".join(out), changed


def _replace_keyed(formula, key, build):
    """Replace every SUMIFS / COUNTIFS that has the criterion range `key` by build(name, first_arg, pairs) text."""
    items = _tokens(formula)
    out, i, done = [], 0, 0
    while i < len(items):
        t = items[i]
        name = t.value.upper() if t.type == Token.FUNC and t.subtype == Token.OPEN else None
        if name in ("SUMIFS(", "COUNTIFS("):
            seps, close = _args(items, i)
            bounds = [i] + seps + [close]
            args = ["".join(x.value for x in items[a + 1:b]) for a, b in zip(bounds, bounds[1:])]
            first = 1 if name == "SUMIFS(" else 0
            pairs = [(args[j], args[j + 1]) for j in range(first, len(args) - 1, 2)]
            if any(r == key for r, _ in pairs):
                out.append(build(name[:-1], args[:first], pairs))
                done += 1
                i = close + 1
                continue
        out.append(t.value)
        i += 1
    if not done:
        raise DateControlError(f"No {key} criterion in {formula[:120]}")
    return "=" + "".join(out)


EVENT_DATE = {PIF_YEAR: PIF_DATE, CO_YEAR: CO_DATE}


def exception_column(formula, key):
    """Date-exceptions COLUMN of a column-only grid (no exceptions row): for an event-year key, every record not in a
    year column = event after the AsOfDate (any disbursement date) + disbursed after the AsOfDate with the event on or
    before it; for the vintage key, disbursed after the AsOfDate."""
    def build(name, head, pairs):
        def call(extra):
            body = [p for r, c in pairs if r != key for p in (r, c)] + extra
            return f"{name}({','.join(head + body)})"
        if key == VINTAGE:
            return call([FD, AFTER])
        ev = EVENT_DATE[key]
        return f"({call([ev, AFTER])}+{call([ev, ON_OR_BEFORE, FD, AFTER])})"
    return _replace_keyed(formula, key, build)


def exception_variant(formula, key):
    """The Date-exceptions version of a year-keyed formula: the year criterion '<key>,<cell>' becomes 'disbursed after
    the AsOfDate' (key VINTAGE) or 'event after the AsOfDate' (keys PIF_YEAR / CO_YEAR)."""
    items = _tokens(formula)
    out, i, done = [], 0, 0
    while i < len(items):
        t = items[i]
        name = t.value.upper() if t.type == Token.FUNC and t.subtype == Token.OPEN else None
        if name in ("SUMIFS(", "COUNTIFS("):
            seps, close = _args(items, i)
            bounds = [i] + seps + [close]
            args = ["".join(x.value for x in items[a + 1:b]) for a, b in zip(bounds, bounds[1:])]
            first = 1 if name == "SUMIFS(" else 0
            pairs = [(args[j], args[j + 1]) for j in range(first, len(args) - 1, 2)]
            new = [args[0]] if first else []
            hit = False
            for rng, crit in pairs:
                if rng == key:
                    hit = True
                    target = {VINTAGE: FD, PIF_YEAR: PIF_DATE, CO_YEAR: CO_DATE}[key]
                    new += [target, AFTER]
                else:
                    new += [rng, crit]
            if hit:
                out.append(f"{name[:-1]}({','.join(new)})")
                done += 1
                i = close + 1
                continue
        out.append(t.value)
        i += 1
    if not done:
        raise DateControlError(f"No {key} criterion to convert in {formula[:120]}")
    return "=" + "".join(out)


def transform_sheet(ws, skip=(), rows=None, cols=None):
    """Apply add_criteria to every formula of the sheet (optionally limited to rows / column letters). Returns the
    number of cells changed."""
    from openpyxl.utils import get_column_letter as L
    n = 0
    for row in ws.iter_rows(min_row=rows[0] if rows else 1, max_row=rows[1] if rows else ws.max_row):
        for c in row:
            if c.coordinate in skip or (cols and L(c.column) not in cols):
                continue
            v = c.value
            if isinstance(v, str) and v.startswith("="):
                new, k = add_criteria(v)
                if k:
                    c.value = new
                    n += 1
    return n


def sumif_to_sumifs(formula):
    """SUMIF(range, criterion, sum_range) -> SUMIFS(sum_range, range, criterion), the same value; nothing else."""
    items = _tokens(formula)
    out, i = [], 0
    while i < len(items):
        t = items[i]
        if t.type == Token.FUNC and t.subtype == Token.OPEN and t.value.upper() == "SUMIF(":
            seps, close = _args(items, i)
            bounds = [i] + seps + [close]
            args = ["".join(x.value for x in items[a + 1:b]) for a, b in zip(bounds, bounds[1:])]
            if len(args) != 3:
                raise DateControlError(f"SUMIF without a sum range in {formula[:120]}")
            out.append(f"SUMIFS({args[2]},{args[0]},{args[1]})")
            i = close + 1
            continue
        out.append(t.value)
        i += 1
    return "=" + "".join(out)


# ------------------------------------------------------------------ workbook application (generated copy only)
def _translate(formula, src, dst):
    from openpyxl.formula.translate import Translator
    return Translator(formula, src).translate_formula(dst)


def _set(ws, ref, value):
    ws[ref].value = value
    if isinstance(value, str) and not value.startswith("="):
        ws[ref].data_type = "s"


def _formula_rows(ws, col, start):
    from openpyxl.utils import column_index_from_string as CI
    c = CI(col)
    return [r for r in range(start, ws.max_row + 1) if isinstance(ws.cell(r, c).value, str)
            and ws.cell(r, c).value.startswith("=")]


def performance_summary(ws, ps_info):
    """F4 criteria on the bank vintage rows and F2 on every average-age cell. Returns counts."""
    from openpyxl.utils import column_index_from_string as CI, get_column_letter as L
    rows = sorted(ps_info["year_rows"].values())
    n = transform_sheet(ws, rows=(rows[0], rows[-1]), cols={L(c) for c in range(CI("K"), CI("W") + 1)})
    q, other = 0, []
    for r in range(6, ps_info["last_row"] + 1):
        v = ws[f"Q{r}"].value
        if isinstance(v, str) and v.startswith("="):
            new = f2_age(v)
            if new:
                ws[f"Q{r}"].value = new
                q += 1
            elif not (v.startswith("=Q$6") or v.startswith("=SUMPRODUCT(Q")):
                other.append(f"Q{r}: {v}")
    if other:
        raise DateControlError("Average-age cells with an unknown formula (F2 not applied): " + "; ".join(other[:5]))
    return {"vintage_cells": n, "age_cells": q}


def charge_offs_by_vintage(ws):
    """ChargeOffsByVintage: Date exceptions row after each vintage block (rows 42, 85) and Date exceptions column AQ
    (event after the AsOfDate) in both blocks; year cells require disbursement and event on or before the AsOfDate."""
    blocks = ((6, 41, 42, 4, PIF_YEAR), (49, 84, 85, 47, CO_YEAR))
    for first, last, dx, hdr, key in blocks:
        if ws[f"D{dx}"].value is not None or ws[f"AQ{hdr}"].value is not None:
            raise DateControlError(f"{ws.title}: row {dx} or column AQ is not empty; template changed")
    for first, last, dx, hdr, key in blocks:
        for c in range(1, 80):                                         # A..CA: Date exceptions row from the last row
            from openpyxl.utils import get_column_letter as L
            src = ws.cell(last, c).value
            if isinstance(src, str) and src.startswith("="):
                f = _translate(src, f"{L(c)}{last}", f"{L(c)}{dx}")
                ws.cell(dx, c).value = exception_variant(f, VINTAGE) if VINTAGE in f else f
        _set(ws, f"D{dx}", LABEL)
        _set(ws, f"AQ{hdr}", COL_LABEL)
        for r in list(range(first, last + 1)) + [dx]:
            ws[f"AQ{r}"].value = exception_variant(_translate(ws[f"AP{r}"].value, f"AP{r}", f"AQ{r}"), key)
        for r in range(first, last + 1):                               # year rows
            for c in range(5, 43):                                     # E..AP
                v = ws.cell(r, c).value
                if isinstance(v, str) and v.startswith("="):
                    ws.cell(r, c).value = add_criteria(v)[0]
            ws[f"AQ{r}"].value = add_criteria(ws[f"AQ{r}"].value, fd=True, events=False)[0]
        for c in range(7, 43):                                         # Date exceptions row, year columns
            v = ws.cell(dx, c).value
            if isinstance(v, str) and v.startswith("="):
                ws.cell(dx, c).value = add_criteria(v, fd=False, events=True)[0]


def status_by_vintage(ws):
    """Status_by_Vintage: vintage rows (and the fixed 2019-2026 row, same method) require disbursement on or before
    the AsOfDate; Date exceptions row 13 holds the loans disbursed after it."""
    if ws["A13"].value is not None:
        raise DateControlError(f"{ws.title}: row 13 is not empty; template changed")
    for c in range(1, 11):
        src = ws.cell(11, c).value
        if isinstance(src, str) and src.startswith("="):
            from openpyxl.utils import get_column_letter as L
            f = sumif_to_sumifs(_translate(src, f"{L(c)}11", f"{L(c)}13"))
            ws.cell(13, c).value = exception_variant(f, VINTAGE) if VINTAGE in f else f
    _set(ws, "A13", LABEL)
    for r in range(4, 13):
        for c in range(2, 10):
            v = ws.cell(r, c).value
            if isinstance(v, str) and v.startswith("="):
                ws.cell(r, c).value = add_criteria(v)[0]


def vintage_columns(ws, blocks, dx_cols, title):
    """OrigAmt_ChgOffs_byNAICs&Vintage / CumPrepayments: one Date exceptions column per additive vintage block
    (disbursed after the AsOfDate), appended after the last used column; year columns require disbursement on or
    before the AsOfDate."""
    from openpyxl.utils import column_index_from_string as CI, get_column_letter as L
    rows = _formula_rows(ws, "E", 5)
    for (first, last, head), col in zip(blocks, dx_cols):
        if any(ws[f"{col}{r}"].value is not None for r in [3, 4] + rows):
            raise DateControlError(f"{ws.title}: column {col} is not empty; template changed")
        _set(ws, f"{col}3", f"{COL_LABEL} - {head}")
        _set(ws, f"{col}4", LABEL)
        for r in rows:
            src = ws[f"{last}{r}"].value
            ws[f"{col}{r}"].value = exception_column(_translate(src, f"{last}{r}", f"{col}{r}"), VINTAGE)
        for r in rows:
            for c in range(CI(first), CI(last) + 1):
                v = ws.cell(r, c).value
                if isinstance(v, str) and v.startswith("="):
                    ws.cell(r, c).value = add_criteria(v)[0]
    return rows


def charge_off_years(ws, first_dx="NB"):
    """ChgOffs_byNAICs&ChgOffYr: Date exceptions columns after the last used column for every additive block (and
    the originations disbursed after the AsOfDate, which the balance roll-forward cannot place); every year-keyed
    criterion requires disbursement (and the event) on or before the AsOfDate. Ratios and totals are unchanged
    formulas over the year columns."""
    from openpyxl.utils import column_index_from_string as CI, get_column_letter as L
    rows = _formula_rows(ws, "C", 4)
    specs = [("Originations disbursed after the reporting date (not in the balance roll-forward)", None, None),
             ("Paid-in-full original amount", "BZ", PIF_YEAR), ("Paid-in-full loan count", "FB", PIF_YEAR),
             ("Charged-off loans: original amount", "GQ", CO_YEAR), ("Charged-off loans: gross charge-off amount", "ID", CO_YEAR),
             ("Charged-off loan count", "JQ", CO_YEAR)]
    start = CI(first_dx)
    cols = [L(start + i) for i in range(len(specs))]
    for col in cols:
        if any(ws[f"{col}{r}"].value is not None for r in [1, 2, 3] + rows):
            raise DateControlError(f"{ws.title}: column {col} is not empty; template changed")
    for r in rows:                                                      # year-keyed formulas first (originals intact)
        for c in range(1, start):
            v = ws.cell(r, c).value
            if isinstance(v, str) and v.startswith("="):
                ws.cell(r, c).value = add_criteria(v)[0]
    for c in range(1, start):                                          # Grand Total row and headers
        v = ws.cell(2, c).value
        if isinstance(v, str) and v.startswith("="):
            ws.cell(2, c).value = add_criteria(v)[0]
    _set(ws, f"{cols[0]}1", COL_LABEL)
    last_row = max(rows)
    for (head, src_col, key), col in zip(specs, cols):
        _set(ws, f"{col}3", head)
        ws[f"{col}2"].value = f"=SUM({col}4:{col}1330)"
        for r in rows:
            if key is None:
                ws[f"{col}{r}"].value = (f'=IF($AN{r}="No",0,SUMIFS(FOIA!$O:$O,FOIA!$Z:$Z,$B{r},{FD},{AFTER},'
                                         f'FOIA!$AS:$AS,$A$1))')
            else:
                src = ws[f"{src_col}{r}"].value                       # already carries the on-or-before criteria
                base = _translate(src, f"{src_col}{r}", f"{col}{r}")
                base = base.replace(f",{FD},{ON_OR_BEFORE}", "").replace(f",{EVENT_DATE[key]},{ON_OR_BEFORE}", "")
                ws[f"{col}{r}"].value = exception_column(base, key)
    return cols, rows, last_row


def apply_grids(wb, ps_info):
    """F2 / F4 on the generated copy. Returns a summary for the generation record."""
    global _MEMO
    _MEMO = {}
    try:
        return _apply_grids(wb, ps_info)
    finally:
        _MEMO = None


def _apply_grids(wb, ps_info):
    import formula_alignment as FA
    out = {"PerformanceSummary": performance_summary(wb["PerformanceSummary"], ps_info)}
    charge_offs_by_vintage(wb["ChargeOffsByVintage"])
    status_by_vintage(wb["Status_by_Vintage"])
    oa = vintage_columns(wb["OrigAmt_ChgOffs_byNAICs&Vintage"], [("E", "AN", "charge-off amount by vintage"),
                                                                ("AR", "CA", "origination volume by vintage")], ["DP", "DQ"],
                         "OrigAmt")
    cp = vintage_columns(wb["CumPrepayments"], [("E", "AN", "prepayments by vintage"),
                                               ("AR", "CA", "origination volume by vintage")], ["DP", "DQ"], "CumPrepayments")
    cols, rows, _ = charge_off_years(wb["ChgOffs_byNAICs&ChgOffYr"])
    scan = FA.scan(FA.cells_of(wb[FA.SHEET]))
    if scan["findings"]:
        raise DateControlError(f"Year-alignment check failed after F4: {scan['findings'][:3]}")
    out.update({"ChargeOffsByVintage": {"date_exception_rows": [42, 85], "date_exception_column": "AQ"},
                "Status_by_Vintage": {"date_exception_row": 13},
                "OrigAmt_ChgOffs_byNAICs&Vintage": {"date_exception_columns": ["DP", "DQ"], "rows": len(oa)},
                "CumPrepayments": {"date_exception_columns": ["DP", "DQ"], "rows": len(cp)},
                "ChgOffs_byNAICs&ChgOffYr": {"date_exception_columns": cols, "rows": len(rows)},
                "year_alignment": f"PASS ({scan['rate_cells_checked']} rate and {scan['pattern_cells_checked']} Grand Total formulas)"})
    return out
