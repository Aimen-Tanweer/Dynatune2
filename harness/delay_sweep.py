# usage: python harness/delay_sweep.py <config: dynatune|raft|raft-low> <pattern: gradual|radical> <out.csv>
# Fig 6 (paper Sec. IV-C1): vary the RTT on all 5 nodes (netem delay = RTT/2 per node, tc qdisc change),
# no client load, no failures. Every second, record per node the latest randomizedElectionTimeout,
# heartbeat interval, role and term, plus the third smallest randomizedTimeout among the five servers.
# Starts a fresh cluster with harness/cluster.sh and always takes it down at the end.
import subprocess, threading, json, time, sys, os, csv, re, datetime, ctypes, shutil, gzip

N = 5; names = [f"n{i}" for i in range(1, N + 1)]
CONFIGS = {  # config -> (cluster.sh mode, ET ms, HB ms)
    "dynatune": ("dynatune", 1000, 100),
    "raft":     ("raft", 1000, 100),
    "raft-low": ("raft", 100, 10),     # paper: "election parameters to 1/10 of the default values"
}
def pattern_schedule(p):  # list of (start_s, rtt_ms)
    if p == "gradual":    # 50 -> 200 in 10 ms steps, back to 50, one minute each (31 steps, 1860 s)
        rtts = list(range(50, 201, 10)) + list(range(190, 49, -10))
        return [(60 * k, r) for k, r in enumerate(rtts)], 60 * len(rtts)
    if p == "radical":    # 60 s @50, 60 s @500, 120 s @50 (240 s; tail length read from the paper's figure)
        return [(0, 50), (60, 500), (120, 50)], 240
    raise SystemExit(f"unknown pattern {p}")

ERR_PATH = ""
class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
IGNORE_POWER = os.environ.get("DT_IGNORE_POWER") == "1"   # user override: run on battery too
def ac_line_status():
    if sys.platform != "win32": return 1
    status = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise OSError(ctypes.get_last_error(), "GetSystemPowerStatus failed")
    return status.ACLineStatus
def ac_power_online():
    return IGNORE_POWER or ac_line_status() == 1

err_lock = threading.Lock()
def log_error(message):
    with err_lock, open(ERR_PATH, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now(datetime.timezone.utc).isoformat()} {message}\n")
def run(args, env=None):
    r = subprocess.run(args, capture_output=True, text=True, env=env)
    if r.returncode or r.stderr.strip():
        log_error(f"returncode={r.returncode} command={' '.join(args)}")
        if r.stderr.strip(): log_error("stderr: " + r.stderr.strip())
    return r
def bash():
    b = os.environ.get("DT_BASH") or r"C:\Program Files\Git\bin\bash.exe"
    return b if os.path.exists(b) else shutil.which("bash")
def cluster(*args, et=1000, hb=100):
    env = dict(os.environ, ET=str(et), HB=str(hb), MSYS_NO_PATHCONV="1")
    return run([bash(), "harness/cluster.sh", *args], env=env)
def ts(s): return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()

# ---- log followers: one `docker logs -f` per node, parsed into shared state ----
RT_RE = re.compile(r"randomizedElectionTimeout[:=] ?(\d+)")       # fc084cf raft.go:1912, :2134, :2140, :2150
HB_RE = re.compile(r"interval set to (-?\d+)")                     # fc084cf raft.go:1913
ROLE_RE = re.compile(r"became (follower|pre-candidate|candidate|leader) at term (\d+)")
lock = threading.Lock()
state = {n: {"rt": None, "hb": None, "role": "", "term": 0} for n in names}
events = []   # (log_ts, node, event, term), consumed by the main thread
def follow(name, proc):
    for line in proc.stdout:
        if "andomizedElectionTimeout" in line:
            m = RT_RE.search(line)
            if m:
                with lock: state[name]["rt"] = int(m.group(1))
        if "interval set to" in line:
            m = HB_RE.search(line)
            if m and int(m.group(1)) > 0:
                with lock: state[name]["hb"] = int(m.group(1))
        if "became " in line and line.startswith("{"):
            m = ROLE_RE.search(line)
            if not m: continue
            try: t = ts(json.loads(line)["ts"])
            except Exception as e:
                log_error(f"{name}: could not parse role line: {e}: {line.strip()[:200]}"); continue
            with lock:
                state[name]["role"] = m.group(1); state[name]["term"] = int(m.group(2))
                events.append((t, name, m.group(1), int(m.group(2))))

