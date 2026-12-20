# usage: python3 failover.py <runs> <out.csv>
import subprocess, json, time, sys, datetime, csv, ctypes
N=5; names=[f"n{i}" for i in range(1,N+1)]
ERR_PATH = ""

class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]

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
        time.sleep(min(1, deadline - time.monotonic()))
    return ac_power_online()

def log_error(message):
    with open(ERR_PATH, "a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now(datetime.timezone.utc).isoformat()} {message}\n")
def sh(c):
    result = subprocess.run(c, shell=True, capture_output=True, text=True)
    if result.returncode or result.stderr:
        log_error(f"returncode={result.returncode} command={c}")
        if result.stderr:
            with open(ERR_PATH, "a", encoding="utf-8") as f: f.write(result.stderr)
    return result.stdout
def leader():
    out = sh("docker exec n1 etcdctl --command-timeout=2s --endpoints " + ",".join(f"http://172.30.0.1{i}:2379" for i in range(1,N+1)) + " endpoint status -w json")
    if not out.strip(): return None
    try:
        for e in json.loads(out):
            if e["Status"]["header"]["member_id"] == e["Status"]["leader"]:
                return "n" + e["Endpoint"].split(".")[-1].split(":")[0][-1]
    except (json.JSONDecodeError, KeyError, TypeError, IndexError) as e:
        log_error(f"leader status parse error: {e}")
        return None
def ts(s): return datetime.datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()
def events(name, since):
    out = sh(f"docker logs --since {since:.3f} {name} 2>&1")
    det = lead = None
    for line in out.splitlines():
        if not line.startswith("{"): continue
        try: j = json.loads(line)
        except Exception: continue
        m = j.get("msg","")
        if det is None and "is starting a new election" in m: det = ts(j["ts"])
        if lead is None and "became leader at term" in m: lead = ts(j["ts"])
    return det, lead
runs=int(sys.argv[1]); out_path=sys.argv[2]; ERR_PATH=out_path+".err.log"
open(ERR_PATH,"w",encoding="utf-8").close()
csv_file=open(out_path,"w",newline="",encoding="utf-8"); w=csv.writer(csv_file)
w.writerow(["run","leader","detection_ms","ots_ms"]); csv_file.flush()
for r in range(runs):
    if not ac_power_online():
        log_error("PowerLineStatus is not Online; aborting.")
        print("PowerLineStatus is not Online; aborting.",flush=True)
        break
    L=None
    deadline=time.monotonic()+60
    while L is None and time.monotonic()<deadline:
        if not ac_power_online():
            log_error("PowerLineStatus left Online; aborting.")
            print("PowerLineStatus left Online; aborting.",flush=True)
            break
        L=leader()
        if L is None: time.sleep(0.5)
    if not ac_power_online():
        log_error(f"run {r}: PowerLineStatus left Online while waiting for a leader.")
        print("PowerLineStatus left Online; aborting.",flush=True)
        break
    if L is None:
        log_error(f"run {r}: no leader after 60 seconds")
        w.writerow([r,"","",""]); csv_file.flush()
        print(r,"no leader after 60 seconds",flush=True)
        continue
    if not sleep_while_online(3):
        log_error(f"run {r}: PowerLineStatus left Online before failure injection.")
        print("PowerLineStatus left Online; aborting.",flush=True)
        break
    t0=time.time(); sh(f"docker pause {L}")
    try:
        online_during_observation = sleep_while_online(6)
    finally:
        sh(f"docker unpause {L}")
    if not online_during_observation:
        log_error(f"run {r}: PowerLineStatus left Online during failure observation.")
        w.writerow([r,L,"",""]); csv_file.flush()
        print("PowerLineStatus left Online; aborting.",flush=True)
        break
    dets=[];leads=[]
    for n in names:
        if n==L: continue
        d,l=events(n,t0)
        if d: dets.append(d)
        if l: leads.append(l)
    if dets and leads:
        det=(min(dets)-t0)*1000; ots=(min(leads)-t0)*1000
        w.writerow([r,L,round(det),round(ots)]); print(r,L,round(det),round(ots),flush=True)
    else:
        log_error(f"run {r}: no election seen for leader {L}")
        w.writerow([r,L,"",""]); print(r,L,"no election seen",flush=True)
    csv_file.flush()
    if not sleep_while_online(8):
        log_error("PowerLineStatus left Online; aborting.")
        print("PowerLineStatus left Online; aborting.",flush=True)
        break
