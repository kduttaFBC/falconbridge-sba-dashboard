"""SBA benchmark static pool (Stream C groundwork): the ChargeOffsByVintage triangle of webapp.static_pool for every
eligible SBA 7(a) loan in a release, keyed by industry (NaicsDescription), so that a lender's industry-matched benchmark
is the sum over the lender's industries (Sector_Pick = "Yes" for exactly those industries).

Rules, unchanged from the validated modules:
- Eligibility: source_data.exclusion_reason (the same population as the lender's FOIA sheet and webapp.prepayment).
- Year assignment, Sector_Pick and dates: webapp.static_pool.compute. Vintage = YEAR(FirstDisbursementDate) in
  1991..2026; a loan disbursed after the AsOfDate goes to the Date exceptions row (F4) whatever its year; a payoff or
  charge-off dated after the AsOfDate goes to the Date exceptions column; event years outside 1991..2026 are not in
  any column (SUMIFS); a loan whose vintage is outside 1991..2026 (and not disbursed after the AsOfDate) is in no row.
  A loan outside the selected industries, but in a row, is counted as excluded (static_pool's excluded_loans).
- Figures: static_pool.result, the same function that shapes the lender's sheet.

Grid, per industry (only industries with at least one eligible loan), 37 rows = vintages 1991..2026 + Date exceptions
row; 36 columns = calendar years 1991..2026. Amounts are held as whole cents (int64), so any sum over industries is
exact and order-independent; counts are loan counts.
  row vectors  orig (GrossApproval), orig_n (loans), loans (loans whose LoanStatus is not COMMIT: PerformanceSummary's
               "Loans originated (#)"), pif_dx / pif_dx_n (payoff dated after the AsOfDate), co_dx / co_dx_n /
               co_dx_orig (charge-off dated after the AsOfDate: GrossChargeOffAmount / loans / GrossApproval)
  PIF cells    pif (GrossApproval of loans paid in full in the column year), pif_n
  CO cells     co (GrossChargeOffAmount, charge-off year), co_n, co_orig (GrossApproval of those loans: COorig, for a
               later liquidation-by-vintage measure)
Cells are sparse (only non-empty ones), stored per industry in compressed-row order: Python array objects (int64
amounts, int32 counts), no loan-level copy. One streaming pass builds it; the result is cached per release in
C.CACHE_DIR as one binary file (header JSON + zlib-compressed arrays), validated by the release's source signature and
the grid version.

Open business questions, deliberately left as parameters (not decided here): benchmark population (industry-matched
industries=[...] or all SBA industries=None), $ / % display (both are returned, as static_pool does), and the
liquidation / charge-off measure set (co = GrossChargeOffAmount as the workbook; co_orig kept for an original-amount
liquidation measure).
"""
import json
import os
import struct
import sys
import uuid
import zlib
from array import array
from datetime import date
from pathlib import Path

from . import generator_bridge as GB
from . import static_pool as SP

C, S = GB.GC, GB.S
GRID_VERSION = 2           # 2: F-006 date-order exclusion
MAGIC = b"FBXSPG1\n"
YEARS = list(range(SP.FIRST, SP.LAST + 1))
NY = len(YEARS)                 # calendar-year columns
NV = NY + 1                     # vintage rows + the Date exceptions row
DXV = NY                        # index of the Date exceptions row (disbursed after the AsOfDate)
CELLS = NV * NY
VEC = ("orig", "orig_n", "loans", "pif_dx", "pif_dx_n", "co_dx", "co_dx_n", "co_dx_orig")
NVEC = len(VEC)
_V = {m: i for i, m in enumerate(VEC)}
COMMIT = "COMMIT"


def _cents(text, acc):
    """static_pool._f, held as whole cents. Amounts that are not whole cents are counted (none in the SBA files)."""
    t = text.strip()
    x = float(t) if t else 0.0
    c = round(x * 100)
    if c / 100 != x:
        acc.inexact += 1
    return c


def _d(text):
    t = text.strip() if text else ""
    return S.parse_date(t) if t else None