def snapshot():
    with lock:
        s = {n: dict(v) for n, v in state.items()}
    maxterm = max(v["term"] for v in s.values())
    leaders = [n for n, v in s.items() if v["role"] == "leader" and v["term"] == maxterm]
    rts = sorted(v["rt"] for v in s.values() if v["rt"] is not None)
    third = rts[2] if len(rts) >= 3 else None
    return s, (leaders[0] if leaders else ""), maxterm, third

def set_delay(rtt_ms):
    one_way = rtt_ms / 2
    results = {}
    def one(n): results[n] = run(["docker", "exec", n, "tc", "qdisc", "change", "dev", "eth0", "root", "netem", "delay", f"{one_way:g}ms"]).returncode == 0
    th = [threading.Thread(target=one, args=(n,)) for n in names]
    for t in th: t.start()
    for t in th: t.join()
    return all(results.values())

def save_raw_logs(out_path, config, pattern):
    """gzip each node's full docker log to <out dir>/raw/<config>-<pattern>-nX.log.gz so numbers can be re-checked."""
    raw = os.path.join(os.path.dirname(out_path) or ".", "raw"); os.makedirs(raw, exist_ok=True)
    for n in names:
        try:
            with gzip.open(os.path.join(raw, f"{config}-{pattern}-{n}.log.gz"), "wb") as gz:
                p = subprocess.Popen(["docker", "logs", n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                shutil.copyfileobj(p.stdout, gz, 1 << 20)
                if p.wait(): log_error(f"docker logs {n} returned {p.returncode} while saving raw log")
        except Exception as e:
            log_error(f"saving raw log for {n} failed: {e!r}")

def main():
    global ERR_PATH
    if len(sys.argv) != 4 or sys.argv[1] not in CONFIGS:
        raise SystemExit("usage: delay_sweep.py <dynatune|raft|raft-low> <gradual|radical> <out.csv>")
    config, pattern, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
    mode, et, hb = CONFIGS[config]; sched, total = pattern_schedule(pattern)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    ERR_PATH = out_path + ".err.log"; open(ERR_PATH, "w", encoding="utf-8").close()
    meta = {"config": config, "pattern": pattern, "cluster_mode": mode, "ET_ms": et, "HB_ms": hb,
            "schedule": sched, "total_s": total, "netem": "RTT/2 per node, all 5 nodes", "aborted": None,
            "power_check": "disabled (DT_IGNORE_POWER=1)" if IGNORE_POWER else "enabled",
            "ac_line_status_at_start": ac_line_status()}
    if IGNORE_POWER:
        log_error(f"PowerLineStatus check disabled by user (DT_IGNORE_POWER=1); ACLineStatus at start={ac_line_status()}")
    if not ac_power_online():
        log_error("PowerLineStatus is not Online; aborting before start."); print("PowerLineStatus is not Online; aborting.", flush=True)
        return 2

    procs = []
    f = open(out_path, "w", newline="", encoding="utf-8"); w = csv.writer(f)
    w.writerow(["t_s", "rtt_ms", "leader", "term", "rt_third_ms"] + [f"rt_{n}" for n in names]
               + [f"hb_{n}" for n in names] + [f"role_{n}" for n in names] + [f"term_{n}" for n in names]); f.flush()
    ef = open(out_path.replace(".csv", "") + ".events.csv", "w", newline="", encoding="utf-8"); ew = csv.writer(ef)
    ew.writerow(["t_s", "node", "event", "term"]); ef.flush()
    sf = open(out_path.replace(".csv", "") + ".schedule.csv", "w", newline="", encoding="utf-8"); sw = csv.writer(sf)
    sw.writerow(["step", "rtt_ms", "netem_ms", "t_planned_s", "t_applied_s", "ok"]); sf.flush()
    rc = 0
    try:
        cluster("down")
        if cluster("up", mode, et=et, hb=hb).returncode:
            raise RuntimeError("cluster.sh up failed")
        for n in names:
            p = subprocess.Popen(["docker", "logs", "-f", n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, encoding="utf-8", errors="replace", bufsize=1)
            procs.append(p); threading.Thread(target=follow, args=(n, p), daemon=True).start()
        # wait for a leader (no warm-up beyond that)
        deadline = time.monotonic() + 60
        while not snapshot()[1]:
            if not ac_power_online(): raise KeyboardInterrupt("power")
            if time.monotonic() > deadline: raise RuntimeError("no leader within 60 s of cluster start")
            time.sleep(0.2)
        # first delay, then t=0; clock offset maps container log timestamps onto host time
        ok = set_delay(sched[0][1]); t0 = time.time()
        r = run(["docker", "exec", "n1", "date", "+%s.%N"]); host_mid = time.time()
        offset = float(r.stdout.strip()) - host_mid if r.returncode == 0 and r.stdout.strip() else 0.0
        if r.returncode: log_error("could not read container clock; assuming offset 0")
        t0_vm = t0 + offset
        meta.update({"t0_host": t0, "clock_offset_s": offset, "leader_at_t0": snapshot()[1]})
        sw.writerow([0, sched[0][1], sched[0][1] / 2, 0, 0.0, ok]); sf.flush()
        next_step = 1; k = 0; ev_done = 0
        while True:
            if not ac_power_online():
                log_error(f"PowerLineStatus left Online at t={time.time() - t0:.1f}s; aborting.")
                print("PowerLineStatus left Online; aborting.", flush=True)
                meta["aborted"] = "power"; rc = 2; break
            now = time.time() - t0
            if next_step < len(sched) and now >= sched[next_step][0]:
                ok = set_delay(sched[next_step][1])
                sw.writerow([next_step, sched[next_step][1], sched[next_step][1] / 2, sched[next_step][0],
                             round(time.time() - t0, 3), ok]); sf.flush()
                if not ok: log_error(f"step {next_step}: tc qdisc change failed on at least one node")
                next_step += 1
            if now >= k:
                s, leader, term, third = snapshot()
                rtt = [r_ for st, r_ in sched if st <= now][-1]
                w.writerow([k, rtt, leader, term, third if third is not None else ""]
                           + [s[n]["rt"] if s[n]["rt"] is not None else "" for n in names]
                           + [s[n]["hb"] if s[n]["hb"] is not None else "" for n in names]
                           + [s[n]["role"] for n in names] + [s[n]["term"] for n in names]); f.flush()
                if k % 60 == 0: print(f"{config}/{pattern} t={k}s rtt={rtt} leader={leader} term={term} rt3={third}", flush=True)
                k += 1
            with lock: new = events[ev_done:]; ev_done = len(events)
            for (t, n, e, tm) in new:
                ew.writerow([round(t - t0_vm, 3), n, e, tm])
            if new: ef.flush()
            if now >= total: break
            time.sleep(0.05)
        # drain the last events
        time.sleep(1)
        with lock: new = events[ev_done:]
        for (t, n, e, tm) in new: ew.writerow([round(t - t0_vm, 3), n, e, tm])
        ef.flush()
    except KeyboardInterrupt as e:
        meta["aborted"] = "power" if str(e) == "power" else "interrupted"; rc = 2
        log_error(f"aborted: {meta['aborted']}")
    except Exception as e:
        meta["aborted"] = f"error: {e}"; rc = 1
        log_error(f"error: {e!r}"); print(f"error: {e}", flush=True)
    finally:
        for p in procs: p.kill()
        save_raw_logs(out_path, config, pattern)
        cluster("down")
        meta["finished_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with open(out_path.replace(".csv", "") + ".meta.json", "w", encoding="utf-8") as mf: json.dump(meta, mf, indent=1)
        f.close(); ef.close(); sf.close()
    return rc

if __name__ == "__main__":
    sys.exit(main())
