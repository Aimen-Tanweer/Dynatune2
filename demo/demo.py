#!/usr/bin/env python3
# Live Raft vs Dynatune failover demo for the PDC class. See demo/README.md; normally run through demo/demo.sh.
# usage: python demo/demo.py <check|up|open|down|status|stats|terminal|compare|serve> [options]
#
# Same setup as the experiments: image dynatune:local, the etcd flags of harness/cluster.sh (debug logging),
# --cpus 0.7 -m 1g per node, netem delay 50 ms on every node's egress (100 ms RTT). Same timing as
# harness/failover.py: t0 = Windows host time just before `docker pause <leader>`; detection = earliest
# "is starting a new election" in a follower's log; out of service (OTS) = earliest "became leader at term" in a
# follower's log; both read back with `docker logs --since t0` after a 6 s observation window, so the final numbers
# come from log timestamps (container clock), never from the page. Clock check as harness/plot_fig8.py (revised gate,
# deviation 20): a pdc-demo-clock container logs VM clock - Windows clock every 2.5 s, and a trial is invalid if a
# backward step > 0.4 s (samples whose docker exec took <= 0.6 s) overlaps 3 s before the pause .. end of the window.
# Trials on battery are invalid, as the experiments abort off AC power.
# Only containers and networks labelled pdc-demo=1 are ever created, changed or removed.
import argparse, collections, csv, ctypes, datetime, gzip, json, os, re, statistics, subprocess, sys, threading, time, math, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "runs"); PIDFILE = os.path.join(RUNS, "server.pid"); CURRENT = os.path.join(RUNS, "current.txt")
IMAGE = "dynatune:local"; LABEL_KV = "pdc-demo=1"
HOST, PORT = "127.0.0.1", int(os.environ.get("DEMO_PORT", "8765"))
ET_MS, HB_MS, ONEWAY_MS = 1000, 100, 50
OBS_S, PRE_S, POST_S = 6.0, 3.0, 8.0          # failover.py: 6 s paused, 3 s before, 8 s after
MAX_BACK, MAX_EXEC = 0.4, 0.6                 # clock gate (plot_fig8.py, deviation 20)
EXPECTED_SHA = {"etcd": "79e3f7b70c98c9a5b8086e609cb3f2309e09bc556c1a01f9d7434459e77b6451",
                "etcd-raft": "402a48160c03824bed67f4ffcaff82e0ad30acb64b4d266ab5b11b37adeb8fc4",
                "etcdctl": "b40056a1c4ee6046487cd4ce00074d129a78897c2046ec5c18c882d1268ebf04"}
DT_FLAGS = ("--listen-peer-udp-url 0.0.0.0:2381 --max-election-metrics-capacity 100 --min-election-metrics-capacity 10 "
            "--election-safety-factor 2 --heartbeat-reachability-goal 0.999")          # harness/cluster.sh, dynatune mode
CLUSTERS = {
    "raft": {"label": "Raft", "prefix": "raft-n", "net": "pdc-demo-raft", "subnet": "172.31.10.0/24", "ip": "172.31.10.1{}",
             "bin": "etcd-raft", "extra": "", "token": "pdc-demo-raft"},
    "dyna": {"label": "Dynatune", "prefix": "dyna-n", "net": "pdc-demo-dyna", "subnet": "172.31.20.0/24", "ip": "172.31.20.1{}",
             "bin": "etcd", "extra": DT_FLAGS, "token": "pdc-demo-dyna"},
}
N = 5; CLOCK_NAME = "pdc-demo-clock"; PROBE_NAME = "pdc-demo-probe"
REFERENCE = {"raft": {"detection_ms": 1193, "ots_ms": 1654}, "dyna": {"detection_ms": 310, "ots_ms": 1341}}   # results/fig4, 1000 trials
NOWIN = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW: no console flashes for docker.exe

def names(key): return [f"{CLUSTERS[key]['prefix']}{i}" for i in range(1, N + 1)]
def ip(key, i): return CLUSTERS[key]["ip"].format(i)
def all_names(keys=("raft", "dyna")): return [n for k in keys for n in names(k)]
def short(cname): return "n" + cname[-1]
def run(args, timeout=60):
    try: return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=NOWIN)
    except subprocess.TimeoutExpired: return subprocess.CompletedProcess(args, 124, "", f"timeout after {timeout}s")
def docker(*args, timeout=60): return run(["docker", *args], timeout=timeout)
def ts(s): return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
def utc(t=None): return datetime.datetime.fromtimestamp(time.time() if t is None else t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"

class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
def ac_power_online():
    if sys.platform != "win32": return True
    s = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)): return True
    return s.ACLineStatus == 1

# ---------------------------------------------------------------- cluster lifecycle
def labelled(kind, name):
    r = docker(kind, "inspect", "-f", "{{index .Config.Labels \"pdc-demo\"}}" if kind == "container" else "{{index .Labels \"pdc-demo\"}}", name)
    return None if r.returncode else r.stdout.strip() == "1"     # None = does not exist

def subnets_in_use(exclude=()):
    out = []
    r = docker("network", "ls", "-q")
    for nid in r.stdout.split():
        x = docker("network", "inspect", "-f", "{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}", nid).stdout.split()
        if x and x[0] not in exclude: out += [(x[0], s) for s in x[1:]]
    return out

def overlaps(a, b):
    import ipaddress
    try: return ipaddress.ip_network(a, strict=False).overlaps(ipaddress.ip_network(b, strict=False))
    except ValueError: return False

def preflight(keys):
    """Problems that would make `up` touch something that is not ours. Empty list = safe."""
    probs = []
    for n in all_names(keys) + [CLOCK_NAME]:
        if labelled("container", n) is False: probs.append(f"a container named {n} exists and is not the demo's; rename or remove it yourself")
    ours = [CLUSTERS[k]["net"] for k in keys]
    for k in keys:
        c = CLUSTERS[k]
        if labelled("network", c["net"]) is False: probs.append(f"a network named {c['net']} exists and is not the demo's")
        for nm, s in subnets_in_use(exclude=ours):
            if overlaps(s, c["subnet"]): probs.append(f"subnet {c['subnet']} overlaps network {nm} ({s})")
    return probs

def node_cmd(key, i):
    c = CLUSTERS[key]; me = ip(key, i)
    ic = ",".join(f"n{j}=http://{ip(key, j)}:2380" for j in range(1, N + 1))
    return (f"tc qdisc replace dev eth0 root netem delay {ONEWAY_MS}ms || exit 99; exec {c['bin']} --name n{i} --data-dir /tmp/d "
            f"--listen-peer-urls http://0.0.0.0:2380 --listen-client-urls http://0.0.0.0:2379 --advertise-client-urls http://{me}:2379 "
            f"--initial-advertise-peer-urls http://{me}:2380 --initial-cluster {ic} --initial-cluster-state new "
            f"--initial-cluster-token {c['token']} --election-timeout {ET_MS} --heartbeat-interval {HB_MS} {c['extra']} --log-level debug")

def create_cluster(key):
    c = CLUSTERS[key]
    if labelled("network", c["net"]) is None:
        r = docker("network", "create", "--label", LABEL_KV, "--subnet", c["subnet"], c["net"])
        if r.returncode: raise RuntimeError(f"network create {c['net']}: {r.stderr.strip()}")
    for i, n in enumerate(names(key), 1):
        if labelled("container", n): docker("rm", "-f", n)
        r = docker("run", "-d", "--name", n, "--label", LABEL_KV, "--net", c["net"], "--ip", ip(key, i), "--cap-add", "NET_ADMIN",
                   "--cpus", "0.7", "-m", "1g", "--log-opt", "max-size=200m", "--log-opt", "max-file=2", IMAGE, "bash", "-c", node_cmd(key, i))
        if r.returncode: raise RuntimeError(f"docker run {n}: {r.stderr.strip()}")

