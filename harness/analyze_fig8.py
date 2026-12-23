# usage: python harness/analyze_fig8.py <dir>      (run harness/plot_fig8.py <dir> first: it writes <dir>/trials.csv)
# Read-only analysis of the emulated Fig 8 trials. Uses only trials with validity "ok"; failed and clock-invalid
# trials are counted, never dropped silently. Writes <dir>/analysis.csv and prints the same tables.
#  1. per method: n, median and mean of detection and OTS with 95 % percentile bootstrap CIs (10,000 resamples, seed 1)
#  2. % change of Dynatune vs Raft (means and medians) with bootstrap CIs, next to the paper (means: -81 % / -33 %)
#  3. per batch, to check that batches agree
#  4. per leader region, and a region-standardised comparison: means per region weighted by the pooled share of
#     each region among both methods' valid trials, over regions where both methods have a leader
#  5. Dynatune trials with OTS above Raft's median OTS: election rounds in the raw logs between the failure and the
#     new leader (pre-candidate rounds, candidate terms; contested term = >= 2 candidates in one term; split vote =
#     contested term that produced no leader), compared with all
#     trials. Log times (VM clock) are mapped to host time with the nearest clock-log offset.
import csv, glob, gzip, json, os, random, re, statistics, sys, datetime, bisect
B = 10000; random.seed(1)
PAPER = {"detection": -81.0, "ots": -33.0}
def pct(xs, q):
    xs = sorted(xs); k = (len(xs) - 1) * q; f = int(k); c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)
def boot(xs, fn):
    if len(xs) < 2: return ("", "")
    v = [fn([random.choice(xs) for _ in xs]) for _ in range(B)]
    return (round(pct(v, 0.025)), round(pct(v, 0.975)))
def boot_change(a, b, fn):   # % change of b vs a
    if len(a) < 2 or len(b) < 2: return ("", "")
    v = []
    for _ in range(B):
        ra, rb = fn([random.choice(a) for _ in a]), fn([random.choice(b) for _ in b])
        v.append(100 * (rb - ra) / ra)
    return (round(pct(v, 0.025), 1), round(pct(v, 0.975), 1))
def ts(s): return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()

