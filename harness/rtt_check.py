# Read-only: scan results/fig6/raw/<run>-nX.log.gz for RTT samples and log-clock steps.
# usage: python rtt_check.py <repo>/results/fig6 dynatune-radical dynatune-gradual
import gzip, json, re, sys, datetime, statistics
RTT = re.compile(r"Received RTT from \d+: (-?\d+) ns")
def ts(s): return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
root = sys.argv[1]
for run in sys.argv[2:]:
    meta = json.load(open(f"{root}/{run}.meta.json"))
    t0 = meta["t0_host"] + meta["clock_offset_s"]          # container-clock time of t=0
    sch = meta["schedule"]
    def cfg_rtt(t): return [r for s, r in sch if s <= t][-1] if t >= 0 else sch[0][1]
    print(f"=== {run} (t0 container {datetime.datetime.fromtimestamp(t0, datetime.timezone.utc).replace(tzinfo=None).isoformat()}Z)")
    tot = {"n": 0, "neg": 0, "hi": 0, "maxstep": 0.0}
    for i in range(1, 6):
        prev, steps, neg, hi, n, negs = None, [], 0, 0, 0, []
        with gzip.open(f"{root}/raw/{run}-n{i}.log.gz", "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.startswith("{"): continue
                try: j = json.loads(line)
                except ValueError: continue
                if "ts" not in j: continue
                t = ts(j["ts"]) - t0
                if prev is not None and t < prev - 0.05: steps.append((round(prev, 1), round(prev - t, 3)))
                prev = t
                m = RTT.search(j.get("msg", ""))
                if not m or t < 0: continue
                v = int(m.group(1)) / 1e6; n += 1
                if v < 0: neg += 1; negs.append((round(t, 1), round(v)))
                elif v > 2 * cfg_rtt(t) + 50: hi += 1
        tot["n"] += n; tot["neg"] += neg; tot["hi"] += hi; tot["maxstep"] = max([tot["maxstep"]] + [b for _, b in steps])
        print(f" n{i}: samples={n} negative={neg} implausible_high(>2*RTT+50ms)={hi} log_clock_steps_back(>50ms)={len(steps)}")
        if steps: print(f"     steps (t_s, back_s): {steps[:12]}{' ...' if len(steps) > 12 else ''}")
        if negs: print(f"     first negatives (t_s, ms): {negs[:12]}{' ...' if len(negs) > 12 else ''}")
    print(f" total: samples={tot['n']} negative={tot['neg']} implausible_high={tot['hi']} max_clock_step_back={tot['maxstep']:.3f}s")
    print(f" ACCEPT {run}" if tot["neg"] <= 11 and tot["maxstep"] <= 0.4 else f" REJECT {run} (need negative<=11 and max step<=0.4 s)")