def remove_cluster(key):
    for n in names(key):
        if labelled("container", n): docker("rm", "-f", n)
    net = CLUSTERS[key]["net"]
    if labelled("network", net): docker("network", "rm", net)

def set_running(key, on):
    """docker start / docker stop all nodes of one cluster in parallel (data directories are kept)."""
    def one(n):
        if on: docker("start", n)
        else:
            if docker("inspect", "-f", "{{.State.Paused}}", n).stdout.strip() == "true": docker("unpause", n)
            docker("stop", "-t", "5", n)
    th = [threading.Thread(target=one, args=(n,)) for n in names(key)]
    for t in th: t.start()
    for t in th: t.join()

def endpoint_status(key, exec_node=None, timeout_s=1.5):
    """etcdctl endpoint status from inside one node, as failover.py's leader(). -> dict"""
    if exec_node is None: exec_node = names(key)[0]
    eps = ",".join(f"http://{ip(key, i)}:2379" for i in range(1, N + 1))
    r = docker("exec", exec_node, "etcdctl", f"--command-timeout={int(timeout_s * 1000)}ms", "--endpoints", eps, "endpoint", "status", "-w", "json", timeout=15)
    res = {"t": time.time(), "responders": [], "leader": None, "agree": False, "term": None, "via": exec_node}
    try: rows = json.loads(r.stdout) if r.stdout.strip() else []
    except json.JSONDecodeError: rows = []
    leaders, terms = set(), set()
    for e in rows:
        try:
            nm = "n" + e["Endpoint"].rsplit(":", 1)[0][-1]; st = e["Status"]
            res["responders"].append(nm); leaders.add(st["leader"]); terms.add(st.get("raft_term") or st["header"].get("raft_term"))
            if st["header"]["member_id"] == st["leader"]: res["leader"] = nm
        except (KeyError, TypeError, IndexError): continue
    res["agree"] = len(leaders) == 1 and res["leader"] is not None
    res["term"] = terms.pop() if len(terms) == 1 else None
    return res

def wait_leader(key, timeout=90):
    t_end = time.time() + timeout
    while time.time() < t_end:
        s = endpoint_status(key)
        if s["agree"] and len(s["responders"]) == N: return s
        time.sleep(0.5)
    return None

# ---------------------------------------------------------------- log followers (live state)
ROLE_RE = re.compile(r"became (follower|pre-candidate|candidate|leader) at term (\d+)")
TS_RE = re.compile(r'"ts":"([^"]+)"')
CUR_RT_RE = re.compile(r"Current randomizedElectionTimeout: (\d+)")
OPT_RE = re.compile(r"Optimized election timeout to (\d+) ms")
class NodeLog:
    """Follows `docker logs -f` of one node and keeps its role, term, randomizedElectionTimeout and role/election events."""
    def __init__(self, cname, is_running=lambda: True):
        self.cname = cname; self.role = ""; self.term = 0; self.role_ts = 0.0; self.rt = None; self.opt_ms = None; self.opt_ts = 0.0
        self.events = collections.deque(maxlen=50000); self.lines = 0; self.last_ts = None; self.stop = False; self.proc = None
        self.lock = threading.Lock(); self.is_running = is_running; self.last_ev = 0.0
    def start(self): threading.Thread(target=self.loop, daemon=True).start(); return self
    def loop(self):
        while not self.stop:
            if not self.is_running(): time.sleep(1.0); continue        # stopped container: nothing new to follow
            args = ["docker", "logs", "-f"] + (["--since", self.last_ts] if self.last_ts else []) + [self.cname]
            try:
                self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                             errors="replace", bufsize=1, creationflags=NOWIN)
                for line in self.proc.stdout:
                    self.parse(line)
                    if self.stop: break
                self.proc.wait()
            except Exception: pass
            if not self.stop: time.sleep(1.0)
    def parse(self, line):
        self.lines += 1
        if "Past election timeout" in line:          # logged every tick by the Dynatune binary; cheapest parse first
            i = line.find("randomizedElectionTimeout=")
            if i > 0:
                j = line.find(")", i)
                try: self.rt = int(line[i + 26:j])
                except ValueError: pass
            return
        if "became " in line:
            m = ROLE_RE.search(line); t = TS_RE.search(line)
            if m and t:
                tt = ts(t.group(1))
                if tt < self.last_ev: return                    # replayed after a follow restart
                with self.lock:
                    self.role, self.term, self.role_ts = m.group(1), int(m.group(2)), tt
                    if not self.events or self.events[-1] != (tt, m.group(1), int(m.group(2))): self.events.append((tt, m.group(1), int(m.group(2))))
                    self.last_ts = t.group(1); self.last_ev = tt
            return
        if "is starting a new election" in line:
            t = TS_RE.search(line)
            if t:
                tt = ts(t.group(1))
                if tt <= self.last_ev and any(e[0] == tt and e[1] == "election" for e in list(self.events)[-20:]): return
                with self.lock: self.events.append((tt, "election", self.term)); self.last_ts = t.group(1); self.last_ev = max(self.last_ev, tt)
            return
        if "Optimized election timeout to" in line:
            m = OPT_RE.search(line); t = TS_RE.search(line)
            if m and t: self.opt_ms, self.opt_ts, self.last_ts = int(m.group(1)), ts(t.group(1)), t.group(1)
            return
        if "Current randomizedElectionTimeout:" in line:
            m = CUR_RT_RE.search(line)
            if m: self.rt = int(m.group(1))
    def first_after(self, kind, t0):
        with self.lock:
            for e in self.events:
                if e[0] >= t0 and e[1] == kind: return e[0]
        return None
    def close(self):
        self.stop = True
        try: self.proc and self.proc.kill()
        except Exception: pass

def events_since(cname, since):
    """harness/failover.py events(): earliest election start and earliest new leader in one node's log since t0."""
    r = docker("logs", "--since", f"{since:.3f}", cname, timeout=60)
    det = lead = None
    for line in (r.stdout + "\n" + r.stderr).splitlines():
        if not line.startswith("{"): continue
        if "is starting a new election" not in line and "became leader at term" not in line: continue
        try: j = json.loads(line)
        except Exception: continue
        m, t = j.get("msg", ""), ts(j["ts"])
        if "is starting a new election" in m and (det is None or t < det): det = t
        if "became leader at term" in m and (lead is None or t < lead): lead = t
    return det, lead