class _Acc:
    """Per-industry accumulator shared by the lender-row path and the release streaming path."""

    def __init__(self):
        self.index, self.names = {}, []
        self.vec = array("q")
        self.out_of_range = array("q")
        self.p_slot, self.p_v, self.p_n = {}, array("q"), array("q")
        self.c_slot, self.c_v, self.c_n, self.c_o = {}, array("q"), array("q"), array("q")
        self.inexact = 0

    def _ind(self, name):
        i = self.index.get(name)
        if i is None:
            i = self.index[name] = len(self.names)
            self.names.append(name)
            self.vec.extend(array("q", bytes(8 * NV * NVEC)))
            self.out_of_range.append(0)
        return i

    def add(self, as_of, industry, fd_text, ga_text, pif_text, co_text, amt_text, status):
        fd = S.parse_date(fd_text)
        if not (fd > as_of or SP.FIRST <= fd.year <= SP.LAST):
            self.out_of_range[self._ind(industry)] += 1
            return
        self.add_values(as_of, industry, fd, _cents(ga_text, self), _d(pif_text), _d(co_text),
                        lambda: _cents(amt_text, self), status)

    def add_values(self, as_of, industry, fd, gross, p, c, amt, status):
        """add() on parsed values: fd / p / c dates (p, c None when absent), gross in cents, amt() -> charge-off
        amount in cents (called only for a charged-off loan, as add() reads it), status the LoanStatus text."""
        i = self._ind(industry)
        if fd > as_of:
            vi = DXV
        elif SP.FIRST <= fd.year <= SP.LAST:
            vi = fd.year - SP.FIRST
        else:
            self.out_of_range[i] += 1
            return
        base = (i * NV + vi) * NVEC
        vec = self.vec
        vec[base] += gross
        vec[base + 1] += 1
        if status.strip() != COMMIT:
            vec[base + 2] += 1
        if p is not None:
            if p > as_of:
                vec[base + 3] += gross
                vec[base + 4] += 1
            elif SP.FIRST <= p.year <= SP.LAST:
                k = (i * NV + vi) * NY + p.year - SP.FIRST
                s = self.p_slot.get(k)
                if s is None:
                    s = self.p_slot[k] = len(self.p_v)
                    self.p_v.append(0)
                    self.p_n.append(0)
                self.p_v[s] += gross
                self.p_n[s] += 1
        if c is not None:
            amt = amt()
            if c > as_of:
                vec[base + 5] += amt
                vec[base + 6] += 1
                vec[base + 7] += gross
            elif SP.FIRST <= c.year <= SP.LAST:
                k = (i * NV + vi) * NY + c.year - SP.FIRST
                s = self.c_slot.get(k)
                if s is None:
                    s = self.c_slot[k] = len(self.c_v)
                    self.c_v.append(0)
                    self.c_n.append(0)
                    self.c_o.append(0)
                self.c_v[s] += amt
                self.c_n[s] += 1
                self.c_o[s] += gross

    def finish(self, as_of, **meta):
        """Compact grid: industries sorted by name; cells in compressed-row order per industry."""
        order = sorted(range(len(self.names)), key=lambda i: self.names[i])
        new = {old: n for n, old in enumerate(order)}
        vec = array("q")
        for old in order:
            vec.extend(self.vec[old * NV * NVEC:(old + 1) * NV * NVEC])
        arrays = {"vec": vec, "out_of_range": array("i", (self.out_of_range[o] for o in order))}
        for tag, slots, vals in (("p", self.p_slot, (self.p_v, self.p_n)),
                                 ("c", self.c_slot, (self.c_v, self.c_n, self.c_o))):
            keyed = sorted((new[k // CELLS], k % CELLS, s) for k, s in slots.items())
            slots.clear()
            off = array("i", bytes(4 * (len(order) + 1)))
            for ind, _, _ in keyed:
                off[ind + 1] += 1
            for j in range(len(order)):
                off[j + 1] += off[j]
            arrays[tag + "_off"] = off
            arrays[tag + "_key"] = array("h", (cell for _, cell, _ in keyed))
            for name, src in zip(("v", "n", "o"), vals):           # amounts in cents: int64; counts: int32
                arrays[f"{tag}_{name}"] = array("i" if name == "n" else "q", (src[s] for _, _, s in keyed))
        return Grid([self.names[o] for o in order], arrays,
                    dict(meta, version=GRID_VERSION, as_of=as_of.isoformat(), inexact_amounts=self.inexact))


class Grid:
    """The compact grid. names: industries (sorted); arrays: see the module docstring; meta: JSON-safe details."""

    def __init__(self, names, arrays, meta):
        self.names, self.arrays, self.meta = names, arrays, meta
        self.index = {n: i for i, n in enumerate(names)}
        self.as_of = date.fromisoformat(meta["as_of"])

    def nbytes(self):
        return sum(a.itemsize * len(a) for a in self.arrays.values())


# ---------------------------------------------------------------- lender rows (dicts keyed by FOIA field)
def grid_from_rows(rows, as_of, key=None):
    """Grid of already-eligible rows (e.g. source_data.extract_bank's). key(row) -> group; default the industry."""
    acc = _Acc()
    for r in rows:
        acc.add(as_of, key(r) if key else r[C.F_SECTOR], r[C.F_FIRST_DISBURSEMENT], r["GrossApproval"],
                r["PaidInFullDate"], r["ChargeOffDate"], r["GrossChargeOffAmount"], r[C.F_LOAN_STATUS])
    return acc.finish(as_of, records=len(rows), excluded={})


# ---------------------------------------------------------------- release streaming pass
FIELDS = (C.F_LOAN_STATUS, C.F_FIRST_DISBURSEMENT, "GrossApproval", "PaidInFullDate", "ChargeOffDate",
          "GrossChargeOffAmount", C.F_SECTOR, C.F_AS_OF)


def stream(folder, consumers, progress=print):
    """One pass over a release's FOIA files, every eligible loan (source_data.exclusion_reason) offered to each
    consumer (select, key): select(row, header_index) -> bool (None = every loan), key(row, header_index) -> group
    (None = the industry). Returns one Grid per consumer. No loan-level copy is kept."""
    sig, files = _signature(folder)
    accs = [_Acc() for _ in consumers]
    as_of, records, excluded = None, 0, {}
    for path in files:
        f, rd, h = S._reader(path)
        hix = {n: i for i, n in enumerate(h)}
        i_st, i_fd, i_ga, i_p, i_c, i_ca, i_s, i_a = (hix[n] for n in FIELDS)
        with f:
            for row in rd:
                records += 1
                reason = S.exclusion_reason(row[i_st], row[i_fd], row[i_p], row[i_c])
                if reason:
                    excluded[reason] = excluded.get(reason, 0) + 1
                    continue
                if as_of is None:
                    as_of = S.parse_date(row[i_a])
                for acc, (select, key) in zip(accs, consumers):
                    if select is not None and not select(row, hix):
                        continue
                    acc.add(as_of, key(row, hix) if key else row[i_s], row[i_fd], row[i_ga], row[i_p], row[i_c],
                            row[i_ca], row[i_st])
        progress(f"  benchmark static pool: {path.name} read")
    return [acc.finish(as_of, signature=sig, records=records, excluded=excluded) for acc in accs]


def build_release_grid(folder, progress=print):
    """Every eligible loan of the release, by industry."""
    return stream(folder, [(None, None)], progress)[0]


def _grid_path(folder):
    return C.CACHE_DIR / f"benchmark_static_pool_{Path(folder).name}.bin"


def _signature(folder):
    files = S.source_files(folder)
    return [str(Path(folder).resolve())] + S._files_signature(files), files


def dump(g, path):
    """header length (4 bytes) + header JSON + zlib(concatenated arrays). Native byte order, recorded in the header."""
    layout = [[k, a.typecode, len(a)] for k, a in g.arrays.items()]
    head = json.dumps({"meta": g.meta, "names": g.names, "layout": layout, "byteorder": sys.byteorder},
                      separators=(",", ":")).encode("utf-8")
    comp = zlib.compressobj(6)
    tmp = Path(path).with_name(f"{Path(path).name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(MAGIC + struct.pack("<I", len(head)) + head)
            for a in g.arrays.values():
                fh.write(comp.compress(a.tobytes()))
            fh.write(comp.flush())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def load(path):
    with open(path, "rb") as fh:
        if fh.read(len(MAGIC)) != MAGIC:
            raise ValueError("not a benchmark static pool grid")
        (n,) = struct.unpack("<I", fh.read(4))
        head = json.loads(fh.read(n).decode("utf-8"))
        tail = fh.read()
    arrays, dec = {}, zlib.decompressobj()
    for name, code, length in head["layout"]:          # one array at a time: no second copy of the whole body
        a = array(code)
        need = a.itemsize * length
        while need:
            part = dec.decompress(tail, min(need, 1 << 20))
            tail = dec.unconsumed_tail
            if not part:
                raise ValueError("benchmark static pool grid: truncated")
            a.frombytes(part)
            need -= len(part)
        if head["byteorder"] != sys.byteorder:
            a.byteswap()
        arrays[name] = a
    if dec.decompress(tail) or not dec.eof:
        raise ValueError("benchmark static pool grid: size mismatch")
    return Grid(head["names"], arrays, head["meta"])


_RELEASE = {}


def release_grid(folder, progress=print):
    """The release grid from memory, then the disk cache (validated by source signature and version), else built and
    cached. Any cache read or write failure leaves the result unaffected. One release held in memory at a time."""
    sig, _ = _signature(folder)
    key = json.dumps(sig)
    if key in _RELEASE:
        return _RELEASE[key]
    path = _grid_path(folder)
    g = None
    try:
        g = load(path)
        if g.meta.get("version") != GRID_VERSION or g.meta.get("signature") != sig:
            g = None
    except (OSError, ValueError, KeyError, TypeError, zlib.error, struct.error):
        g = None
    if g is None:
        g = build_release_grid(folder, progress)
        try:
            C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
            dump(g, path)
        except OSError:
            pass
    _RELEASE.clear()
    _RELEASE[key] = g
    return g


# ---------------------------------------------------------------- triangle of a population
def totals(g, industries=None):
    """Summed cents and counts of the given industries (None = every industry): {"vec": [NV*NVEC], "pif": {cell: [v, n]},
    "co": {cell: [v, n, orig]}, "industries": [...], "missing": [...], "excluded": loans in a row of another industry}."""
    names = g.names if industries is None else sorted(set(industries))
    idx = [g.index[n] for n in names if n in g.index]
    chosen = set(idx)
    A = g.arrays
    vec = [0] * (NV * NVEC)
    for i in idx:
        base = i * NV * NVEC
        for j, x in enumerate(A["vec"][base:base + NV * NVEC]):
            vec[j] += x
    out = {"vec": vec, "industries": [n for n in names if n in g.index],
           "missing": [n for n in names if n not in g.index]}
    for tag, fields in (("p", ("v", "n")), ("c", ("v", "n", "o"))):
        cells, off, keys = {}, A[tag + "_off"], A[tag + "_key"]
        cols = [A[f"{tag}_{f}"] for f in fields]
        for i in idx:
            for s in range(off[i], off[i + 1]):
                t = cells.get(keys[s])
                if t is None:
                    t = cells[keys[s]] = [0] * len(cols)
                for j, col in enumerate(cols):
                    t[j] += col[s]
        out["pif" if tag == "p" else "co"] = cells
    out["excluded"] = sum(A["vec"][i * NV * NVEC + v * NVEC + 1] for i in range(len(g.names)) if i not in chosen
                          for v in range(NV))
    return out


def benchmark_triangle(g, industries=None, vintage_loans=None):
    """static_pool.compute's result for the loans of the given industries (None = all SBA). The extra keys
    (orig_n, pif_n, co_n, co_orig_mm per vintage; population) are additions: the existing table code ignores them.
    vintage_loans: {year: # of loans} shown as each vintage's "loans" (default: the grid's PerformanceSummary count,
    LoanStatus other than COMMIT)."""
    t = totals(g, industries)
    vec, d = t["vec"], lambda c: c / 100

    def V(v, m):
        return vec[v * NVEC + _V[m]]

    orig = {y: d(V(v, "orig")) for v, y in enumerate(YEARS)}
    pif = {y: {x: 0.0 for x in YEARS} for y in YEARS}
    co = {y: {x: 0.0 for x in YEARS} for y in YEARS}
    dx_row = {"orig": d(V(DXV, "orig")), "pif": {y: 0.0 for y in YEARS}, "co": {y: 0.0 for y in YEARS},
              "pif_dx": d(V(DXV, "pif_dx")), "co_dx": d(V(DXV, "co_dx"))}
    n_pif = [[0] * NY for _ in range(NV)]
    n_co = [[0] * NY for _ in range(NV)]
    co_orig = [[0] * NY for _ in range(NV)]
    for cell, (val, n) in t["pif"].items():
        vi, yi = divmod(cell, NY)
        (dx_row["pif"] if vi == DXV else pif[YEARS[vi]])[YEARS[yi]] = d(val)
        n_pif[vi][yi] = n
    for cell, (val, n, o) in t["co"].items():
        vi, yi = divmod(cell, NY)
        (dx_row["co"] if vi == DXV else co[YEARS[vi]])[YEARS[yi]] = d(val)
        n_co[vi][yi], co_orig[vi][yi] = n, o
    dx_col_pif = {y: d(V(v, "pif_dx")) for v, y in enumerate(YEARS)}
    dx_col_co = {y: d(V(v, "co_dx")) for v, y in enumerate(YEARS)}
    if vintage_loans is None:
        vintage_loans = {y: V(v, "loans") for v, y in enumerate(YEARS) if V(v, "loans")}
    res = SP.result(YEARS, orig, pif, co, dx_row, dx_col_pif, dx_col_co, t["excluded"], g.as_of, vintage_loans)
    for r in res["vintages"]:
        vi = r["year"] - SP.FIRST
        r.update(orig_n=V(vi, "orig_n"), pif_n=n_pif[vi], co_n=n_co[vi],
                 co_orig_mm=[c / 1e8 for c in co_orig[vi]],
                 pif_after_as_of_n=V(vi, "pif_dx_n"), co_after_as_of_n=V(vi, "co_dx_n"),
                 co_orig_after_as_of_mm=V(vi, "co_dx_orig") / 1e8)
    res["date_exceptions"].update(orig_n=V(DXV, "orig_n"), pif_n=n_pif[DXV], co_n=n_co[DXV],
                                  co_orig_mm=[c / 1e8 for c in co_orig[DXV]])
    res["population"] = {"industries": None if industries is None else t["industries"],
                         "industries_missing": t["missing"], "as_of": g.as_of.isoformat(),
                         "loans_in_rows": sum(V(v, "orig_n") for v in range(NV))}
    return res
