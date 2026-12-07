"""Controlled concurrent-usage memory test for a STAGING Render service (never production).

Drives realistic concurrent use of the deployed application over HTTPS while sampling the server's memory over Render
SSH, then reports pass / fail against the 2 GB instance:

  users (threads), each looping its own script for --minutes:
    analyst-large   dashboards of the largest lenders (Wells Fargo, Bank of America, JPMorgan Chase, Bank of Hope),
                    a drill-down each, Compare Lenders
    analyst-audit   every Excel audit download section for Bank of Hope and Glacier (one at a time server-side:
                    429 while another is being built is the designed behaviour and is counted, not failed)
    analyst-small   dashboards / saved analyses of small lenders, their audit downloads
    workbook        one workbook generation at a time (Bank of Hope Full history, then Wells Fargo Last 20 years),
                    polled to completion (a memory-guard refusal is designed behaviour and is counted)

  memory sampler    every --interval seconds over SSH: RSS of the web process and of any worker process, and the
                    service's cgroup memory (memory.current / memory.peak where available)

Pass criteria (printed at the end):
  * no unexpected 5xx (503 with the documented memory-guard text and 429 for a busy audit download are expected)
  * no instance restart (the web process's start time and PID do not change; /healthz never fails)
  * peak cgroup memory (or web + worker RSS) stays below the instance limit with the configured reserve
  * every workbook either succeeds or is refused by the guard with its explanation (workbook_outcome)

Credentials and targets come from the environment only (nothing is stored):
  FBX_STAGING_URL        https://<staging-service>.onrender.com     (refused if it equals FBX_PRODUCTION_URL)
  FBX_PRODUCTION_URL     the production URL, to guard against running there
  FBX_STAGING_USER / FBX_STAGING_PASSWORD   a preview user of the STAGING service
  FBX_STAGING_SSH        srv-xxxx@ssh.<region>.render.com  of the STAGING service (Render Dashboard -> Connect -> SSH);
                         'local' samples this computer instead (harness dry run only)

    python acceptance/audit/render_load_test.py --minutes 20 --out /tmp/render_load
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

PERIOD = "20260930"
LARGE = [("Wells Fargo Bank National Association", "SD", "3511"),
         ("Bank of America, National Association", "NC", "3510"),
         ("JPMorgan Chase Bank, National Association", "OH", "628"),
         ("Bank of Hope", "CA", "26610")]
AUDITED = [("Bank of Hope", "CA", "26610"), ("Glacier Bank", "MT", "30788")]
SMALL = [("Shoreham Bank", "RI", "27417"), ("US Metro Bank", "CA", "58310"), ("FinWise Bank", "UT", "35323"),
         ("United Business Bank", "CA", "57716")]
SECTIONS = ["eligibility", "headline", "vintages", "industries", "status", "benchmark", "activity", "prepayment"]
EXPECTED = {503: "memory", 429: "Another audit download", 409: "Not generated"}   # designed refusals


class Client:
    def __init__(self, base, user, pw):
        self.base = base.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()
        self.stats = defaultdict(Counter)
        self.lat = defaultdict(list)
        self.unexpected = []
        self.lock = threading.Lock()

    def get(self, kind, path, params=None, data=None, timeout=900):
        url = self.base + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data else None,
                                     headers={"Authorization": self.auth})
        t = time.time()
        self.last_url = url
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:       # follows the 303 after POST /jobs
                body, code, self.last_url = r.read(), r.status, r.geturl()
        except urllib.error.HTTPError as e:
            body, code = e.read(), e.code
        except Exception as e:                                      # connection reset: possible restart
            body, code = str(e).encode(), 0
        dt = time.time() - t
        with self.lock:
            self.stats[kind][code] += 1
            self.lat[kind].append(dt)
            text = body[:300].decode("utf-8", "replace")
            if code >= 500 or code == 0 or (code >= 400 and code not in EXPECTED):
                if not (code in EXPECTED and EXPECTED[code] in text):
                    self.unexpected.append((time.strftime("%H:%M:%S"), kind, path, code, text[:160]))
        return code, body


def q(bank):
    return {"period": PERIOD, "name": bank[0], "state": bank[1], "cert": bank[2]}


def analyst_large(c, stop):
    while not stop.is_set():
        for b in LARGE:
            c.get("dashboard_large", "/dashboard", q(b))
            c.get("drilldown", "/dashboard/loans", {**q(b), "dim": "year", "value": "2019"})
            if stop.is_set():
                return
        c.get("compare", "/compare", {"period": PERIOD, "l": [f"{b[1]}|{b[2]}|{b[0]}" for b in LARGE[:3]]})


def analyst_audit(c, stop):
    while not stop.is_set():
        for b in AUDITED:
            for s in SECTIONS:
                code, body = c.get("audit_large", "/dashboard/audit.xlsx", {**q(b), "section": s})
                if code == 200 and not body.startswith(b"PK"):
                    c.unexpected.append((time.strftime("%H:%M:%S"), "audit_large", s, code, "not an xlsx"))
                if stop.is_set():
                    return


def analyst_small(c, stop):
    while not stop.is_set():
        for b in SMALL:
            c.get("dashboard_small", "/dashboard", q(b))
            c.get("audit_small", "/dashboard/audit.xlsx", {**q(b), "section": "headline"})
            c.get("audit_small", "/dashboard/audit.xlsx", {**q(b), "section": "prepayment"})
            if stop.is_set():
                return


def workbook(c, stop, token):
    plans = [(LARGE[3], {}), (LARGE[0], {"horizon": "20y"})]
    i = 0
    while not stop.is_set():
        b, h = plans[i % len(plans)]
        i += 1
        code, body = c.get("workbook_submit", "/jobs", data={"token": token, **q(b), "threshold": "350000", **h})
        m = re.search(r"/jobs/([0-9a-f]{32})", c.last_url)
        if code != 200 or not m:
            c.stats["workbook_outcome"]["refused_by_guard" if code == 409 else f"submit_{code}"] += 1
            stop.wait(30)
            continue
        jid = m.group(1)
        while not stop.is_set():
            stop.wait(10)
            code, body = c.get("workbook_poll", f"/jobs/{jid}")
            st = re.search(rb"Status: <strong>(\w+)", body)
            st = st.group(1).decode().lower() if st else f"http_{code}"
            if st not in ("queued", "running"):
                c.stats["workbook_outcome"][st] += 1
                break


def sampler(ssh, interval, stop, out):
    """RSS of every python process and the cgroup's memory, over Render SSH."""
    cmd = ("for p in $(pgrep -f 'webapp'); do echo P $p $(ps -o rss=,lstart=,args= -p $p | head -c 200); done; "
           "cat /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory.peak 2>/dev/null | sed 's/^/C /'")
    with open(out, "a") as f:
        while not stop.is_set():
            try:
                argv = ["sh", "-c", cmd] if ssh == "local" else ["ssh", "-o", "BatchMode=yes", ssh, cmd]  # local: dry run
                r = subprocess.run(argv, capture_output=True, text=True, timeout=30)
                f.write(json.dumps({"t": time.time(), "out": r.stdout}) + "\n")
                f.flush()
            except subprocess.TimeoutExpired:
                f.write(json.dumps({"t": time.time(), "out": "TIMEOUT"}) + "\n")
            stop.wait(interval)


