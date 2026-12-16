"""Reusable loan populations: one compact per-loan table, and one filter specification, shared by the exact loan-age
analysis (webapp/loan_age_exact.py) and, later, the flexible population analysis (MASTER_EXECUTION_PLAN §9.5 Phase A).

A LoanTable holds one entry per eligible loan in parallel typed arrays (no per-loan Python objects):
  ind     industry index into .industries (NaicsDescription; blank = C.NA_SECTOR, as the generator writes it)
  appr    ApprovalDate ordinal (0 = missing or unreadable: never placed in a date-filtered horizon, rule H1)
  fd      FirstDisbursementDate ordinal
  kmax    whole years of age at the AsOfDate = floor((AsOfDate - FD) / 365.25); -1 when disbursed after the AsOfDate
  kp      first whole age k >= 1 with (PaidInFullDate - FD) / 365.25 <= k; NONE without a PaidInFullDate
  kc      the same for ChargeOffDate
  gross   GrossApproval in whole cents (as published, not rounded to dollars)
  coamt   GrossChargeOffAmount in whole cents
Amounts are integers so that every sum is exact: the long ages rest on a few loans, and float sums over hundreds of
billions of dollars (or add-and-subtract running totals) would leave residues that distort those ratios (a cumulative
share of exactly 1 computed as 0.9999999995 turns an average CPR of 100% into 45%). The only rounding is the final
division.
  term    TermInMonths (0 when blank; for CRE / Non-CRE filters)
  pif, co PaidInFullDate / ChargeOffDate ordinals (0 = none or unreadable)    } version 3: the calendar-year SBA
  st      LoanStatus code (STATUS_CODES; 0 = any other status)                 } sources (benchmark groups,
  afy     ApprovalFiscalYear (0 = blank or unreadable)                         } prepayment, static pool) and the
                                                                               } consolidated criteria (sba_sources.py)
The three ages are integers derived ONCE from the release AsOfDate with exactly the comparisons of FalconBridge's
workbook tabs CumPrepay_by_LoanAge / CumChgOff_by_LoanAge (FOIA!AZ, BA, BC: (date - FirstDisbursementDate) / 365.25,
counted at age k when BA >= k and AZ <= k): BA >= k  <=>  k <= floor(BA)  and  AZ <= k  <=>  k >= ceil(AZ) - so every
later aggregation is integer comparisons only and reproduces the workbook exactly.

Eligibility is the client-confirmed population rule (source_data.exclusion_reason): blank LoanStatus, CANCLD and blank
FirstDisbursementDate are excluded; nothing else. The release table covers EVERY approval year (filters decide the
window). It is built in one streaming pass and kept on disk per release (same format and safety rules as the
benchmark population cache: JSON header line + raw array bytes, atomic rename, signature of the source files).
"""
import json
import math
import mmap
import os
import sys
import threading
import uuid
from array import array
from datetime import date
from pathlib import Path

from . import generator_bridge as GB

S, C, HZ = GB.S, GB.GC, GB.HZ
DAYS_PER_YEAR = 365.25
NONE = 127                       # kp / kc without the event
ARRAYS = (("ind", "h"), ("appr", "i"), ("fd", "i"), ("kmax", "b"), ("kp", "b"), ("kc", "b"), ("gross", "q"),
          ("coamt", "q"), ("term", "h"), ("pif", "i"), ("co", "i"), ("st", "b"), ("afy", "h"))
CACHE_VERSION = 4          # 4: F-006 date-order exclusion
STATUS_CODES = {"P I F": 1, "CHGOFF": 2, "PURCH(NOT C/O)": 3, "LIQUID": 4, "COMMIT": 5, "EXEMPT": 6}
STATUS_NAMES = {v: k for k, v in STATUS_CODES.items()}
CACHE_KEEP = 3


def age_years(d0, d1):
    """(d1 - d0) / 365.25 as the workbook computes it (whole days / 365.25, one IEEE division)."""
    return (d1 - d0).days / DAYS_PER_YEAR