# ---------------------------------------------------------------- clock log (as geo_failover.py / loss_sweep.py)
class ClockLog:
    def __init__(self, path):
        self.path = path; self.samples = []; self.stop = threading.Event(); self.lock = threading.Lock()
    def start(self): threading.Thread(target=self.loop, daemon=True).start(); return self
    def loop(self):
        if labelled("container", CLOCK_NAME) is None:
            docker("run", "-d", "--rm", "--label", LABEL_KV, "--name", CLOCK_NAME, "--network", "none", "--entrypoint", "sleep", IMAGE, "86400")
        new = not os.path.exists(self.path)
        with open(self.path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new: w.writerow(["host_unix_s", "offset_vm_minus_host_s", "exec_rtt_s"])
            while not self.stop.is_set():
                h0 = time.time(); r = docker("exec", CLOCK_NAME, "date", "+%s.%N", timeout=20); h1 = time.time()
                try:
                    s = ((h0 + h1) / 2, float(r.stdout) - (h0 + h1) / 2, h1 - h0)
                    with self.lock: self.samples.append(s)
                    w.writerow([round(s[0], 3), round(s[1], 4), round(s[2], 3)]); f.flush()
                except ValueError:
                    if labelled("container", CLOCK_NAME) is None:
                        docker("run", "-d", "--rm", "--label", LABEL_KV, "--name", CLOCK_NAME, "--network", "none", "--entrypoint", "sleep", IMAGE, "86400")
                self.stop.wait(2.5)
    def kept(self):
        with self.lock: return [s for s in self.samples if s[2] <= MAX_EXEC]
    def steps(self):
        k = self.kept(); return [(a[0], b[0], b[1] - a[1]) for a, b in zip(k, k[1:]) if b[1] - a[1] < -MAX_BACK]
    def covered_after(self, t): return any(s[0] > t for s in self.kept())
    def offset_near(self, t):
        k = self.kept(); return min(k, key=lambda s: abs(s[0] - t))[1] if k else None

# ---------------------------------------------------------------- the demo controller
TRIAL_FIELDS = ["trial", "side", "method", "old_leader", "new_leader", "detection_ms", "ots_ms", "status", "t0_host", "t0_utc",
                "pause_cli_ms", "pause_skew_ms", "clock_offset_s", "ac_power", "mode"]
class Demo:
    def __init__(self, keys, run_dir, mode):
        self.keys = list(keys); self.run_dir = run_dir; self.mode = mode
        self.inspect = {}; self.health = {k: None for k in self.keys}
        self.logs = {k: {short(n): NodeLog(n, lambda n=n: self.inspect.get(n, {}).get("status") in ("running", "paused")) for n in names(k)} for k in self.keys}
        self.phase = "starting"; self.trial = None; self.trials = []; self.message = ""; self.kv = {}; self.last_side = {}
        self.lock = threading.RLock(); self.stop = threading.Event(); self.t_unpause = None
        # one-at-a-time (default): only the active cluster runs; the other is stopped (data kept) until its turn
        self.turns = mode == "one-at-a-time" and len(self.keys) > 1
        self.active = self.keys[0] if self.turns else None
        self.clock = ClockLog(os.path.join(run_dir, "clock.csv"))
        self.csv_path = os.path.join(run_dir, "trials.csv"); self.load_trials()
        os.makedirs(os.path.join(run_dir, "trial_logs"), exist_ok=True)
    def load_trials(self):
        if os.path.exists(self.csv_path):
            with open(self.csv_path, newline="", encoding="utf-8") as f: self.trials = list(csv.DictReader(f))
    def start(self):
        if self.turns:      # resume the turn of whichever cluster is running; stop the other
            running = {k: any(docker("inspect", "-f", "{{.State.Running}}", n).stdout.strip() == "true" for n in names(k)) for k in self.keys}
            self.active = next((k for k in self.keys if running[k]), self.keys[0])
            other = [k for k in self.keys if k != self.active][0]
            if running[other]: set_running(other, False)
            if not all(docker("inspect", "-f", "{{.State.Running}}", n).stdout.strip() == "true" for n in names(self.active)): set_running(self.active, True)
        for k in self.keys:
            for nl in self.logs[k].values(): nl.start()
        self.clock.start()
        threading.Thread(target=self.inspect_loop, daemon=True).start()
        threading.Thread(target=self.health_loop, daemon=True).start()
        self.phase = "starting" if self.turns else "idle"
        if self.turns: self.message = f"{CLUSTERS[self.active]['label']}'s turn; the other cluster is stopped so it cannot slow this one down"
        return self
    def measure_keys(self): return [self.active] if self.turns else self.keys
    def other(self): return [k for k in self.keys if k != self.active][0]
    def switch(self):
        """one-at-a-time: stop the cluster that just finished its turn, start the other one"""
        old, new = self.active, self.other()
        with self.lock: self.message = f"switching: stopping {CLUSTERS[old]['label']}, starting {CLUSTERS[new]['label']}"
        set_running(old, False)
        with self.lock: self.active = new; self.t_unpause = None
        set_running(new, True)
        with self.lock: self.phase = "starting"; self.message = f"{CLUSTERS[new]['label']}'s turn: waiting for a leader and (Dynatune) adapted timeouts"
    def close(self):
        self.stop.set(); self.clock.stop.set()
        for k in self.keys:
            for nl in self.logs[k].values(): nl.close()
    # -- pollers
    def inspect_loop(self):
        while not self.stop.is_set():
            r = docker("inspect", "-f", "{{.Name}}|{{.State.Status}}|{{.State.Paused}}", *all_names(self.keys), timeout=20)
            d = {}
            for line in r.stdout.splitlines():
                p = line.strip().lstrip("/").split("|")
                if len(p) == 3: d[p[0]] = {"status": p[1], "paused": p[2] == "true"}
            with self.lock: self.inspect = d
            self.stop.wait(1.0)
    def exec_node(self, key):
        lead = self.log_leader(key)
        ok = [n for n in names(key) if self.inspect.get(n, {}).get("status") == "running" and not self.inspect.get(n, {}).get("paused")]
        pref = [n for n in ok if short(n) != lead]
        return (pref or ok or [None])[0]
    def health_loop(self):
        while not self.stop.is_set():
            if self.phase not in ("measuring", "switching"):
                for k in self.measure_keys():
                    n = self.exec_node(k)
                    if n is None: self.health[k] = {"t": time.time(), "responders": [], "leader": None, "agree": False, "term": None, "via": None}; continue
                    self.health[k] = endpoint_status(k, n)
            self.stop.wait(2.0)
    # -- derived state
    def log_leader(self, key):
        nodes = self.logs[key]; mt = max(nl.term for nl in nodes.values())
        ls = [s for s, nl in nodes.items() if nl.role == "leader" and nl.term == mt]
        return ls[0] if ls else None
    def ready(self, key):
        """(ok, reasons): every check the fail button waits for."""
        reasons = []; now = time.time()
        st = [self.inspect.get(n, {}) for n in names(key)]
        running = sum(1 for s in st if s.get("status") == "running" and not s.get("paused"))
        if running < N: reasons.append(f"{running}/5 nodes running")
        h = self.health.get(key)
        if not h or now - h["t"] > 6: reasons.append("waiting for status check")
        elif len(h["responders"]) < N or not h["agree"]: reasons.append(f"{len(h['responders'])}/5 nodes answer" + ("" if h["agree"] else ", no agreed leader"))
        L = self.log_leader(key); nodes = self.logs[key]
        if L is None: reasons.append("no leader in logs")
        else:
            if h and h.get("leader") and h["leader"] != L: reasons.append("status and logs disagree on leader")
            if now - nodes[L].role_ts < PRE_S: reasons.append("leader elected < 3 s ago")
            fol = [s for s in nodes if s != L]
            notf = [s for s in fol if nodes[s].role != "follower" or nodes[s].term != nodes[L].term]
            if notf: reasons.append("not yet follower: " + ", ".join(notf))
            if key == "dyna":
                since = {s: max(nodes[L].role_ts, nodes[s].role_ts) for s in fol}
                adapted = [s for s in fol if nodes[s].opt_ts > since[s]]
                if len(adapted) < len(fol): reasons.append(f"timeout adapting: {len(adapted)}/{len(fol)} followers")
        if self.t_unpause and now - self.t_unpause < POST_S: reasons.append(f"settling {POST_S - (now - self.t_unpause):.0f} s after recover")
        return (not reasons), reasons
    def live_side(self, key, side):
        """Live detection / new leader from the log stream (shown until the final read-back)."""
        t0 = side["t0"]; det = lead = None; new = None
        for s, nl in self.logs[key].items():
            if s == side["old_leader"]: continue
            d = nl.first_after("election", t0); l = nl.first_after("leader", t0)
            if d and (det is None or d < det): det = d
            if l and (lead is None or l < lead): lead, new = l, s
        return det, lead, new
    # -- actions
    def fail(self):
        with self.lock:
            if self.phase != "idle": return {"ok": False, "error": f"busy ({self.phase})"}
            mk = self.measure_keys()
            not_ready = {k: self.ready(k)[1] for k in mk if not self.ready(k)[0]}
            if not_ready: return {"ok": False, "error": "not ready: " + "; ".join(f"{CLUSTERS[k]['label']}: {', '.join(v)}" for k, v in not_ready.items())}
            leaders = {k: self.log_leader(k) for k in mk}
            self.phase = "measuring"; prev_side = dict(self.last_side)
            n_pending = max(sum(1 for r in self.trials if r["side"] == k) for k in mk) + 1
            for k in mk:     # the page shows "pausing..." from the click on, not the previous result
                self.last_side[k] = (n_pending, {"old_leader": leaders[k], "cname": CLUSTERS[k]["prefix"] + leaders[k][-1], "t0": None,
                                                 "status": "pausing", "det_ms": None, "ots_ms": None, "new_leader": None, "final": False})
            if self.trial is None: self.trial = {"n": n_pending, "sides": {}, "skew_ms": 0, "pending": True}
        fresh = {}
        th = [threading.Thread(target=lambda k=k: fresh.__setitem__(k, endpoint_status(k, self.exec_node(k)))) for k in mk]
        for t in th: t.start()
        for t in th: t.join()
        for k in mk:
            if fresh[k]["leader"] != leaders[k] or not fresh[k]["agree"]:
                with self.lock:
                    self.phase = "idle"; self.last_side = prev_side
                    if self.trial and self.trial.get("pending"): self.trial = None
                return {"ok": False, "error": f"{CLUSTERS[k]['label']}: leader changed just before the failure, try again"}
        sides = {k: {"key": k, "old_leader": leaders[k], "cname": CLUSTERS[k]["prefix"] + leaders[k][-1], "t0": None,
                     "status": "measuring", "det_ms": None, "ots_ms": None, "new_leader": None, "final": False} for k in mk}
        ac0 = ac_power_online(); bar = threading.Barrier(len(mk))
        def pause(s):
            bar.wait(); s["t0"] = time.time(); r = docker("pause", s["cname"]); s["t_paused"] = time.time()
            s["pause_cli_ms"] = round((s["t_paused"] - s["t0"]) * 1000); s["pause_rc"] = r.returncode; s["pause_err"] = r.stderr.strip()
        th = [threading.Thread(target=pause, args=(s,)) for s in sides.values()]
        for t in th: t.start()
        for t in th: t.join()
        t0s = [s["t0"] for s in sides.values()]
        skew = round((max(t0s) - min(t0s)) * 1000, 1)
        with self.lock:
            n = max(sum(1 for r in self.trials if r["side"] == k) for k in mk) + 1     # trial n pairs Raft's n-th and Dynatune's n-th failure
            self.trial = {"n": n, "sides": sides, "skew_ms": skew, "ac0": ac0, "t_start": min(t0s)}
            for k, s in sides.items(): self.last_side[k] = (n, s)
            self.message = f"leaders paused: " + ", ".join(f"{CLUSTERS[k]['label']} {s['cname']}" for k, s in sides.items())
        threading.Thread(target=self.finalize, args=(self.trial,), daemon=True).start()
        return {"ok": True}
    def finalize(self, trial):
        sides = trial["sides"]; t_obs = max(s["t0"] for s in sides.values()) + OBS_S
        ac_ok = trial["ac0"]
        while time.time() < t_obs:
            ac_ok &= ac_power_online(); time.sleep(0.2)
        for k, s in sides.items():
            if s.get("pause_rc"):
                s["status"] = "failed: docker pause error " + s.get("pause_err", "")[:80]; continue
            res = {}
            fol = [n for n in names(k) if short(n) != s["old_leader"]]
            th = [threading.Thread(target=lambda n=n: res.__setitem__(n, events_since(n, s["t0"]))) for n in fol]
            for t in th: t.start()
            for t in th: t.join()
            dets = [d for d, _ in res.values() if d]; leads = [(l, short(n)) for n, (_, l) in res.items() if l]
            if dets and leads:
                s["det_ms"] = round((min(dets) - s["t0"]) * 1000); lt, ln = min(leads)
                s["ots_ms"] = round((lt - s["t0"]) * 1000); s["new_leader"] = ln; s["status"] = "ok"
            elif dets: s["det_ms"] = round((min(dets) - s["t0"]) * 1000); s["status"] = "failed: no new leader within 6 s"
            else: s["status"] = "failed: no election seen within 6 s"
            s["final"] = True
        with self.lock: self.phase = "result"; self.message = "final numbers read back from the node logs; checking the clock log"
        # clock gate needs a kept clock sample after the window (slow docker exec samples are skipped, so this can take a while)
        deadline = time.time() + 60
        while not self.clock.covered_after(t_obs) and time.time() < deadline: time.sleep(0.5)
        steps = self.clock.steps(); covered = self.clock.covered_after(t_obs)
        for k, s in sides.items():
            s["clock_offset_s"] = self.clock.offset_near(s["t0"])
            if s["status"] != "ok": continue
            bad = [st for st in steps if st[1] >= s["t0"] - PRE_S and st[0] <= t_obs]
            if not ac_ok: s["status"] = "invalid: not on AC power"
            elif not covered: s["status"] = "invalid: no clock sample after the trial"
            elif bad: s["status"] = f"invalid: clock step {min(b[2] for b in bad):.3f} s"
        rows = []
        for k, s in sides.items():
            rows.append({"trial": trial["n"], "side": k, "method": CLUSTERS[k]["label"], "old_leader": s["old_leader"], "new_leader": s["new_leader"] or "",
                         "detection_ms": "" if s["det_ms"] is None else s["det_ms"], "ots_ms": "" if s["ots_ms"] is None else s["ots_ms"],
                         "status": s["status"], "t0_host": round(s["t0"], 3), "t0_utc": utc(s["t0"]), "pause_cli_ms": s.get("pause_cli_ms", ""),
                         "pause_skew_ms": trial["skew_ms"], "clock_offset_s": "" if s.get("clock_offset_s") is None else round(s["clock_offset_s"], 4),
                         "ac_power": ac_ok, "mode": self.mode})
        new = not os.path.exists(self.csv_path)
        with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=TRIAL_FIELDS)
            if new: w.writeheader()
            w.writerows(rows)
        with self.lock:
            self.trials += [{k: str(v) for k, v in r.items()} for r in rows]; trial["done"] = True
            self.message = "trial " + str(trial["n"]) + " done - press Recover"
        self.save_excerpts(trial)
    def save_excerpts(self, trial):
        t0 = trial["t_start"]
        for k in trial["sides"]:
            for n in names(k):
                r = docker("logs", "--since", f"{t0 - PRE_S:.3f}", "--until", f"{t0 + OBS_S + 2:.3f}", n, timeout=60)
                with gzip.open(os.path.join(self.run_dir, "trial_logs", f"trial{trial['n']:03d}-{n}.log.gz"), "at", encoding="utf-8") as g:
                    g.write(r.stdout); g.write(r.stderr)
    def recover(self):
        with self.lock:
            paused = [n for n in all_names(self.keys) if self.inspect.get(n, {}).get("paused")]
            if self.phase == "measuring": return {"ok": False, "error": "still measuring, wait for the result"}
            if self.phase != "result" and not paused: return {"ok": False, "error": "nothing to recover"}
            self.phase = "recovering"
        targets = [s["cname"] for s in self.trial["sides"].values()] if self.trial and not self.trial.get("recovered") else []
        targets = sorted(set(targets) | set(paused))
        th = [threading.Thread(target=docker, args=("unpause", n)) for n in targets]
        for t in th: t.start()
        for t in th: t.join()
        with self.lock:
            self.t_unpause = time.time()
            if self.trial: self.trial["recovered"] = True
            self.message = "old leaders unpaused: " + ", ".join(targets)
        return {"ok": True}
    def tick(self):
        """phase transitions that depend on polled state"""
        with self.lock:
            mk = self.measure_keys()
            if self.phase == "recovering" and all(self.ready(k)[0] for k in mk):
                if self.turns:
                    self.phase = "switching"; threading.Thread(target=self.switch, daemon=True).start()
                else: self.phase = "idle"; self.message = "both clusters healthy - ready"
            elif self.phase == "starting" and all(self.ready(k)[0] for k in mk):
                self.phase = "idle"; self.message = f"{CLUSTERS[mk[0]]['label']} healthy - ready" + (" (the other cluster is stopped)" if self.turns else "")
    def kv_write(self):
        out = {}
        def one(k):
            n = self.exec_node(k)
            if n is None: out[k] = {"ok": False, "text": "cluster stopped (not its turn)" if self.turns else "no running node", "via": "-"}; return
            eps = ",".join(f"http://{ip(k, i)}:2379" for i in range(1, N + 1))
            r = docker("exec", n, "etcdctl", "--command-timeout=3s", "--endpoints", eps, "put", "course", "PDC", timeout=20)
            out[k] = {"ok": r.returncode == 0 and "OK" in r.stdout, "text": (r.stdout.strip() or r.stderr.strip())[:120], "via": short(n), "t": utc()}
        th = [threading.Thread(target=one, args=(k,)) for k in self.measure_keys()]     # one-at-a-time: the running cluster only
        for t in th: t.start()
        for t in th: t.join()
        with self.lock: self.kv.setdefault("write", {}).update(out)
        return {"ok": all(v["ok"] for v in out.values()), "result": out}
    def kv_read(self):
        out = {k: {} for k in self.measure_keys()}
        def one(k, n):
            st = self.inspect.get(n, {})
            if st.get("paused"): out[k][short(n)] = "(paused)"; return
            if st.get("status") != "running": out[k][short(n)] = "(stopped)"; return
            r = docker("exec", n, "etcdctl", "--command-timeout=3s", "--endpoints", "http://127.0.0.1:2379", "get", "course", "--print-value-only", timeout=20)
            out[k][short(n)] = r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else ("(not set)" if r.returncode == 0 else "(error)")
        th = [threading.Thread(target=one, args=(k, n)) for k in out for n in names(k)]
        for t in th: t.start()
        for t in th: t.join()
        with self.lock:
            for k, v in out.items(): self.kv.setdefault("read", {})[k] = {"t": utc(), "values": dict(sorted(v.items()))}
        return {"ok": True, "result": out}
    # -- state for the page
    def averages(self):
        out = {}
        for k in self.keys:
            ok = [r for r in self.trials if r["side"] == k and r["status"] == "ok"]
            out[k] = {"valid": len(ok), "total": sum(1 for r in self.trials if r["side"] == k),
                      "detection_ms": round(statistics.mean(float(r["detection_ms"]) for r in ok)) if ok else None,
                      "ots_ms": round(statistics.mean(float(r["ots_ms"]) for r in ok)) if ok else None}
        return out
    def snapshot(self):
        self.tick(); now = time.time()
        with self.lock:
            cl = {}
            for k in self.keys:
                nodes = []; L = self.log_leader(k)
                for i, n in enumerate(names(k), 1):
                    nl = self.logs[k][short(n)]; st = self.inspect.get(n, {})
                    nodes.append({"name": short(n), "container": n, "ip": ip(k, i), "status": st.get("status", "missing"), "paused": bool(st.get("paused")),
                                  "role": nl.role, "term": nl.term, "rt": nl.rt if k == "dyna" else None, "opt_ms": nl.opt_ms if k == "dyna" else None,
                                  "is_log_leader": short(n) == L})
                ok, reasons = self.ready(k)
                stopped = all(x["status"] in ("exited", "created", "missing") for x in nodes)
                fol_rt = [x["rt"] for x in nodes if x["rt"] is not None and not x["is_log_leader"] and not x["paused"] and x["status"] == "running"]
                cl[k] = {"label": CLUSTERS[k]["label"], "nodes": nodes, "leader": L, "health": self.health.get(k), "ready": ok, "reasons": reasons,
                         "stopped": stopped, "active": (k == self.active) if self.turns else True,
                         "timeout": ({"kind": "configured", "text": f"configured {ET_MS} ms, randomized in [{ET_MS}, {2 * ET_MS}) ms (binary does not expose it)"}
                                     if k == "raft" else {"kind": "logged", "min_follower_ms": min(fol_rt) if fol_rt else None,
                                                          "followers_ms": sorted(fol_rt)})}
            tr = None
            if self.trial:
                tr = {"n": self.trial["n"], "skew_ms": self.trial["skew_ms"], "done": bool(self.trial.get("done")), "sides": {}}
                for k, (n_, s) in self.last_side.items():     # latest failure of each cluster (one-at-a-time: from its last turn)
                    d = {x: s.get(x) for x in ("old_leader", "cname", "t0", "status", "det_ms", "ots_ms", "new_leader", "final", "pause_cli_ms")}
                    d["n"] = n_
                    if not s["final"] and s["t0"]:
                        det, lead, new = self.live_side(k, s)
                        d["live_det_ms"] = round((det - s["t0"]) * 1000) if det else None
                        d["live_ots_ms"] = round((lead - s["t0"]) * 1000) if lead else None
                        d["live_new_leader"] = new
                    tr["sides"][k] = d
            steps = [s for s in self.clock.steps() if s[1] > now - 600]
            k_ = self.clock.kept()
            return {"now": now, "phase": self.phase, "mode": self.mode, "turns": self.turns, "active": self.active,
                    "measure": self.measure_keys(), "message": self.message, "clusters": cl, "trial": tr,
                    "trials": self.trials, "averages": self.averages(), "reference": REFERENCE, "kv": self.kv,
                    "clock": {"offset_s": round(k_[-1][1], 3) if k_ else None, "samples": len(k_), "steps_10min": [round(s[2], 3) for s in steps]},
                    "ac_power": ac_power_online(), "run_dir": os.path.relpath(self.run_dir, HERE)}

