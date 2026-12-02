"""Builds every audit section for a lender matrix, recalculates each workbook in LibreOffice and counts PASS / FAIL.
Usage: python -m acceptance.audit.run_audit_matrix OUT_DIR [period:name:state:cert[:horizon] ...]
Writes only to OUT_DIR. Memory: the process resident memory (RSS) is sampled every 0.1 s during each build; reported:
RSS before the build (dashboard data already loaded, as on the server) and the peak increase during the build."""


class Peak:
    def __init__(self):
        self.base = self.peak = MG.web_rss_mib()
        self.run = True
        self.t = threading.Thread(target=self.loop, daemon=True)
        self.t.start()

    def loop(self):
        while self.run:
            self.peak = max(self.peak, MG.web_rss_mib())
            time.sleep(0.1)

    def stop(self):
        self.run = False
        self.t.join()
        return round(self.base), round(self.peak - self.base)
import csv
import collections
import glob
import os
import subprocess
import sys
import time
import threading
from datetime import date

from webapp import analysis as AN
from webapp import audit_export as AX
from webapp import generator_bridge as GB
from webapp import memguard as MG

DEFAULT = ["20260930:Bank of Hope:CA:26610", "20260930:Glacier Bank:MT:30788", "20260930:Shoreham Bank:RI:27417",
           "20260930:Grasshopper Bank National Association:NY:59113", "20260930:Live Oak Banking Company:NC:58665",
           "20260630:FinWise Bank:UT:35323", "20260930:US Metro Bank:CA:58310:5y"]


def build_all(out, spec, sections):
    period, name, state, cert, *hz = spec.split(":")
    sel = GB.resolve(period, name, state, cert)
    h = AN.horizon(period, hz[0]) if hz else AN.horizon(period)
    p = AN.compute(period, sel, 350000, h)
    ext, _ = AN.bank_data(period, sel)
    rows = GB.HZ.select_disclosed(ext["rows"], h)[0] if h.get("filter") else ext["rows"]
    as_of = date.fromisoformat(p["criteria"]["as_of"])
    labels = [r["name"] for r in p["bank"]["full"]["total"]["industry"]]
    tabs = GB.B.tables(AN.bench_data(period, 350000, h if h.get("filter") else None), labels, as_of.year)
    stem = f"{name.split()[0]}_{period}{'_' + hz[0] if hz else ''}"
    res = []
    for sec in sections:
        t = time.time()
        pk = Peak()
        path, st = AX.build(sec, p, ext, rows, as_of, AN.status_map(), h, 350000, tabs=tabs)
        peak = pk.stop()
        dst = os.path.join(out, f"{stem}_{sec}.xlsx")
        os.replace(path, dst)
        res.append((dst, sec, st["loans"], round(time.time() - t, 1), peak, os.path.getsize(dst)))
        yield res[-1]


def recalc(out, path):
    prof = os.path.join(out, "lo_profile")
    subprocess.run(["soffice", f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to",
                    "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,false,false,false,-1", "--outdir",
                    os.path.join(out, "csv"), path], check=True, capture_output=True, timeout=3600)
    stem = os.path.splitext(os.path.basename(path))[0]
    c, bad = collections.Counter(), []
    for f in glob.glob(os.path.join(out, "csv", stem + "-*.csv")):
        sheet = f.rsplit("-", 1)[1][:-4]
        for r in csv.reader(open(f, encoding="utf-8", errors="replace")):
            if sheet == "Calc" and len(r) > 13 and r[0] != "Check #":
                c[r[13]] += 1
                if r[13] not in ("PASS", "component", "NOT RECORDED"):
                    bad.append((r[1], r[2], r[3], r[5], r[9], r[10]))
            elif sheet == "Status_Map" and len(r) > 7 and r[0] != "LoanStatus":
                c["status_map_" + r[7]] += 1
    return c, bad


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(os.path.join(out, "csv"), exist_ok=True)
    specs = sys.argv[2:] or DEFAULT
    total = collections.Counter()
    for spec in specs:
        for path, sec, n, secs, peak, size in build_all(out, spec, list(AX.SECTIONS)):
            t = time.time()
            c, bad = recalc(out, path)
            total.update(c)
            print(f"{os.path.basename(path):55} loans={n:6} build={secs:5}s rss_before/peak_increase={peak}MiB size={size/2**20:5.1f}MiB "
                  f"recalc={time.time() - t:6.1f}s {dict(c)}", flush=True)
            for b in bad[:10]:
                print("    FAIL", b, flush=True)
    print("TOTAL", dict(total))