def main():
    d = sys.argv[1]
    T = list(csv.DictReader(open(os.path.join(d, "trials.csv"))))
    ok = {m: [t for t in T if t["method"] == m and t["validity"] == "ok"] for m in ("raft", "dynatune")}
    out = []
    def row(section, **kw): out.append(dict(section=section, **kw)); return kw
    print("== 1. per method (valid trials)")
    for m in ("raft", "dynatune"):
        allm = [t for t in T if t["method"] == m]
        for key in ("detection", "ots"):
            v = [float(t[f"{key}_ms"]) for t in ok[m]]
            r = row("per_method", method=m, metric=key, trials=len(allm), valid=len(v),
                    failed=sum(t["validity"].startswith("failed") for t in allm), clock_invalid=sum(t["validity"].startswith("invalid") for t in allm),
                    median=round(statistics.median(v)), median_ci=boot(v, statistics.median), mean=round(statistics.mean(v)), mean_ci=boot(v, statistics.mean))
            print(f"  {m:8} {key:9} n={r['valid']}/{r['trials']} failed={r['failed']} invalid={r['clock_invalid']}  median {r['median']} {r['median_ci']}  mean {r['mean']} {r['mean_ci']}")
    print("== 2. % change Dynatune vs Raft")
    for key in ("detection", "ots"):
        a = [float(t[f"{key}_ms"]) for t in ok["raft"]]; b = [float(t[f"{key}_ms"]) for t in ok["dynatune"]]
        for nm, fn in (("mean", statistics.mean), ("median", statistics.median)):
            ch = round(100 * (fn(b) - fn(a)) / fn(a), 1)
            r = row("change", metric=key, stat=nm, change_pct=ch, ci=boot_change(a, b, fn), paper_pct=PAPER[key] if nm == "mean" else "")
            print(f"  {key:9} {nm:6} {ch:+.1f} % CI {r['ci']}   paper (means) {PAPER[key]:+.0f} %" if nm == "mean" else f"  {key:9} {nm:6} {ch:+.1f} % CI {r['ci']}")
    print("== 3. per batch")
    for b in sorted({t["batch"] for t in T}):
        tb = [t for t in T if t["batch"] == b]; v = [t for t in tb if t["validity"] == "ok"]
        det = [float(t["detection_ms"]) for t in v]; ots = [float(t["ots_ms"]) for t in v]
        r = row("per_batch", batch=b, trials=len(tb), valid=len(v), det_median=round(statistics.median(det)) if det else "", det_mean=round(statistics.mean(det)) if det else "",
                ots_median=round(statistics.median(ots)) if ots else "", ots_mean=round(statistics.mean(ots)) if ots else "")
        print(f"  {b:12} valid {r['valid']}/{r['trials']}  detection median/mean {r['det_median']}/{r['det_mean']}  OTS median/mean {r['ots_median']}/{r['ots_mean']}")
    print("== 4. per leader region")
    regions = sorted({t["leader_region"] for m in ok for t in ok[m]})
    for reg in regions:
        for m in ("raft", "dynatune"):
            v = [t for t in ok[m] if t["leader_region"] == reg]
            det = [float(t["detection_ms"]) for t in v]; ots = [float(t["ots_ms"]) for t in v]
            r = row("per_region", leader_region=reg, method=m, valid=len(v), det_median=round(statistics.median(det)) if det else "", det_mean=round(statistics.mean(det)) if det else "",
                    ots_median=round(statistics.median(ots)) if ots else "", ots_mean=round(statistics.mean(ots)) if ots else "")
            print(f"  {reg:14} {m:8} n={r['valid']:3}  detection median/mean {r['det_median']}/{r['det_mean']}  OTS median/mean {r['ots_median']}/{r['ots_mean']}")
    common = [reg for reg in regions if all(any(t["leader_region"] == reg for t in ok[m]) for m in ok)]
    n_tot = sum(1 for m in ok for t in ok[m] if t["leader_region"] in common)
    w = {reg: sum(1 for m in ok for t in ok[m] if t["leader_region"] == reg) / n_tot for reg in common}
    for key in ("detection", "ots"):
        std = {m: sum(w[reg] * statistics.mean([float(t[f"{key}_ms"]) for t in ok[m] if t["leader_region"] == reg]) for reg in common) for m in ok}
        ch = round(100 * (std["dynatune"] - std["raft"]) / std["raft"], 1)
        within = {reg: round(100 * (statistics.mean([float(t[f"{key}_ms"]) for t in ok["dynatune"] if t["leader_region"] == reg]) -
                                    statistics.mean([float(t[f"{key}_ms"]) for t in ok["raft"] if t["leader_region"] == reg])) /
                             statistics.mean([float(t[f"{key}_ms"]) for t in ok["raft"] if t["leader_region"] == reg]), 1) for reg in common}
        row("region_standardised", metric=key, regions=";".join(common), raft_mean=round(std["raft"]), dynatune_mean=round(std["dynatune"]), change_pct=ch,
            within_region_change_pct=json.dumps(within))
        print(f"  region-standardised {key}: Raft {std['raft']:.0f}, Dynatune {std['dynatune']:.0f} ms, change {ch:+.1f} %; within-region changes {within}")
    print("== 5. slow Dynatune trials (OTS > Raft median OTS) and election rounds")
    raft_med = statistics.median([float(t["ots_ms"]) for t in ok["raft"]])
    rounds = {}   # (batch, run) -> dict
    for b in sorted({t["batch"] for t in T}):
        off = [(float(r["host_unix_s"]), float(r["offset_vm_minus_host_s"])) for r in csv.DictReader(open(os.path.join(d, f"{b}.clock.csv"))) if float(r["exec_rtt_s"]) <= 0.6]
        offt = [o[0] for o in off]
        ev = []
        for p in sorted(glob.glob(os.path.join(d, "raw", f"{b}-n[1-5].log.gz"))):
            node = p[-9:-7]
            with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "became" not in line or not line.startswith("{"): continue
                    try: j = json.loads(line)
                    except ValueError: continue
                    mm = re.search(r"became (pre-candidate|candidate|leader) at term (\d+)", j.get("msg", ""))
                    if mm: ev.append((ts(j["ts"]), node, mm.group(1), int(mm.group(2))))
        ev.sort()
        for t in T:
            if t["batch"] != b or t["validity"] != "ok": continue
            t0 = float(t["t0_host"]); i = min(range(len(offt)), key=lambda k: abs(offt[k] - t0)) if offt else None
            o = off[i][1] if i is not None else 0.0
            a, z = t0 + o - 0.2, t0 + o + float(t["ots_ms"]) / 1000 + 0.2
            win = [e for e in ev if a <= e[0] <= z]
            pre = [e for e in win if e[2] == "pre-candidate"]; cand = [e for e in win if e[2] == "candidate"]
            terms = {}
            for e in cand: terms.setdefault(e[3], set()).add(e[1])
            won = {e[3] for e in win if e[2] == "leader"}
            rounds[(b, t["run"])] = {"pre_candidate_events": len(pre), "candidate_events": len(cand), "candidate_terms": len(terms),
                                     "contested_terms": sum(1 for s in terms.values() if len(s) >= 2),
                                     "split_terms": sum(1 for tm, s in terms.items() if len(s) >= 2 and tm not in won)}
    for m in ("raft", "dynatune"):
        rr = [rounds[(t["batch"], t["run"])] for t in ok[m] if (t["batch"], t["run"]) in rounds]
        if rr:
            print(f"  all {m:8}: n={len(rr)}  mean pre-candidate events {statistics.mean(r['pre_candidate_events'] for r in rr):.2f}, "
                  f"trials with > 1 candidate term {sum(r['candidate_terms'] > 1 for r in rr)}, with a contested term {sum(r['contested_terms'] > 0 for r in rr)}, with a split vote {sum(r['split_terms'] > 0 for r in rr)}")
    slow = [t for t in ok["dynatune"] if float(t["ots_ms"]) > raft_med]
    rr = [rounds[(t["batch"], t["run"])] for t in slow]
    print(f"  Raft median OTS {raft_med:.0f} ms; Dynatune trials above it: {len(slow)} of {len(ok['dynatune'])}")
    if rr:
        print(f"  slow Dynatune: mean pre-candidate events {statistics.mean(r['pre_candidate_events'] for r in rr):.2f}, "
              f"> 1 candidate term {sum(r['candidate_terms'] > 1 for r in rr)}, contested term {sum(r['contested_terms'] > 0 for r in rr)}, split vote {sum(r['split_terms'] > 0 for r in rr)}")
    for t in slow:
        r = rounds[(t["batch"], t["run"])]
        row("slow_dynatune", batch=t["batch"], run=t["run"], leader_region=t["leader_region"], detection_ms=t["detection_ms"], ots_ms=t["ots_ms"], **r)
    for m in ("raft", "dynatune"):
        for t in ok[m]:
            if (t["batch"], t["run"]) in rounds: row("rounds", method=m, batch=t["batch"], run=t["run"], ots_ms=t["ots_ms"], **rounds[(t["batch"], t["run"])])
    keys = []
    for r_ in out:
        for k in r_:
            if k not in keys: keys.append(k)
    with open(os.path.join(d, "analysis.csv"), "w", newline="", encoding="utf-8") as f:
        w_ = csv.DictWriter(f, fieldnames=keys); w_.writeheader(); w_.writerows(out)

if __name__ == "__main__":
    main()