# ---------------------------------------------------------------- web server
class Handler(BaseHTTPRequestHandler):
    demo = None
    def log_message(self, *a): pass
    def send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f: self.send(200, f.read(), "text/html; charset=utf-8")
        elif self.path == "/api/state": self.send(200, self.demo.snapshot())
        elif self.path == "/api/ping": self.send(200, {"ok": True, "pid": os.getpid()})
        else: self.send(404, {"error": "not found"})
    def do_POST(self):
        acts = {"/api/fail": self.demo.fail, "/api/recover": self.demo.recover, "/api/write": self.demo.kv_write, "/api/read": self.demo.kv_read}
        if self.path not in acts: return self.send(404, {"error": "not found"})
        try: self.send(200, acts[self.path]())
        except Exception as e: self.send(500, {"ok": False, "error": repr(e)})

def current_run():
    try:
        with open(CURRENT, encoding="utf-8") as f: d = json.load(f)
        return d
    except (OSError, ValueError): return None

def serve():
    cur = current_run()
    if not cur: print("no current run (run: bash demo/demo.sh up)"); return 1
    demo = Demo(cur["keys"], os.path.join(RUNS, cur["run"]), cur["mode"]).start()
    Handler.demo = demo
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    with open(PIDFILE, "w") as f: f.write(str(os.getpid()))
    print(f"serving http://{HOST}:{PORT}/ for run {cur['run']}", flush=True)
    try: srv.serve_forever()
    finally: demo.close()

