# usage: python harness/geo_failover.py <method: raft|dynatune> <runs> <out.csv>
# Fig 8 emulated (paper Sec. IV-D: the Sec. IV-B1 leader-failure test on five AWS regions), on one host.
# n1-n5 = Tokyo, London, Sao Paulo, N. California, Sydney; per-pair netem delay = RTT/2 each way from the saved
# cloudping matrix (harness/geo_delays.py), IP filter so TCP, UDP and ICMP alike; no loss, no jitter.
# Image dynatune:phase4 (adds ping, curl), --log-level info for both methods (both log lines used below are info level).
# Steps: fresh cluster -> ping all 10 pairs, stop (exit 3) if any pair is off by more than max(5 %, 5 ms) ->
# etcd TCP peer RTT from /metrics (reported, not gated) -> 30 s warm-up -> <runs> trials with the Fig 4 method
# (harness/failover.py, unchanged logic: docker pause the leader, 6 s observation, detection = earliest
# "is starting a new election" on a follower, OTS end = earliest "became leader at term"; 3 s before and 8 s after
# each trial). Extra columns: leader region, new leader and region, trial start/end host time (for the clock check).
# A throwaway dt-clocklog container logs the VM clock vs the Windows clock every 2.5 s for the whole run
# (<out>.clock.csv); trials overlapping a backward step > 0.4 s are marked invalid by harness/plot_fig8.py.
# Aborts (exit 2) if AC power leaves Online: unpauses, saves raw logs, takes the cluster down.
import subprocess, threading, json, time, sys, os, csv, re, datetime, ctypes, shutil, gzip, itertools
sys.path.insert(0, os.path.dirname(__file__))
import geo_delays
N = 5; names = [f"n{i}" for i in range(1, N + 1)]; IMAGE = "dynatune:phase4"; WARMUP_S = 30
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
def sleep_while_online(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not ac_power_online(): return False
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    return ac_power_online()
err_lock = threading.Lock()
def log_error(message):
    with err_lock, open(ERR_PATH, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now(datetime.timezone.utc).isoformat()} {message}\n")
def sh(c):
    result = subprocess.run(c, shell=True, capture_output=True, text=True)
    if result.returncode or result.stderr:
        log_error(f"returncode={result.returncode} command={c}")
        if result.stderr: log_error("stderr: " + result.stderr.strip()[:2000])
    return result.stdout
def bash():
    b = os.environ.get("DT_BASH") or r"C:\Program Files\Git\bin\bash.exe"
    return b if os.path.exists(b) else shutil.which("bash")
def cluster(*args):
    env = dict(os.environ, IMAGE=IMAGE, LOG="info", MSYS_NO_PATHCONV="1")
    m = geo_delays.rtt_matrix()
    for n in names: env[f"GEO_TC_{n}"] = geo_delays.tc_script(n, m)
    r = subprocess.run([bash(), "harness/cluster_p4.sh", *args], capture_output=True, text=True, env=env)
    if r.returncode or r.stderr.strip(): log_error(f"cluster_p4.sh {' '.join(args)}: rc={r.returncode} {r.stderr.strip()[:2000]}")
    return r

# ---- Fig 4 method (same logic as harness/failover.py) ----
def leader():
    out = sh("docker exec n1 etcdctl --command-timeout=2s --endpoints " + ",".join(f"http://172.30.0.1{i}:2379" for i in range(1, N + 1)) + " endpoint status -w json")
    if not out.strip(): return None
    try:
        for e in json.loads(out):
            if e["Status"]["header"]["member_id"] == e["Status"]["leader"]:
                return "n" + e["Endpoint"].split(".")[-1].split(":")[0][-1]
    except (json.JSONDecodeError, KeyError, TypeError, IndexError) as e:
        log_error(f"leader status parse error: {e}")
        return None
def ts(s): return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
def events(name, since):
    out = sh(f"docker logs --since {since:.3f} {name} 2>&1")
    det = lead = None
    for line in out.splitlines():
        if not line.startswith("{"): continue
        try: j = json.loads(line)
        except Exception: continue
        m = j.get("msg", "")
        if det is None and "is starting a new election" in m: det = ts(j["ts"])
        if lead is None and "became leader at term" in m: lead = ts(j["ts"])
    return det, lead

# ---- pair RTT checks ----
PING_RE = re.compile(r"rtt min/avg/max/mdev = ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms")
def ping_pairs(base):
    m = geo_delays.rtt_matrix(); rows = []; ok_all = True
    for a, b in itertools.combinations(names, 2):
        out = sh(f"docker exec {a} ping -c 20 -i 0.2 -q {geo_delays.ip(b)}")
        g = PING_RE.search(out); target = m[(a, b)]
        meas = float(g.group(2)) if g else None
        tol = max(0.05 * target, 5.0); ok = meas is not None and abs(meas - target) <= tol
        ok_all &= ok
        rows.append([a, geo_delays.REGION[a][0], b, geo_delays.REGION[b][0], target, meas,
                     float(g.group(1)) if g else "", float(g.group(3)) if g else "", round(meas - target, 2) if g else "", round(tol, 2), ok])
    with open(base + ".ping.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["a", "region_a", "b", "region_b", "target_rtt_ms", "ping_avg_ms", "ping_min_ms", "ping_max_ms", "diff_ms", "tolerance_ms", "ok"]); w.writerows(rows)
    return ok_all, rows
def tcp_peer_rtt(base):
    """etcd_network_peer_round_trip_time_seconds (rafthttp prober over TCP/HTTP): mean = sum/count per directed pair."""
    ids = {}
    out = sh("docker exec n1 etcdctl --endpoints http://172.30.0.11:2379 member list -w json")
    try: ids = {format(mb["ID"], "x"): mb["name"] for mb in json.loads(out)["members"]}
    except Exception as e: log_error(f"member list: {e!r}")
    rows = []
    for a in names:
        txt = sh(f"docker exec {a} curl -s http://127.0.0.1:2379/metrics")
        s, c = {}, {}
        for line in txt.splitlines():
            mm = re.match(r'etcd_network_peer_round_trip_time_seconds_(sum|count)\{To="([0-9a-f]+)"\} ([\d.e+-]+)', line)
            if mm: (s if mm.group(1) == "sum" else c)[mm.group(2)] = float(mm.group(3))
        for pid, cnt in c.items():
            if cnt > 0: rows.append([a, ids.get(pid, pid), int(cnt), round(1000 * s[pid] / cnt, 1)])
    with open(base + ".tcp_rtt.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["from", "to", "probes", "mean_rtt_ms"]); w.writerows(rows)
    return rows

# ---- VM clock vs Windows clock for the whole run (as loss_sweep.py) ----
CLOCK_NAME = "dt-clocklog"
def clock_logger(path, t_ref, stop):
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    subprocess.run(["docker", "rm", "-f", CLOCK_NAME], capture_output=True)
    r = subprocess.run(["docker", "run", "-d", "--rm", "--name", CLOCK_NAME, "--entrypoint", "sleep", "dynatune:local", "86400"],
                       capture_output=True, text=True, env=env)
    if r.returncode: log_error(f"clock logger: could not start {CLOCK_NAME}: {r.stderr.strip()}"); return
    with open(path, "w", newline="", encoding="utf-8") as cf:
        cw = csv.writer(cf); cw.writerow(["t_host_rel_s", "host_unix_s", "offset_vm_minus_host_s", "exec_rtt_s"]); cf.flush()
        while not stop.is_set():
            h0 = time.time()
            out = subprocess.run(["docker", "exec", CLOCK_NAME, "date", "+%s.%N"], capture_output=True, text=True)
            h1 = time.time()
            try: cw.writerow([round((h0 + h1) / 2 - t_ref, 3), round((h0 + h1) / 2, 3), round(float(out.stdout) - (h0 + h1) / 2, 4), round(h1 - h0, 3)]); cf.flush()
            except ValueError: log_error(f"clock logger: bad date output {out.stdout!r} {out.stderr.strip()!r}")
            stop.wait(2.5)
    subprocess.run(["docker", "rm", "-f", CLOCK_NAME], capture_output=True)

def save_raw_logs(out_path, run_name):
    raw = os.path.join(os.path.dirname(out_path) or ".", "raw"); os.makedirs(raw, exist_ok=True)
    for n in names:
        try:
            with gzip.open(os.path.join(raw, f"{run_name}-{n}.log.gz"), "wb") as gz:
                p = subprocess.Popen(["docker", "logs", n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                shutil.copyfileobj(p.stdout, gz, 1 << 20)
                if p.wait(): log_error(f"docker logs {n} returned {p.returncode} while saving raw log")
        except Exception as e:
            log_error(f"saving raw log for {n} failed: {e!r}")

def main():
    global ERR_PATH
    if len(sys.argv) != 4 or sys.argv[1] not in ("raft", "dynatune"):
        raise SystemExit("usage: geo_failover.py <raft|dynatune> <runs> <out.csv>")
    method, runs, out_path = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    base = out_path[:-4] if out_path.endswith(".csv") else out_path; run_name = os.path.basename(base)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    ERR_PATH = out_path + ".err.log"; open(ERR_PATH, "w", encoding="utf-8").close()
    meta = {"method": method, "runs_requested": runs, "image": IMAGE, "log_level": "info", "regions": geo_delays.REGION,
            "rtt_matrix_ms": {f"{a}-{b}": v for (a, b), v in geo_delays.rtt_matrix().items() if a < b},
            "rtt_source": "cloudping.co p50 1D, fetched 2026-12-22 12:12 GMT, mean of both directions (TCP connect time)",
            "warmup_s": WARMUP_S, "observation_s": 6, "pre_trial_s": 3, "post_trial_s": 8, "aborted": None}
    if not ac_power_online():
        log_error("PowerLineStatus is not Online; aborting before start."); print("PowerLineStatus is not Online; aborting.", flush=True); return 2
    clock_stop = threading.Event(); t_ref = time.time(); meta["clock_log_t_ref_host"] = t_ref
    clock_th = threading.Thread(target=clock_logger, args=(base + ".clock.csv", t_ref, clock_stop), daemon=True); clock_th.start()
    csv_file = open(out_path, "w", newline="", encoding="utf-8"); w = csv.writer(csv_file)
    w.writerow(["run", "leader", "leader_region", "detection_ms", "ots_ms", "new_leader", "new_leader_region",
                "t0_host", "t_unpause_host", "status"]); csv_file.flush()
    rc = 0; paused = None
    try:
        cluster("down")
        if cluster("up", method).returncode: raise RuntimeError("cluster_p4.sh up failed")
        deadline = time.monotonic() + 60
        while leader() is None:
            if not ac_power_online(): raise KeyboardInterrupt("power")
            if time.monotonic() > deadline: raise RuntimeError("no leader within 60 s of cluster start")
            time.sleep(0.5)
        if not sleep_while_online(10): raise KeyboardInterrupt("power")   # let the rafthttp prober collect TCP RTT samples
        ok, rows = ping_pairs(base)
        for r_ in rows: print(f"ping {r_[0]}-{r_[2]} ({r_[1]}-{r_[3]}): target {r_[4]} ms, measured {r_[5]} ms, ok={r_[10]}", flush=True)
        meta["ping_ok"] = ok; meta["tcp_rtt_rows"] = len(tcp_peer_rtt(base))
        if not ok:
            log_error("ping check failed: at least one pair off by more than max(5 %, 5 ms); stopping before any trial")
            print("PING CHECK FAILED; stopping before any trial", flush=True); meta["aborted"] = "ping check"; rc = 3; return rc
        if not sleep_while_online(WARMUP_S): raise KeyboardInterrupt("power")
        for r in range(runs):
            L = None; deadline = time.monotonic() + 60
            while L is None and time.monotonic() < deadline:
                if not ac_power_online(): raise KeyboardInterrupt("power")
                L = leader()
                if L is None: time.sleep(0.5)
            if L is None:
                log_error(f"run {r}: no leader after 60 seconds")
                w.writerow([r, "", "", "", "", "", "", "", "", "no leader after 60 s"]); csv_file.flush(); print(r, "no leader after 60 seconds", flush=True); continue
            if not sleep_while_online(3): raise KeyboardInterrupt("power")
            t0 = time.time(); sh(f"docker pause {L}"); paused = L
            try: online = sleep_while_online(6)
            finally: sh(f"docker unpause {L}"); paused = None; t_un = time.time()
            if not online:
                w.writerow([r, L, geo_delays.REGION[L][0], "", "", "", "", round(t0, 3), round(t_un, 3), "power left Online during observation"]); csv_file.flush()
                raise KeyboardInterrupt("power")
            dets, leads = [], []
            for n in names:
                if n == L: continue
                d, l = events(n, t0)
                if d: dets.append(d)
                if l: leads.append((l, n))
            if dets and leads:
                det = (min(dets) - t0) * 1000; lt, ln = min(leads); ots = (lt - t0) * 1000
                w.writerow([r, L, geo_delays.REGION[L][0], round(det), round(ots), ln, geo_delays.REGION[ln][0], round(t0, 3), round(t_un, 3), "ok"])
                print(r, L, geo_delays.REGION[L][0], round(det), round(ots), "->", ln, flush=True)
            else:
                log_error(f"run {r}: no election seen for leader {L}")
                w.writerow([r, L, geo_delays.REGION[L][0], "", "", "", "", round(t0, 3), round(t_un, 3), "no election seen"]); print(r, L, "no election seen", flush=True)
            csv_file.flush()
            if not sleep_while_online(8): raise KeyboardInterrupt("power")
    except KeyboardInterrupt as e:
        meta["aborted"] = "power" if str(e) == "power" else "interrupted"; rc = 2
        log_error(f"aborted: {meta['aborted']}"); print(f"aborted: {meta['aborted']}", flush=True)
    except Exception as e:
        meta["aborted"] = f"error: {e}"; rc = 1; log_error(f"error: {e!r}"); print(f"error: {e}", flush=True)
    finally:   # meta first, cluster down always
        if paused: sh(f"docker unpause {paused}")
        clock_stop.set(); clock_th.join(15)
        meta["finished_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with open(base + ".meta.json", "w", encoding="utf-8") as mf: json.dump(meta, mf, indent=1)
        csv_file.close()
        try: save_raw_logs(out_path, run_name)
        except Exception as e: log_error(f"save_raw_logs failed: {e!r}")
        for attempt in range(3):
            try:
                if cluster("down").returncode == 0: break
            except Exception as e: log_error(f"cluster down attempt {attempt + 1} failed: {e!r}")
            time.sleep(5)
    return rc

if __name__ == "__main__":
    sys.exit(main())
