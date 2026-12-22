# usage: python harness/loss_sweep.py <method: dynatune|fixk> <schedule: pilot|full|full-info|info0|smoke-info> <out.csv>
# Fig 7 (paper Sec. IV-C2): RTT fixed at 200 ms (netem delay 100 ms on every node's egress), packet loss
# 0 -> 30 -> 0 % in 5 % steps, 3 min each ("full"); "pilot" = 0/15/30 %, 1 min each; "info0" = 0 % for 1 min
# with --log-level info (CPU check without debug logging; h is not logged at info level). Any schedule ending in
# "-info" (or info0) runs with --log-level info: "full-info" = "full"; "smoke-info" = 0 %, 5 %, 1 min each (script test).
# For the whole run (from before cluster start to after the last step) a throwaway container dt-clocklog, outside
# n1-n5, logs the Docker VM clock against the Windows clock every 2.5 s to <out>.clock.csv (as clock_probe.py does);
# check it with harness/clock_check.py. Info runs have no RTT log lines, so rtt_check.py cannot guard them.
# netem loss applies to every node's egress, so each direction (TCP and UDP) loses p independently.
# Every 5 s (paper: "every 5 s from each container with docker stats") records docker stats plus exact
# counters read inside each container: cgroup cpu.stat, eth0 rx/tx bytes, /proc/net/snmp UDP/TCP, tc -s.
# Every 1 s records the leader's per-follower heartbeat interval h (fc084cf raft.go:904), each follower's
# own loss estimate and h (raft.go:1904) and randomizedElectionTimeout.
# Starts a fresh cluster with harness/cluster_p4.sh and always takes it down at the end.
import subprocess, threading, json, time, sys, os, csv, re, datetime, ctypes, shutil, gzip

N = 5; names = [f"n{i}" for i in range(1, N + 1)]
RTT_MS = 200; WARMUP_S = 30
def loss_schedule(s):  # list of (start_s, loss_pct), total_s
    if s in ("full", "full-info"):
        losses = list(range(0, 31, 5)) + list(range(25, -1, -5))   # 13 steps
        return [(180 * k, p) for k, p in enumerate(losses)], 180 * len(losses)
    if s == "pilot": return [(0, 0), (60, 15), (120, 30)], 180
    if s == "info0": return [(0, 0)], 60
    if s == "smoke-info": return [(0, 0), (60, 5)], 120
    raise SystemExit(f"unknown schedule {s}")

ERR_PATH = ""
class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
def ac_line_status():
    if sys.platform != "win32": return 1
    status = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise OSError(ctypes.get_last_error(), "GetSystemPowerStatus failed")
    return status.ACLineStatus