def server_alive():
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/api/ping", timeout=1) as r: return json.loads(r.read())["pid"]
    except Exception: return None

def api(path, post=False, timeout=30):
    import urllib.request
    req = urllib.request.Request(f"http://{HOST}:{PORT}{path}", method="POST" if post else "GET", data=b"" if post else None)
    with urllib.request.urlopen(req, timeout=timeout) as r: return json.loads(r.read())

def start_server():
    if server_alive(): return True
    os.makedirs(RUNS, exist_ok=True)
    log = open(os.path.join(RUNS, "server.log"), "a", encoding="utf-8")
    flags = (0x00000200 | NOWIN) if sys.platform == "win32" else 0       # new process group, no window
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "serve"], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                     creationflags=flags, start_new_session=(sys.platform != "win32"), close_fds=True)
    for _ in range(40):
        if server_alive(): return True
        time.sleep(0.25)
    return False

def stop_server():
    pid = server_alive()
    if pid is None and os.path.exists(PIDFILE):
        try: pid = int(open(PIDFILE).read().strip())
        except ValueError: pid = None
    if pid:
        if sys.platform == "win32": run(["taskkill", "/PID", str(pid), "/T", "/F"])
        else:
            try: os.kill(pid, 15)
            except OSError: pass
    try: os.remove(PIDFILE)
    except OSError: pass
    return pid

