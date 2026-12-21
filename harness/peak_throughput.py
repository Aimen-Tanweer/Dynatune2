# usage: python harness/peak_throughput.py <method: raft|dynatune> <reps> <out.csv>
# Fig 5 (paper Sec. IV-B2): stable network (RTT 100 ms, cluster.sh default), no failures. Offered load starts at
# 1000 req/s and rises by 1000 req/s per 10 s step until throughput stops increasing; the whole measurement is
# repeated <reps> times, each on a fresh cluster. Load generator: etcd tools/benchmark `put --rate R` (bin/benchmark,
# built from the baseline commit 3eca40d), run in its own container (dt-bench) on dtnet with the binary mounted;
# requests go to the current leader. Rate-limited closed loop with many clients, i.e. near open loop (deviation 10).
import subprocess, json, time, sys, os, csv, re, datetime, ctypes, shutil

N = 5; names = [f"n{i}" for i in range(1, N + 1)]
STEP_RPS, STEP_S, START_RPS, MAX_RPS = 1000, 10, 1000, 30000
NO_GAIN_STEPS = 3          # stop after 3 consecutive steps with no new peak (keeps the post-peak tail, as in the paper)
CLIENTS, CONNS = 1000, 100  # enough outstanding requests for the offered rate at ~0.2-1.5 s latency
BENCH = "dt-bench"

ERR_PATH = ""
class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
def ac_power_online():
    if sys.platform != "win32": return True
    status = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise OSError(ctypes.get_last_error(), "GetSystemPowerStatus failed")
    return status.ACLineStatus == 1

def log_error(message):
    with open(ERR_PATH, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now(datetime.timezone.utc).isoformat()} {message}\n")
def run(args, env=None, timeout=None, stderr_is_progress=False):
    try: r = subprocess.run(args, capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        log_error(f"timeout after {timeout}s: {' '.join(args)}"); return None
    if r.returncode or (r.stderr.strip() and not stderr_is_progress):   # benchmark prints its progress bar on stderr
        log_error(f"returncode={r.returncode} command={' '.join(args)}")
        if r.stderr.strip(): log_error("stderr: " + r.stderr.strip()[-2000:])
    return r
def bash():
    b = os.environ.get("DT_BASH") or r"C:\Program Files\Git\bin\bash.exe"
    return b if os.path.exists(b) else shutil.which("bash")
def cluster(*args):
    return run([bash(), "harness/cluster.sh", *args], env=dict(os.environ, MSYS_NO_PATHCONV="1"))
def bench_down(): subprocess.run(["docker", "rm", "-f", BENCH], capture_output=True)

def leader():
    r = run(["docker", "exec", "n1", "etcdctl", "--command-timeout=2s", "--endpoints",
             ",".join(f"http://172.30.0.1{i}:2379" for i in range(1, N + 1)), "endpoint", "status", "-w", "json"])
    if not r or not r.stdout.strip(): return None
    try:
        for e in json.loads(r.stdout):
            if e["Status"]["header"]["member_id"] == e["Status"]["leader"]: return e["Endpoint"].replace("http://", "")
    except (json.JSONDecodeError, KeyError, TypeError) as e: log_error(f"leader status parse error: {e}")
    return None

SUMMARY = {k: re.compile(rf"{k}:\s+([\d.]+)") for k in ("Total", "Slowest", "Fastest", "Average", "Stddev", "Requests/sec")}
def bench_step(endpoint, rate):
    """One 10 s step: put --rate R with total = R * 10 requests. Returns parsed summary or None."""
    total = rate * STEP_S
    r = run(["docker", "exec", BENCH, "/bench/benchmark", "--endpoints", endpoint, "--conns", str(CONNS),
             "--clients", str(CLIENTS), "put", "--rate", str(rate), "--total", str(total)], timeout=STEP_S * 30, stderr_is_progress=True)
    if not r or r.returncode: return None
    out = {k: (float(m.group(1)) if (m := p.search(r.stdout)) else None) for k, p in SUMMARY.items()}
    errs = len(re.findall(r"(?im)^\s*\d+\s+error|error:", r.stdout))
    if out["Requests/sec"] is None: log_error(f"could not parse benchmark output: {r.stdout[-500:]}"); return None
    out["errors"] = errs; out["total"] = total
    return out

def main():
    global ERR_PATH
    if len(sys.argv) != 4 or sys.argv[1] not in ("raft", "dynatune"):
        raise SystemExit("usage: peak_throughput.py <raft|dynatune> <reps> <out.csv>")
    method, reps, out_path = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    if not os.path.exists("bin/benchmark"): raise SystemExit("bin/benchmark missing")
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    ERR_PATH = out_path + ".err.log"; open(ERR_PATH, "w", encoding="utf-8").close()
    f = open(out_path, "w", newline="", encoding="utf-8"); w = csv.writer(f)
    w.writerow(["rep", "offered_rps", "achieved_rps", "avg_latency_ms", "stddev_latency_ms", "slowest_ms",
                "fastest_ms", "duration_s", "requests", "errors", "leader"]); f.flush()
    rc = 0
    try:
        for rep in range(reps):
            if not ac_power_online():
                log_error(f"rep {rep}: PowerLineStatus is not Online; aborting."); print("PowerLineStatus is not Online; aborting.", flush=True)
                rc = 2; break
            bench_down(); cluster("down")
            if cluster("up", method).returncode: raise RuntimeError("cluster.sh up failed")
            bench_dir = os.path.abspath("bin").replace("\\", "/")
            if run(["docker", "run", "-d", "--name", BENCH, "--net", "dtnet", "--ip", "172.30.0.100",
                    "-v", f"{bench_dir}/benchmark:/bench/benchmark:ro", "dynatune:local", "sleep", "infinity"],
                   env=dict(os.environ, MSYS_NO_PATHCONV="1")).returncode:
                raise RuntimeError("could not start benchmark container")
            L, deadline = None, time.monotonic() + 60
            while L is None and time.monotonic() < deadline:
                L = leader()
                if L is None: time.sleep(0.5)
            if L is None:
                log_error(f"rep {rep}: no leader after 60 s"); continue
            time.sleep(5)   # let Dynatune collect its first RTT samples (no failures are induced in this experiment)
            best, no_gain, rate = 0.0, 0, START_RPS
            while rate <= MAX_RPS and no_gain < NO_GAIN_STEPS:
                if not ac_power_online():
                    log_error(f"rep {rep} rate {rate}: PowerLineStatus left Online; aborting."); print("PowerLineStatus left Online; aborting.", flush=True)
                    rc = 2; break
                s = bench_step(L, rate)
                if s is None:
                    w.writerow([rep, rate, "", "", "", "", "", "", "", "", L]); f.flush(); no_gain += 1
                else:
                    w.writerow([rep, rate, round(s["Requests/sec"], 1), round(s["Average"] * 1000, 1), round(s["Stddev"] * 1000, 1),
                                round(s["Slowest"] * 1000, 1), round(s["Fastest"] * 1000, 1), s["Total"], s["total"], s["errors"], L]); f.flush()
                    print(f"{method} rep {rep} offered {rate} achieved {s['Requests/sec']:.0f} avg {s['Average']*1000:.0f} ms", flush=True)
                    if s["Requests/sec"] > best * 1.02: best, no_gain = s["Requests/sec"], 0
                    else: no_gain += 1
                rate += STEP_RPS
            if rc: break
    except Exception as e:
        log_error(f"error: {e!r}"); print(f"error: {e}", flush=True); rc = 1
    finally:
        bench_down(); cluster("down"); f.close()
    return rc

if __name__ == "__main__":
    sys.exit(main())