def ac_power_online(): return ac_line_status() == 1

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
def cluster(*args, log="debug"):
    env = dict(os.environ, ONEWAY=str(RTT_MS // 2), LOG=log, MSYS_NO_PATHCONV="1")
    return run([bash(), "harness/cluster_p4.sh", *args], env=env)
def ts(s): return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()

# ---- log followers: one `docker logs -f` per node ----
HBSENT_RE = re.compile(r"Heartbeat sent from (\d+) to (\d+), timeout: (\d+)")             # raft.go:904 (leader)
PLR_RE = re.compile(r"packet loss rate after receiving heartbeat from (\d+): ([-\d.eE+]+), Using K: (-?\d+), "
                    r"optimizeHeartbeatInterval: (\w+), calculated heartbeat interval: (-?\d+)")  # raft.go:1904 (follower)
RT_RE = re.compile(r"Current randomizedElectionTimeout: (\d+)")                            # raft.go:1912
ROLE_RE = re.compile(r"became (follower|pre-candidate|candidate|leader) at term (\d+)")
ELECT_RE = re.compile(r"is starting a new election at term (\d+)")
lock = threading.Lock()
state = {n: {"role": "", "term": 0, "rt": None, "p": None, "hb_self": None, "h_to": {}, "sent": 0} for n in names}
events = []   # (log_ts, node, event, term)
def follow(name, proc):
    for line in proc.stdout:
        if "Heartbeat sent from" in line:
            m = HBSENT_RE.search(line)
            if m:
                with lock: state[name]["h_to"][m.group(2)] = int(m.group(3)); state[name]["sent"] += 1
            continue
        if "packet loss rate after" in line:
            m = PLR_RE.search(line)
            if m:
                with lock: state[name]["p"] = float(m.group(2)); state[name]["hb_self"] = int(m.group(5))
            continue
        if "Current randomizedElectionTimeout" in line:
            m = RT_RE.search(line)
            if m:
                with lock: state[name]["rt"] = int(m.group(1))
            continue
        if ("became " in line or "starting a new election" in line) and line.startswith("{"):
            m = ROLE_RE.search(line); e = ELECT_RE.search(line)
            if not m and not e: continue
            try: t = ts(json.loads(line)["ts"])
            except Exception as ex:
                log_error(f"{name}: could not parse role line: {ex}: {line.strip()[:200]}"); continue
            with lock:
                if m:
                    state[name]["role"] = m.group(1); state[name]["term"] = int(m.group(2))
                    events.append((t, name, m.group(1), int(m.group(2))))
                else: events.append((t, name, "starting-election", int(e.group(1))))

def leader_now():
    with lock:
        maxterm = max(v["term"] for v in state.values())
        ls = [n for n, v in state.items() if v["role"] == "leader" and v["term"] == maxterm]
    return (ls[0] if ls else ""), maxterm

def set_loss(loss_pct):
    results = {}
    def one(n): results[n] = run(["docker", "exec", n, "tc", "qdisc", "change", "dev", "eth0", "root", "netem",
                                  "delay", f"{RTT_MS // 2}ms", "loss", f"{loss_pct:g}%"]).returncode == 0
    th = [threading.Thread(target=one, args=(n,)) for n in names]
    for t in th: t.start()
    for t in th: t.join()
    return all(results.values())

# ---- 5 s sampler: docker stats (paper's tool) + exact in-container counters ----
COUNTERS = ("cat /sys/fs/cgroup/cpu.stat; echo RX $(cat /sys/class/net/eth0/statistics/rx_bytes); "
            "echo TX $(cat /sys/class/net/eth0/statistics/tx_bytes); cat /proc/net/snmp; tc -s qdisc show dev eth0")
NETEM_RE = re.compile(r"Sent (\d+) bytes (\d+) pkt \(dropped (\d+)")
STAT_COLS = ["t_s", "node", "role", "docker_cpu_pct", "docker_netio", "cpu_usage_usec", "nr_periods", "nr_throttled",
             "throttled_usec", "rx_bytes", "tx_bytes", "udp_in", "udp_out", "udp_inerrors", "udp_rcvbuferrors",
             "tcp_in_segs", "tcp_out_segs", "tcp_retrans_segs", "netem_sent_pkt", "netem_dropped"]
def parse_counters(text):
    d = {}; snmp = {}
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        k = ln.split()
        if len(k) == 2 and k[0] in ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec"): d[k[0]] = int(k[1])
        if len(k) == 2 and k[0] in ("RX", "TX"): d[k[0].lower() + "_bytes"] = int(k[1])
        if ln.startswith(("Udp:", "Tcp:")) and i + 1 < len(lines) and lines[i + 1].startswith(ln[:4]) and not lines[i + 1].split()[1].isalpha():
            snmp[ln[:3]] = dict(zip(ln.split()[1:], lines[i + 1].split()[1:]))
    m = NETEM_RE.search(text)
    u, t = snmp.get("Udp", {}), snmp.get("Tcp", {})
    return [d.get("usage_usec"), d.get("nr_periods"), d.get("nr_throttled"), d.get("throttled_usec"),
            d.get("rx_bytes"), d.get("tx_bytes"), u.get("InDatagrams"), u.get("OutDatagrams"), u.get("InErrors"),
            u.get("RcvbufErrors"), t.get("InSegs"), t.get("OutSegs"), t.get("RetransSegs"),
            m.group(2) if m else None, m.group(3) if m else None]
def sample(t_rel, sw, sf):
    ds, cnt = {}, {}
    def dstats():
        r = run(["docker", "stats", "--no-stream", "--format", "{{json .}}", *names])
        for ln in r.stdout.splitlines():
            try: j = json.loads(ln); ds[j["Name"]] = (j["CPUPerc"].rstrip("%"), j["NetIO"])
            except Exception as ex: log_error(f"docker stats parse: {ex}: {ln[:200]}")
    def one(n): cnt[n] = parse_counters(run(["docker", "exec", n, "sh", "-c", COUNTERS]).stdout)
    th = [threading.Thread(target=dstats)] + [threading.Thread(target=one, args=(n,)) for n in names]
    for t in th: t.start()
    for t in th: t.join()
    with lock: roles = {n: state[n]["role"] for n in names}
    for n in names:
        sw.writerow([round(t_rel, 3), n, roles[n], *ds.get(n, ("", ""))] + cnt.get(n, [None] * 15))
    sf.flush()

# ---- VM clock vs Windows clock for the whole run, from a container outside n1-n5 ----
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

def member_ids():
    r = run(["docker", "exec", "n1", "etcdctl", "--endpoints", "http://172.30.0.11:2379", "member", "list", "-w", "json"])
    try: return {str(m["ID"]): m["name"] for m in json.loads(r.stdout)["members"]}
    except Exception as e: log_error(f"member list: {e!r}"); return {}

def main():
    global ERR_PATH
    if len(sys.argv) != 4 or sys.argv[1] not in ("dynatune", "fixk"):
        raise SystemExit("usage: loss_sweep.py <dynatune|fixk> <pilot|full|info0> <out.csv>")
    method, sched_name, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
    sched, total = loss_schedule(sched_name); log = "info" if sched_name == "info0" or sched_name.endswith("-info") else "debug"
    base = out_path[:-4] if out_path.endswith(".csv") else out_path; run_name = os.path.basename(base)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    ERR_PATH = out_path + ".err.log"; open(ERR_PATH, "w", encoding="utf-8").close()
    meta = {"method": method, "schedule_name": sched_name, "log_level": log, "loss_schedule": sched, "total_s": total,
            "schedule": [[0, RTT_MS]],          # RTT schedule, read by rtt_check.py
            "netem": f"delay {RTT_MS // 2}ms loss p% on every node's eth0 egress", "warmup_s": WARMUP_S,
            "cpus_per_container": 0.7, "heartbeat_k_flag": 10, "aborted": None,
            "ac_line_status_at_start": ac_line_status()}
    if not ac_power_online():
        log_error("PowerLineStatus is not Online; aborting before start."); print("PowerLineStatus is not Online; aborting.", flush=True)
        return 2
    procs = []
    f = open(out_path, "w", newline="", encoding="utf-8"); w = csv.writer(f)
    w.writerow(["t_s", "loss_pct", "leader", "term", "hb_sent_total"] + [f"h_to_{n}" for n in names]
               + [f"p_est_{n}" for n in names] + [f"h_self_{n}" for n in names] + [f"rt_{n}" for n in names]); f.flush()
    sf = open(base + ".stats.csv", "w", newline="", encoding="utf-8"); sw = csv.writer(sf); sw.writerow(STAT_COLS); sf.flush()
    ef = open(base + ".events.csv", "w", newline="", encoding="utf-8"); ew = csv.writer(ef); ew.writerow(["t_s", "node", "event", "term"]); ef.flush()
    pf = open(base + ".schedule.csv", "w", newline="", encoding="utf-8"); pw = csv.writer(pf)
    pw.writerow(["step", "loss_pct", "t_planned_s", "t_applied_s", "ok"]); pf.flush()
    rc = 0
    clock_stop = threading.Event(); t_ref = time.time(); meta["clock_log_t_ref_host"] = t_ref
    clock_th = threading.Thread(target=clock_logger, args=(base + ".clock.csv", t_ref, clock_stop), daemon=True); clock_th.start()
    try:
        cluster("down")
        if cluster("up", method, log=log).returncode: raise RuntimeError("cluster_p4.sh up failed")
        for n in names:
            p = subprocess.Popen(["docker", "logs", "-f", n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, encoding="utf-8", errors="replace", bufsize=1)
            procs.append(p); threading.Thread(target=follow, args=(n, p), daemon=True).start()
        deadline = time.monotonic() + 60
        while not leader_now()[0]:
            if not ac_power_online(): raise KeyboardInterrupt("power")
            if time.monotonic() > deadline: raise RuntimeError("no leader within 60 s of cluster start")
            time.sleep(0.2)
        ids = member_ids(); meta["member_ids"] = ids
        warm_end = time.monotonic() + WARMUP_S
        while time.monotonic() < warm_end:
            if not ac_power_online(): raise KeyboardInterrupt("power")
            time.sleep(0.5)
        ok = set_loss(sched[0][1]); t0 = time.time()
        r = run(["docker", "exec", "n1", "date", "+%s.%N"]); host_mid = time.time()
        offset = float(r.stdout.strip()) - host_mid if r.returncode == 0 and r.stdout.strip() else 0.0
        if r.returncode: log_error("could not read container clock; assuming offset 0")
        t0_vm = t0 + offset
        meta.update({"t0_host": t0, "clock_offset_s": offset, "leader_at_t0": leader_now()[0], "t0_minus_clock_t_ref_s": round(t0 - t_ref, 3)})
        pw.writerow([0, sched[0][1], 0, 0.0, ok]); pf.flush()
        next_step = 1; k = 0; next_sample = 0.0; ev_done = 0; sampler = None
        while True:
            if not ac_power_online():
                log_error(f"PowerLineStatus left Online at t={time.time() - t0:.1f}s; aborting.")
                print("PowerLineStatus left Online; aborting.", flush=True); meta["aborted"] = "power"; rc = 2; break
            now = time.time() - t0
            if next_step < len(sched) and now >= sched[next_step][0]:
                ok = set_loss(sched[next_step][1])
                pw.writerow([next_step, sched[next_step][1], sched[next_step][0], round(time.time() - t0, 3), ok]); pf.flush()
                if not ok: log_error(f"step {next_step}: tc qdisc change failed on at least one node")
                next_step += 1
            if now >= next_sample and (sampler is None or not sampler.is_alive()):
                sampler = threading.Thread(target=sample, args=(now, sw, sf), daemon=True); sampler.start()
                next_sample += 5
            if now >= k:
                leader, term = leader_now(); loss = [p_ for st, p_ in sched if st <= now][-1]
                with lock:
                    h_to = dict(state[leader]["h_to"]) if leader else {}; sent = state[leader]["sent"] if leader else ""
                    s = {n: dict(state[n]) for n in names}
                h_by_name = {ids.get(i, i): v for i, v in h_to.items()}
                w.writerow([k, loss, leader, term, sent] + [h_by_name.get(n, "") for n in names]
                           + [s[n]["p"] if s[n]["p"] is not None else "" for n in names]
                           + [s[n]["hb_self"] if s[n]["hb_self"] is not None else "" for n in names]
                           + [s[n]["rt"] if s[n]["rt"] is not None else "" for n in names]); f.flush()
                if k % 30 == 0: print(f"{method}/{sched_name} t={k}s loss={loss}% leader={leader} term={term} h={h_by_name}", flush=True)
                k += 1
            with lock: new = events[ev_done:]; ev_done = len(events)
            for (t, n, e, tm) in new: ew.writerow([round(t - t0_vm, 3), n, e, tm])
            if new: ef.flush()
            if now >= total: break
            time.sleep(0.05)
        if sampler is not None: sampler.join(15)
        sample(time.time() - t0, sw, sf)            # closing sample at the end of the last step
        time.sleep(1)
        with lock: new = events[ev_done:]
        for (t, n, e, tm) in new: ew.writerow([round(t - t0_vm, 3), n, e, tm])
        ef.flush()
    except KeyboardInterrupt as e:
        meta["aborted"] = "power" if str(e) == "power" else "interrupted"; rc = 2; log_error(f"aborted: {meta['aborted']}")
    except Exception as e:
        meta["aborted"] = f"error: {e}"; rc = 1; log_error(f"error: {e!r}"); print(f"error: {e}", flush=True)
    finally:   # meta first, cluster down always: a power event can make later process starts fail
        for p in procs: p.kill()
        clock_stop.set(); clock_th.join(15)
        meta["finished_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with open(base + ".meta.json", "w", encoding="utf-8") as mf: json.dump(meta, mf, indent=1)
        f.close(); sf.close(); ef.close(); pf.close()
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
