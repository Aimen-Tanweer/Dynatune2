# Read-only: scan <root>/raw/<run>-nX.log.gz for RTT samples and log-clock steps.
# usage: python rtt_check.py [--window] <repo>/results/fig6 dynatune-radical dynatune-gradual
# Default (Phase 3 rule): every line after t0; ACCEPT if negative RTT samples <= 11 and no log step back > 0.4 s.
# --window (revised rule, adopted 2026-12-22 after the Fig 7 debug runs): only lines inside the run window
# 0 <= t <= total_s (t = 0 when the first setting was applied), so the post-run phase (raw-log saving, cluster down)
# is not counted. Each in-window log step back > 0.4 s is checked against all five nodes within +/- XWIN s:
# if no other node has a step back > 0.05 s there, it is a stall on that node (a line written late with an earlier
# timestamp); if other nodes step too, it is treated as a VM clock step and the run is rejected.
# ACCEPT if negatives <= 11 and every in-window step > 0.4 s is a single-node stall.
import gzip, json, re, sys, datetime
RTT = re.compile(r"Received RTT from \d+: (-?\d+) ns")
XWIN = 2.0
def ts(s): return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
args = sys.argv[1:]; window = False
if args and args[0] == "--window": window = True; args = args[1:]
root = args[0]
for run in args[1:]:
    meta = json.load(open(f"{root}/{run}.meta.json"))
    t0 = meta["t0_host"] + meta["clock_offset_s"]          # container-clock time of t=0
    sch = meta["schedule"]; t_end = meta.get("total_s") if window else None
    def cfg_rtt(t): return [r for s, r in sch if s <= t][-1] if t >= 0 else sch[0][1]
    def inside(t): return not window or 0 <= t <= t_end
    print(f"=== {run} (t0 container {datetime.datetime.fromtimestamp(t0, datetime.timezone.utc).replace(tzinfo=None).isoformat()}Z)"
          + (f" window 0..{t_end}s" if window else ""))
    tot = {"n": 0, "neg": 0, "hi": 0, "maxstep": 0.0}; allsteps = {}
    for i in range(1, 6):
        prev, steps, neg, hi, n, negs = None, [], 0, 0, 0, []
        with gzip.open(f"{root}/raw/{run}-n{i}.log.gz", "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.startswith("{"): continue
                try: j = json.loads(line)
                except ValueError: continue
                if "ts" not in j: continue
                t = ts(j["ts"]) - t0
                if not inside(t): prev = None if window else prev; continue
                if prev is not None and t < prev - 0.05: steps.append((round(prev, 1), round(prev - t, 3)))
                prev = t
                m = RTT.search(j.get("msg", ""))
                if not m or t < 0: continue
                v = int(m.group(1)) / 1e6; n += 1
                if v < 0: neg += 1; negs.append((round(t, 1), round(v)))
                elif v > 2 * cfg_rtt(t) + 50: hi += 1
        allsteps[f"n{i}"] = steps
        tot["n"] += n; tot["neg"] += neg; tot["hi"] += hi; tot["maxstep"] = max([tot["maxstep"]] + [b for _, b in steps])
        print(f" n{i}: samples={n} negative={neg} implausible_high(>2*RTT+50ms)={hi} log_clock_steps_back(>50ms)={len(steps)}")
        if steps: print(f"     steps (t_s, back_s): {steps[:12]}{' ...' if len(steps) > 12 else ''}")
        if negs: print(f"     first negatives (t_s, ms): {negs[:12]}{' ...' if len(negs) > 12 else ''}")
    print(f" total: samples={tot['n']} negative={tot['neg']} implausible_high={tot['hi']} max_clock_step_back={tot['maxstep']:.3f}s")
    if not window:
        print(f" ACCEPT {run}" if tot["neg"] <= 11 and tot["maxstep"] <= 0.4 else f" REJECT {run} (need negative<=11 and max step<=0.4 s)")
        continue
    multi = []
    for node, steps in allsteps.items():
        for t, back in steps:
            if back <= 0.4: continue
            others = {o: [s for s in st if abs(s[0] - t) <= XWIN] for o, st in allsteps.items() if o != node}
            hit = {o: s for o, s in others.items() if s}
            kind = "single-node stall" if not hit else "multi-node step"
            print(f" step {back:.3f}s on {node} at t={t}s: other nodes with steps > 0.05 s within +/-{XWIN:g}s: {hit or 'none'} -> {kind}")
            if hit: multi.append((node, t))
    ok = tot["neg"] <= 11 and not multi
    print(f" ACCEPT {run} (window rule)" if ok else f" REJECT {run} (window rule: need negative<=11 and no multi-node step > 0.4 s)")