# ---------------------------------------------------------------- commands
def cmd_check(a):
    ok = True
    def line(good, text):
        nonlocal ok; ok &= bool(good); print(("  OK    " if good else "  FAIL  ") + text)
    def note(text): print("  NOTE  " + text)
    print("Demo pre-flight check")
    r = docker("info", "--format", "{{.ServerVersion}}|{{.NCPU}}|{{.MemTotal}}", timeout=20)
    line(r.returncode == 0, "Docker engine reachable" + (f" (server {r.stdout.split('|')[0]})" if r.returncode == 0 else f": {r.stderr.strip()[:200]}"))
    if r.returncode: return 1
    v, ncpu, mem = r.stdout.strip().split("|")
    line(int(ncpu) >= 4, f"Docker VM has {ncpu} CPUs and {int(mem) / 2**30:.1f} GiB (10 nodes x 0.7 CPU quota, 1 GiB limit each)")
    r = docker("image", "inspect", IMAGE, "--format", "{{.Id}}")
    line(r.returncode == 0, f"image {IMAGE} present locally (no download needed)")
    if r.returncode == 0:
        r = docker("run", "--rm", "--label", LABEL_KV, "--network", "none", "--entrypoint", "sha256sum", IMAGE,
                   "/usr/local/bin/etcd", "/usr/local/bin/etcd-raft", "/usr/local/bin/etcdctl")
        got = {l.split()[1].rsplit("/", 1)[-1]: l.split()[0] for l in r.stdout.splitlines() if len(l.split()) == 2}
        line(got == EXPECTED_SHA, "binary hashes match the experiments (README)" + ("" if got == EXPECTED_SHA else f": {got}"))
    probs = preflight(("raft", "dyna"))
    line(not probs, "names and subnets free (raft-n1..5, dyna-n1..5, 172.31.10.0/24, 172.31.20.0/24)" + ("" if not probs else ": " + "; ".join(probs)))
    import socket
    s = socket.socket()
    try: s.bind((HOST, PORT)); free = True
    except OSError: free = server_alive() is not None
    finally: s.close()
    line(free, f"port {HOST}:{PORT} free (or used by the demo server)")
    line(ac_power_online(), "laptop on AC power (trials on battery are marked invalid, as in the experiments)")
    others = [l for l in docker("ps", "--format", "{{.Names}}").stdout.split() if l not in all_names() + [CLOCK_NAME, PROBE_NAME]]
    if others:
        st = docker("stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}}", *others, timeout=30).stdout.split("\n")
        note(f"{len(others)} other running containers (not touched): " + ", ".join(x for x in st if x.strip()))
    if a.probe > 0:
        print(f"  ...   clock probe {a.probe:.0f} s (VM clock vs Windows clock, backward step > {MAX_BACK} s fails)")
        docker("rm", "-f", PROBE_NAME) if labelled("container", PROBE_NAME) else None
        docker("run", "-d", "--rm", "--label", LABEL_KV, "--network", "none", "--name", PROBE_NAME, "--entrypoint", "sleep", IMAGE, str(int(a.probe + 30)))
        offs = []; t_end = time.time() + a.probe
        try:
            while time.time() < t_end:
                h0 = time.time(); c = docker("exec", PROBE_NAME, "date", "+%s.%N").stdout; h1 = time.time()
                try: offs.append((h1 - h0, float(c) - (h0 + h1) / 2))
                except ValueError: pass
                time.sleep(2.5)
        finally: docker("rm", "-f", PROBE_NAME)
        kept = [o for e, o in offs if e <= MAX_EXEC]
        back = [b - a_ for a_, b in zip(kept, kept[1:])]
        mb = -min(back + [0.0])
        line(mb <= MAX_BACK and len(kept) >= 3, f"clock probe: {len(kept)} samples, offset {kept[-1] if kept else float('nan'):+.3f} s, max backward step {mb:.3f} s")
    print("RESULT: " + ("ready for `bash demo/demo.sh up`" if ok else "fix the FAIL lines first"))
    return 0 if ok else 1

def new_run(keys, mode, tag=""):
    rid = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + (("-" + tag) if tag else "")
    d = os.path.join(RUNS, rid); os.makedirs(d, exist_ok=True)
    return rid, d

def bring_up(keys, quiet=False):
    """create clusters, wait for leaders; returns timing dict"""
    probs = preflight(keys)
    if probs: raise SystemExit("refusing to start: " + "; ".join(probs))
    t = {"t_start": time.time()}
    for k in keys: remove_cluster(k)
    for k in keys: create_cluster(k)
    t["containers_s"] = round(time.time() - t["t_start"], 1)
    res = {}
    th = [threading.Thread(target=lambda k=k: res.__setitem__(k, wait_leader(k))) for k in keys]
    for x in th: x.start()
    for x in th: x.join()
    for k in keys:
        if res[k] is None: raise SystemExit(f"{CLUSTERS[k]['label']}: no agreed leader within 90 s (see `docker logs {names(k)[0]}`)")
    t["leaders_s"] = round(time.time() - t["t_start"], 1)
    if not quiet: print(f"  containers created in {t['containers_s']} s, leaders elected after {t['leaders_s']} s: " +
                        ", ".join(f"{CLUSTERS[k]['label']} {res[k]['leader']}" for k in keys))
    return t

