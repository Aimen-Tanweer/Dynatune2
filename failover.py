# usage: python3 failover.py <runs> <out.csv>
import subprocess, json, time, sys, datetime, csv
N=5; names=[f"n{i}" for i in range(1,N+1)]
def sh(c): return subprocess.run(c, shell=True, capture_output=True, text=True).stdout
def leader():
    out = sh("docker exec n1 etcdctl --command-timeout=2s --endpoints " + ",".join(f"http://172.30.0.1{i}:2379" for i in range(1,N+1)) + " endpoint status -w json")
    try:
        for e in json.loads(out):
            if e["Status"]["header"]["member_id"] == e["Status"]["leader"]:
                return "n" + e["Endpoint"].split(".")[-1].split(":")[0][-1]
    except Exception: return None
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
runs=int(sys.argv[1]); w=csv.writer(open(sys.argv[2],"w")); w.writerow(["run","leader","detection_ms","ots_ms"])
for r in range(runs):
    L=None
    while L is None: L=leader(); time.sleep(0.5)
    time.sleep(3)
    t0=time.time(); sh(f"docker pause {L}")
    time.sleep(6)
    dets=[];leads=[]
    for n in names:
        if n==L: continue
        d,l=events(n,t0)
        if d: dets.append(d)
        if l: leads.append(l)
    sh(f"docker unpause {L}")
    if dets and leads:
        det=(min(dets)-t0)*1000; ots=(min(leads)-t0)*1000
        w.writerow([r,L,round(det),round(ots)]); print(r,L,round(det),round(ots),flush=True)
    else: print(r,L,"no election seen",flush=True)
    time.sleep(8)