def age_codes(fd, as_of, pif=None, co=None):
    """(kmax, kp, kc) of one loan (see module doc)."""
    ba = age_years(fd, as_of)
    kmax = math.floor(ba) if ba >= 0 else -1
    def first_k(d):
        if d is None:
            return NONE
        return max(1, math.ceil(age_years(fd, d)))
    return min(kmax, 120), min(first_k(pif), NONE), min(first_k(co), NONE)


def is_na(name):
    return name is None or not str(name).strip() or str(name) == C.NA_SECTOR


def _f(text):
    t = (text or "").strip()
    return float(t) if t else 0.0


def cents(text):
    """A published dollar amount as whole cents (exact for the FOIA's two-decimal amounts)."""
    return round(_f(text) * 100)


def _date(text):
    t = (text or "").strip()
    if not t:
        return None
    try:
        return S.parse_date(t)
    except (ValueError, TypeError, IndexError):
        return None


class LoanTable:
    """Compact per-loan arrays plus the industry list and the release AsOfDate."""

    def __init__(self, as_of, industries=None):
        self.as_of = as_of
        self.industries = list(industries or [])
        self._ix = {n: i for i, n in enumerate(self.industries)}
        for name, tc in ARRAYS:
            setattr(self, name, array(tc))

    def __len__(self):
        return len(self.fd)

    def industry_index(self, name):
        if name not in self._ix:
            self._ix[name] = len(self.industries)
            self.industries.append(name)
        return self._ix[name]

    def add_row(self, r):
        """Append one eligible FOIA row (a dict keyed by field name). Returns False (nothing added) when its
        FirstDisbursementDate cannot be read."""
        fd = _date(r.get(C.F_FIRST_DISBURSEMENT))
        if fd is None:
            return False
        pif, co = _date(r.get("PaidInFullDate")), _date(r.get("ChargeOffDate"))
        appr = _date(r.get("ApprovalDate"))
        kmax, kp, kc = age_codes(fd, self.as_of, pif, co)
        desc = (r.get("NaicsDescription") or "").strip() or C.NA_SECTOR
        self.ind.append(self.industry_index(desc))
        self.appr.append(appr.toordinal() if appr else 0)
        self.fd.append(fd.toordinal())
        self.kmax.append(kmax)
        self.kp.append(kp)
        self.kc.append(kc)
        self.gross.append(cents(r.get("GrossApproval")))
        self.coamt.append(cents(r.get("GrossChargeOffAmount")))
        t = _f(r.get("TermInMonths"))
        self.term.append(int(min(max(t, 0), 32767)))
        self.pif.append(pif.toordinal() if pif else 0)
        self.co.append(co.toordinal() if co else 0)
        self.st.append(STATUS_CODES.get((r.get("LoanStatus") or "").strip(), 0))
        try:
            fy = int(float((r.get("ApprovalFiscalYear") or "").strip() or 0))
        except ValueError:
            fy = 0
        self.afy.append(fy if 0 < fy < 32767 else 0)
        return True

    @classmethod
    def from_rows(cls, rows, as_of):
        """The table of a list of eligible rows (a lender's FOIA sheet), in the given order."""
        t = cls(as_of)
        for r in rows:
            t.add_row(r)
        return t

    def nbytes(self):
        return sum(getattr(self, n).itemsize * len(getattr(self, n)) for n, _ in ARRAYS)