def cmd_up(a):
    keys = ["raft", "dyna"]; mode = "side-by-side" if a.side_by_side else "one-at-a-time"
    stop_server()
    print(f"Starting the demo ({mode}): 2 clusters x 5 nodes, 100 ms RTT, image {IMAGE}")
    if mode == "one-at-a-time": print("  one cluster runs at a time (the load check showed side by side inflates detection times); Raft goes first")
    else: print("  WARNING: side by side inflated detection times in the load check (Raft +285 ms, Dynatune +165 ms); see demo/README.md")
    rid, d = new_run(keys, mode)
    t = bring_up(keys)
    with open(CURRENT, "w", encoding="utf-8") as f: json.dump({"run": rid, "keys": keys, "mode": mode}, f)
    if not start_server(): print("web server did not start; see demo/runs/server.log"); return 1
    print(f"  web server on http://{HOST}:{PORT}/  (run folder demo/runs/{rid})")
    t_end = time.time() + 180
    while time.time() < t_end:
        s = api("/api/state")
        if s["phase"] == "idle": break
        time.sleep(1)
    else:
        print("  not ready after 180 s: " + "; ".join(f"{c['label']}: {', '.join(c['reasons'])}" for c in s["clusters"].values())); return 1
    t["ready_s"] = round(time.time() - t["t_start"], 1); t["mode"] = mode
    with open(os.path.join(d, "startup.json"), "w", encoding="utf-8") as f: json.dump(t, f, indent=1)
    what = "both healthy, Dynatune timeouts adapted" if mode == "side-by-side" else "Raft healthy and running, Dynatune stopped until its turn"
    print(f"  READY after {t['ready_s']} s ({what}). Next: bash demo/demo.sh open")
    return 0

def cmd_open(a):
    if not server_alive():
        if not current_run() or labelled("container", "raft-n1") is None: print("the demo is not up: run  bash demo/demo.sh up"); return 1
        if not start_server(): print("web server did not start; see demo/runs/server.log"); return 1
    url = f"http://{HOST}:{PORT}/"; print("opening " + url); webbrowser.open(url); return 0

def cmd_down(a):
    pid = stop_server()
    if pid: print(f"  stopped web server (pid {pid})")
    for k in CLUSTERS: remove_cluster(k)
    for n in (CLOCK_NAME, PROBE_NAME):
        if labelled("container", n): docker("rm", "-f", n)
    left = [n for n in all_names() + [CLOCK_NAME] if labelled("container", n) is not None]
    nets = [CLUSTERS[k]["net"] for k in CLUSTERS if labelled("network", CLUSTERS[k]["net"]) is not None]
    print("  removed the demo's containers and networks" if not left and not nets else f"  still present: {left + nets}")
    return 0 if not left and not nets else 1

def cmd_status(a):
    r = docker("ps", "-a", "--filter", "label=pdc-demo=1", "--format", "{{.Names}}\t{{.Status}}")
    print(r.stdout.strip() or "no demo containers"); print("web server:", f"pid {server_alive()}" if server_alive() else "not running")
    return 0

def cmd_stats(a):
    """CPU and memory: docker stats for the demo containers (and others), plus the web server process."""
    r = docker("stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}", timeout=60)
    tot_cpu = tot_mem = 0.0; rows = []
    for line in r.stdout.splitlines():
        n, c, m = line.split("|"); mine = n in all_names() + [CLOCK_NAME]
        cpu = float(c.rstrip("%") or 0); mem = m.split("/")[0].strip()
        mb = float(re.sub(r"[^\d.]", "", mem) or 0) * (1024 if "GiB" in mem else 1 / 1024 if "KiB" in mem else 1)
        rows.append((n, cpu, mb, mine))
        if mine: tot_cpu += cpu; tot_mem += mb
    for n, c, mb, mine in sorted(rows, key=lambda x: (not x[3], x[0])): print(f"  {'demo ' if mine else 'other'} {n:16} CPU {c:6.2f} %   mem {mb:7.1f} MiB")
    print(f"  demo containers total: CPU {tot_cpu:.1f} % of one core, memory {tot_mem:.0f} MiB")
    pid = server_alive()
    if pid and sys.platform == "win32":
        ps = run(["powershell", "-NoProfile", "-Command",
                  f"$p=Get-Process -Id {pid}; $c0=$p.CPU; Start-Sleep 5; $p.Refresh(); '{{0:N1}} {{1:N0}}' -f (($p.CPU-$c0)/5*100), ($p.WorkingSet64/1MB)"], timeout=30)
        print(f"  web server (pid {pid}, incl. log parsing): CPU % of one core and memory MiB: {ps.stdout.strip()}")
    return 0

def run_trials(demo, n, out=print, interactive=False):
    """The same fail / measure / recover cycle as the page buttons; n failures per cluster."""
    base = {k: sum(1 for r in demo.trials if r["side"] == k) for k in demo.keys}
    left = lambda: any(sum(1 for r in demo.trials if r["side"] == k) - base[k] < n for k in demo.keys)
    while left():
        t_wait = time.time()
        while demo.phase != "idle":
            if time.time() - t_wait > 240: out("  not ready after 240 s: " + str({k: demo.ready(k)[1] for k in demo.measure_keys()})); return False
            demo.tick(); time.sleep(0.5)
        what = "BOTH LEADERS" if not demo.turns else f"the {CLUSTERS[demo.active]['label'].upper()} LEADER"
        if interactive: input(f"\nPress Enter to FAIL {what} ...")
        r = demo.fail()
        if not r["ok"]: out("  " + r["error"]); time.sleep(1); continue
        tr = demo.trial
        out(f"  trial {tr['n']}: paused " + ", ".join(s["cname"] for s in tr["sides"].values()) + (f" (start skew {tr['skew_ms']} ms)" if len(tr["sides"]) > 1 else ""))
        while not tr.get("done"): time.sleep(0.2)
        for k, s in tr["sides"].items():
            out(f"    {CLUSTERS[k]['label']:9} old leader {s['old_leader']} -> new leader {s['new_leader'] or '-'}   detection "
                f"{s['det_ms'] if s['det_ms'] is not None else '-':>5} ms   out of service {s['ots_ms'] if s['ots_ms'] is not None else '-':>5} ms   {s['status']}")
        if interactive: input("Press Enter to RECOVER (unpause the old leader" + ("s" if len(tr["sides"]) > 1 else "") + ") ...")
        demo.recover()
        t_wait = time.time()
        while demo.phase == "recovering":
            if time.time() - t_wait > 240: out("  not ready after recover: " + str({k: demo.ready(k)[1] for k in demo.measure_keys()})); return False
            demo.tick(); time.sleep(0.5)
        out("    old leader" + ("s" if len(tr["sides"]) > 1 else "") + " rejoined as follower" + ("s" if len(tr["sides"]) > 1 else "") +
            (f"; switching to {CLUSTERS[demo.other()]['label']}" if demo.turns and left() else ""))
    return True

def print_averages(demo):
    av = demo.averages()
    for k in demo.keys:
        a_ = av[k]; ref = REFERENCE[k]
        print(f"  {CLUSTERS[k]['label']:9} valid {a_['valid']}/{a_['total']}   mean detection {a_['detection_ms']} ms   mean out of service {a_['ots_ms']} ms"
              f"   (earlier 1000-trial results: {ref['detection_ms']} / {ref['ots_ms']} ms)")

def cmd_terminal(a):
    if server_alive():
        print("stopping the web server so only one program controls the clusters"); stop_server()
    keys = ["raft", "dyna"]
    exists = all(labelled("container", n) for n in all_names(keys))
    cur = current_run()
    if not exists or not cur:
        mode = "side-by-side" if a.side_by_side else "one-at-a-time"
        print("clusters are not up; starting them"); rid, d = new_run(keys, mode); bring_up(keys)
        cur = {"run": rid, "keys": keys, "mode": mode}
        with open(CURRENT, "w", encoding="utf-8") as f: json.dump(cur, f)
    demo = Demo(cur["keys"], os.path.join(RUNS, cur["run"]), cur["mode"]).start()
    if demo.turns: print("Terminal demo (one cluster at a time): Raft and Dynatune take turns; each leader failure is timed from its own pause. Ctrl+C to stop.")
    else: print("Terminal demo (side by side): both leaders fail at the same moment. Ctrl+C to stop.")
    print("waiting until the cluster is healthy (Dynatune: timeout adapted) ...")
    try: run_trials(demo, a.trials if a.trials else 10**9, interactive=not a.trials)
    except KeyboardInterrupt: print("\nstopped")
    finally:
        if demo.phase in ("result", "measuring"):
            while demo.phase == "measuring": time.sleep(0.2)
            demo.recover(); print("  old leaders unpaused")
        print_averages(demo); demo.close()
    print("The page can be restarted with: bash demo/demo.sh open")
    return 0