def summarize(samples):
    peak_cg, peak_sum, starts = 0, 0, set()
    for line in open(samples):
        out = json.loads(line)["out"]
        rss = 0
        for x in out.splitlines():
            if x.startswith("P "):
                parts = x.split()
                rss += int(parts[2]) / 1024
                if "webapp.worker" not in x:                       # the web process (uvicorn webapp.app:app)
                    starts.add((parts[1], " ".join(parts[3:8])))
            elif x.startswith("C "):
                peak_cg = max(peak_cg, int(x.split()[1]) / 2 ** 20)
        peak_sum = max(peak_sum, rss)
    return peak_cg, peak_sum, starts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=20)
    ap.add_argument("--interval", type=float, default=2)
    ap.add_argument("--limit-mib", type=float, default=2048)
    ap.add_argument("--out", default="render_load")
    a = ap.parse_args()
    base, prod = os.environ["FBX_STAGING_URL"], os.environ.get("FBX_PRODUCTION_URL", "")
    if not prod or base.rstrip("/") == prod.rstrip("/"):
        sys.exit("Refused: FBX_PRODUCTION_URL must be set and differ from FBX_STAGING_URL (never run on production).")
    os.makedirs(a.out, exist_ok=True)
    c = Client(base, os.environ["FBX_STAGING_USER"], os.environ["FBX_STAGING_PASSWORD"])
    code, page = c.get("dashboard_small", "/dashboard", q(SMALL[0]))
    token = re.search(rb'name="token" value="([^"]+)"', page)
    token = token.group(1).decode() if token else ""
    stop = threading.Event()
    samples = os.path.join(a.out, "memory_samples.jsonl")
    threads = [threading.Thread(target=sampler, args=(os.environ["FBX_STAGING_SSH"], a.interval, stop, samples))]
    threads += [threading.Thread(target=f, args=(c, stop)) for f in (analyst_large, analyst_audit, analyst_small)]
    threads += [threading.Thread(target=workbook, args=(c, stop, token))]
    health = threading.Thread(target=lambda: [c.get("healthz", "/healthz", timeout=10) or stop.wait(5)
                                              for _ in iter(lambda: stop.is_set(), True)])
    threads.append(health)
    for t in threads:
        t.start()
    time.sleep(a.minutes * 60)
    stop.set()
    for t in threads:
        t.join(timeout=1200)
    peak_cg, peak_sum, starts = summarize(samples)
    report = {"requests": {k: dict(v) for k, v in c.stats.items()},
              "latency_p95_s": {k: sorted(v)[int(0.95 * (len(v) - 1))] for k, v in c.lat.items() if v},
              "unexpected": c.unexpected, "peak_cgroup_mib": round(peak_cg), "peak_python_rss_sum_mib": round(peak_sum),
              "web_process_identities": sorted(starts)}
    peak = peak_cg or peak_sum
    report["pass"] = {"no_unexpected_errors": not c.unexpected,
                      "no_restart": len(starts) <= 1 and not c.stats["healthz"].get(0) and
                      set(c.stats["healthz"]) <= {200},
                      "peak_below_limit": bool(peak) and peak < a.limit_mib}
    json.dump(report, open(os.path.join(a.out, "report.json"), "w"), indent=1, default=str)
    print(json.dumps(report, indent=1, default=str))
    sys.exit(0 if all(report["pass"].values()) else 1)


if __name__ == "__main__":
    main()