# ---------------------------------------------------------------- selection (the filter specification)
def select(table, window=None, industries=None, include_na=True):
    """Indices of the loans in a population specification, plus what the specification left out (disclosed):
      window      (first, last) ApprovalDate ordinals, inclusive (horizon.ordinal_window), or None = every loan; under a
                  window a loan without a readable ApprovalDate is excluded (rule H1) and counted;
      industries  None = every industry; else a collection of NaicsDescription names (industry matching);
      include_na  False drops N/A / missing NAICS loans (counted), whatever `industries` says.
    Returns (indices array('i'), disclosure dict)."""
    want = None
    if industries is not None:
        names = set(industries)
        want = bytearray(len(table.industries))
        for i, n in enumerate(table.industries):
            want[i] = n in names
    na = bytearray(len(table.industries))
    for i, n in enumerate(table.industries):
        na[i] = is_na(n)
    lo, hi = window if window else (None, None)
    out = array("i")
    dis = {"no_approval_date": {"loans": 0, "orig": 0}, "na": {"loans": 0, "orig": 0}}      # orig in cents here
    ind, appr, gross = table.ind, table.appr, table.gross
    for i in range(len(table)):
        if lo is not None:
            a = appr[i]
            if not a:
                dis["no_approval_date"]["loans"] += 1
                dis["no_approval_date"]["orig"] += gross[i]
                continue
            if a < lo or a > hi:
                continue
        j = ind[i]
        if na[j] and not include_na:
            dis["na"]["loans"] += 1
            dis["na"]["orig"] += gross[i]
            continue
        if want is not None and not want[j]:
            continue
        out.append(i)
    for v in dis.values():
        v["orig"] = v["orig"] / 100
    return out, dis


def select_criteria(table, h, industries=None, floor=False, include_na=None):
    """Indices of the loans meeting an analysis's criteria, plus what they left out (disclosed), for SBA sources.
    h: a resolved horizon. Consolidated criteria (horizon.is_consolidated): window on FirstDisbursementDate, segment
    (Standard / Small by horizon.is_above on GrossApproval), N/A per h["include_na"], and floor=True keeps loans first
    disbursed on or after 1 October 1999. Otherwise the earlier rules: window on ApprovalDate (H1 disclosed), N/A per
    include_na (default True), floor=True keeps ApprovalFiscalYear >= 2000 (the benchmark population).
    industries: None = every industry; else NaicsDescription names (industry matching)."""
    cons = HZ.is_consolidated(h)
    na_ok = h["include_na"] if cons else (True if include_na is None else include_na)
    want = None
    if industries is not None:
        names = set(industries)
        want = bytearray(n in names for n in table.industries)
    na = bytearray(is_na(n) for n in table.industries)
    win = None
    if h and h.get("filter"):
        win = (date.fromisoformat(h["start"]).toordinal(), date.fromisoformat(h["end"]).toordinal())
    dates = table.fd if cons else table.appr
    seg = h["segment"] if cons else "total"
    t = h["threshold"] if cons else 0
    lo_floor = HZ.FY2000_START.toordinal()
    out = array("i")
    dis = {"no_approval_date": {"loans": 0, "orig": 0}, "na": {"loans": 0, "orig": 0}}      # orig in cents here
    ind, gross, fd, afy = table.ind, table.gross, table.fd, table.afy
    for i in range(len(table)):
        if floor and ((fd[i] < lo_floor) if cons else (afy[i] < C.BENCHMARK_FIRST_FY)):
            continue
        if win is not None:
            a = dates[i]
            if not a:
                dis["no_approval_date"]["loans"] += 1
                dis["no_approval_date"]["orig"] += gross[i]
                continue
            if a < win[0] or a > win[1]:
                continue
        if seg != "total" and HZ.is_above(gross[i] / 100, t) != (seg == "above"):
            continue
        j = ind[i]
        if na[j] and not na_ok:
            dis["na"]["loans"] += 1
            dis["na"]["orig"] += gross[i]
            continue
        if want is not None and not want[j]:
            continue
        out.append(i)
    for v in dis.values():
        v["orig"] = v["orig"] / 100
    return out, dis


# ---------------------------------------------------------------- release-wide table (SBA benchmark), disk cached
_RELEASE = {}
_RELEASE_LOCK = threading.Lock()


def _cache_path(folder):
    return C.CACHE_DIR / f"loan_table_{Path(folder).name}.bin"


def _signature(folder):
    return [str(Path(folder).resolve())] + [[p.name, p.stat().st_size, int(p.stat().st_mtime)]
                                            for p in S.source_files(folder)]