def welch(a, b):
    ma, mb = statistics.mean(a), statistics.mean(b); va, vb = statistics.variance(a), statistics.variance(b)
    se = math.sqrt(va / len(a) + vb / len(b)); t = (ma - mb) / se if se else 0.0
    df = (va / len(a) + vb / len(b)) ** 2 / ((va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1)) if se else 1
    return t, df

def perm_p(a, b, iters=20000, seed=1):
    import random
    rnd = random.Random(seed); obs = abs(statistics.mean(a) - statistics.mean(b)); pool = list(a) + list(b); hit = 0
    for _ in range(iters):
        rnd.shuffle(pool)
        if abs(statistics.mean(pool[:len(a)]) - statistics.mean(pool[len(a):])) >= obs - 1e-9: hit += 1
    return (hit + 1) / (iters + 1)

def sample_stats(path, label, stop):
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        while not stop.is_set():
            r = docker("stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}", timeout=60)
            t = round(time.time(), 1)
            for line in r.stdout.splitlines():
                p = line.split("|")
                if len(p) == 3: w.writerow([label, t, p[0], p[1].rstrip("%"), p[2].split("/")[0].strip()])
            f.flush(); stop.wait(10)

def cmd_compare(a):
    """Side by side (10 containers) vs one cluster at a time (5 containers): the same trial cycle, n trials each."""
    if server_alive(): print("stopping the web server first"); stop_server()
    rid, d = new_run(["raft", "dyna"], "compare", "compare")
    print(f"Load check, {a.n} failovers per method side by side, then {a.n} per method one cluster at a time. Folder demo/runs/{rid}")
    statsp = os.path.join(d, "docker_stats.csv")
    with open(statsp, "w", newline="", encoding="utf-8") as f: csv.writer(f).writerow(["phase", "t", "name", "cpu_pct", "mem"])
    plan = [("side-by-side", ["raft", "dyna"])] if a.order == "sbs-first" else []
    plan += [("one-at-a-time", ["raft"]), ("one-at-a-time", ["dyna"])]
    if a.order != "sbs-first": plan += [("side-by-side", ["raft", "dyna"])]
    timings = {}
    for mode, keys in plan:
        for k in CLUSTERS: remove_cluster(k)
        tag = f"{mode}-{'+'.join(keys)}"; sub = os.path.join(d, tag); os.makedirs(sub, exist_ok=True)
        print(f"\n== {tag}: starting {len(keys) * N} containers")
        timings[tag] = bring_up(keys)
        demo = Demo(keys, sub, mode).start(); stop = threading.Event()
        th = threading.Thread(target=sample_stats, args=(statsp, tag, stop), daemon=True); th.start()
        try: run_trials(demo, a.n)
        finally:
            stop.set(); demo.close()
            for k in keys: remove_cluster(k)
        docker("rm", "-f", CLOCK_NAME) if labelled("container", CLOCK_NAME) else None
    # collect
    rows = []
    for mode, keys in plan:
        p = os.path.join(d, f"{mode}-{'+'.join(keys)}", "trials.csv")
        if os.path.exists(p):
            with open(p, newline="", encoding="utf-8") as f: rows += list(csv.DictReader(f))
    with open(os.path.join(d, "compare.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRIAL_FIELDS); w.writeheader(); w.writerows(rows)
    lines = [f"Load check {rid}: {a.n} trials per method and mode (same fail/measure/recover cycle as the page)", ""]
    for k in ("raft", "dyna"):
        for metric in ("detection_ms", "ots_ms"):
            v = {m: [float(r[metric]) for r in rows if r["side"] == k and r["mode"] == m and r["status"] == "ok"] for m in ("side-by-side", "one-at-a-time")}
            tot = {m: sum(1 for r in rows if r["side"] == k and r["mode"] == m) for m in v}
            s = f"{CLUSTERS[k]['label']:9} {metric:12}"
            for m in v:
                x = v[m]; s += f" | {m}: n={len(x)}/{tot[m]} mean {statistics.mean(x):.0f} sd {statistics.stdev(x) if len(x) > 1 else 0:.0f} median {statistics.median(x):.0f}" if x else f" | {m}: no valid trials"
            if all(len(x) > 1 for x in v.values()):
                diff = statistics.mean(v["side-by-side"]) - statistics.mean(v["one-at-a-time"])
                t, df = welch(v["side-by-side"], v["one-at-a-time"]); p = perm_p(v["side-by-side"], v["one-at-a-time"])
                s += f" | side-by-side minus one-at-a-time {diff:+.0f} ms ({100 * diff / statistics.mean(v['one-at-a-time']):+.1f} %), Welch t {t:+.2f} (df {df:.0f}), permutation p {p:.3f}"
            s += f" | earlier 1000-trial mean {REFERENCE[k][metric]}"
            lines.append(s)
    st = collections.defaultdict(list)
    with open(statsp, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["name"] in all_names() + [CLOCK_NAME]:
                try: st[(r["phase"], r["t"])].append(float(r["cpu_pct"] or 0))
                except ValueError: pass
    by = collections.defaultdict(list)
    for (ph, _), v in st.items(): by[ph].append(sum(v))
    lines.append("")
    for ph, v in by.items(): lines.append(f"docker stats, demo containers total CPU (% of one core) during {ph}: mean {statistics.mean(v):.0f}, max {max(v):.0f} ({len(v)} samples)")
    for tag, t in timings.items(): lines.append(f"startup {tag}: containers {t['containers_s']} s, leaders {t['leaders_s']} s")
    txt = "\n".join(lines); print("\n" + txt)
    with open(os.path.join(d, "summary.txt"), "w", encoding="utf-8") as f: f.write(txt + "\n")
    return 0

def main():
    try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
    ap = argparse.ArgumentParser(description="Raft vs Dynatune live failover demo")
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("check"); c.add_argument("--probe", type=float, default=30, help="clock probe seconds (0 = skip)")
    u = sp.add_parser("up"); u.add_argument("--side-by-side", action="store_true", help="run both clusters at once (inflates detection times, see README)")
    sp.add_parser("open"); sp.add_parser("down"); sp.add_parser("status"); sp.add_parser("stats"); sp.add_parser("serve")
    t = sp.add_parser("terminal"); t.add_argument("--trials", type=int, default=0, help="run N failures per cluster without prompts")
    t.add_argument("--side-by-side", action="store_true")
    c = sp.add_parser("compare"); c.add_argument("--n", type=int, default=10); c.add_argument("--order", default="sbs-first", choices=["sbs-first", "sbs-last"])
    a = ap.parse_args()
    os.makedirs(RUNS, exist_ok=True)
    return {"check": cmd_check, "up": cmd_up, "open": cmd_open, "down": cmd_down, "status": cmd_status, "stats": cmd_stats,
            "serve": lambda a: serve(), "terminal": cmd_terminal, "compare": cmd_compare}[a.cmd](a) or 0

if __name__ == "__main__":
    sys.exit(main())