def _store(folder, t, sig):
    path = _cache_path(folder)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        meta = {"version": CACHE_VERSION, "signature": sig, "byteorder": sys.byteorder, "as_of": t.as_of.isoformat(),
                "industries": t.industries, "n": len(t),
                "arrays": [[n, tc, array(tc).itemsize] for n, tc in ARRAYS]}
        with open(tmp, "wb") as f:
            f.write(json.dumps(meta).encode("utf-8") + b"\n")
            for n, _ in ARRAYS:
                f.write(getattr(t, n).tobytes())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return
    try:                                                   # keep the newest CACHE_KEEP release files
        files = sorted(C.CACHE_DIR.glob("loan_table_*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in [f for f in files if f != path][CACHE_KEEP - 1:]:
            old.unlink()
    except OSError:
        pass


def _load(folder, sig):
    """The release table from its disk cache, memory-mapped read-only: each array is a typed memoryview over the
    file's pages (file-backed page cache the kernel can reclaim, not process heap), read exactly as before by index.
    None when the file is missing, stale or truncated (the caller then rebuilds it)."""
    try:
        with open(_cache_path(folder), "rb") as f:
            meta = json.loads(f.readline())
            if (meta.get("version") != CACHE_VERSION or meta.get("signature") != sig
                    or meta.get("byteorder") != sys.byteorder
                    or [[n, tc, array(tc).itemsize] for n, tc in ARRAYS] != meta.get("arrays")):
                return None
            off, n = f.tell(), meta["n"]
            end = off + sum(array(tc).itemsize for _, tc in ARRAYS) * n
            if os.fstat(f.fileno()).st_size != end:
                return None
            mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)      # the mapping outlives the file handle
        t = LoanTable(date.fromisoformat(meta["as_of"]), meta["industries"])
        view = memoryview(mm)
        for name, tc in ARRAYS:
            size = array(tc).itemsize * n
            setattr(t, name, view[off:off + size].cast(tc))
            off += size
        return t
    except (OSError, ValueError, KeyError, TypeError):
        return None


def build_release_table(folder, progress=print):
    """One streaming pass over the release's FOIA files: every eligible loan, every approval year."""
    files = S.source_files(folder)
    t = None
    for path in files:
        f, rd, h = S._reader(path)
        ix = {k: h.index(k) for k in ("AsOfDate", "LoanStatus", C.F_FIRST_DISBURSEMENT, "PaidInFullDate",
                                      "ChargeOffDate", "ApprovalDate", "NaicsDescription", "GrossApproval",
                                      "GrossChargeOffAmount", "TermInMonths", "ApprovalFiscalYear")}
        with f:
            for row in rd:
                if S.exclusion_reason(row[ix["LoanStatus"]], row[ix[C.F_FIRST_DISBURSEMENT]], row[ix["PaidInFullDate"]],
                                      row[ix["ChargeOffDate"]]):
                    continue
                if t is None:
                    t = LoanTable(S.parse_date(row[ix["AsOfDate"]]))
                t.add_row({k: row[i] for k, i in ix.items()})
        progress(f"Loan table: {path.name} read ({len(t) if t else 0:,} loans so far)")
    if t is None:
        raise S.SourceError(f"No eligible loans in {folder}")
    return t


def release_table(folder, progress=print):
    """The release-wide table: in memory per process (one release at a time), else from the disk cache, else built."""
    sig = _signature(folder)
    key = json.dumps(sig)
    with _RELEASE_LOCK:
        if key in _RELEASE:
            return _RELEASE[key]
        t = _load(folder, sig)
        if t is None:
            progress("Building the release loan table from the historical files (first use per release)...")
            t = build_release_table(folder, progress)
            _store(folder, t, sig)
            t = _load(folder, sig) or t                       # serve the mapped copy; the built arrays are freed
        _RELEASE.clear()                                    # one release resident at a time (bounded web memory)
        _RELEASE[key] = t
        return t
