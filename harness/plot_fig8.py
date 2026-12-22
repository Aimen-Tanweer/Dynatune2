# usage: python harness/plot_fig8.py <dir> [--pilot]
# Reads <dir>/{raft,dynatune}{.csv,.clock.csv,.meta.json} from geo_failover.py (all batch files <method>*.csv are
# pooled) and writes <dir>/fig8.{png,pdf}, <dir>/summary.csv (per method and per method x leader region) and
# <dir>/trials.csv (every trial with its validity).
# Validity: a trial is "ok" only if the Fig 4 method produced both times and no VM clock backward step > 0.4 s
# overlaps it (from 3 s before the pause to the unpause). Clock steps use the revised gate (deviation 20): only
# clock-log samples whose docker exec took <= 0.6 s, each compared with the previous kept sample. Invalid and failed
# trials are listed, never dropped silently.
# Style follows Fig 4/5: Raft blue, Dynatune orange; CDF of detection time and of OTS (time without a leader).
import csv, glob, json, os, sys, statistics
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
COLOR = {"raft": "#2a78d6", "dynatune": "#eb6834"}; LABEL = {"raft": "Raft", "dynatune": "Dynatune"}
MAX_BACK, MAX_EXEC, PRE_S = 0.4, 0.6, 3.0
def num(v):
    try: return float(v)
    except (TypeError, ValueError): return None

def clock_steps(path):
    rows = [(float(r["host_unix_s"]), float(r["offset_vm_minus_host_s"]), float(r["exec_rtt_s"])) for r in csv.DictReader(open(path))]
    kept = [r for r in rows if r[2] <= MAX_EXEC]
    return [(a[0], b[0], b[1] - a[1]) for a, b in zip(kept, kept[1:]) if b[1] - a[1] < -MAX_BACK], len(rows), len(kept)

def load(d, method):
    trials, clock_info = [], []
    for path in sorted(glob.glob(os.path.join(d, f"{method}*.csv"))):
        base = path[:-4]
        if not os.path.exists(base + ".meta.json") or base.endswith((".ping", ".tcp_rtt", ".clock")) or "summary" in base or "trials" in base: continue
        steps, n_all, n_kept = clock_steps(base + ".clock.csv") if os.path.exists(base + ".clock.csv") else ([], 0, 0)
        clock_info.append((os.path.basename(base), n_all, n_kept, steps))
        for r in csv.DictReader(open(path)):
            t0, tu = num(r["t0_host"]), num(r["t_unpause_host"])
            bad = [s for s in steps if t0 is not None and tu is not None and s[1] >= t0 - PRE_S and s[0] <= tu]
            if r["status"] != "ok": v = "failed: " + r["status"]
            elif not os.path.exists(base + ".clock.csv"): v = "invalid: no clock log"
            elif bad: v = f"invalid: clock step {min(s[2] for s in bad):.3f} s"
            else: v = "ok"
            trials.append(dict(r, batch=os.path.basename(base), method=method, validity=v))
    return trials, clock_info

def stats(vals):
    return (round(statistics.median(vals)), round(statistics.mean(vals))) if vals else ("", "")

def main():
    d = sys.argv[1]; pilot = "--pilot" in sys.argv
    data = {m: load(d, m) for m in ("raft", "dynatune")}
    alltrials = [t for m in data for t in data[m][0]]
    if alltrials:
        with open(os.path.join(d, "trials.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(alltrials[0].keys())); w.writeheader(); w.writerows(alltrials)
    summ = []
    for m, (trials, clock_info) in data.items():
        groups = [("all", trials)] + [(reg, [t for t in trials if t["leader_region"] == reg]) for reg in sorted({t["leader_region"] for t in trials if t["leader_region"]})]
        for g, ts_ in groups:
            ok = [t for t in ts_ if t["validity"] == "ok"]
            det = [float(t["detection_ms"]) for t in ok]; ots = [float(t["ots_ms"]) for t in ok]
            dm, da = stats(det); om, oa = stats(ots)
            summ.append({"method": m, "leader_region": g, "trials": len(ts_), "valid": len(ok),
                         "failed": sum(t["validity"].startswith("failed") for t in ts_),
                         "clock_invalid": sum(t["validity"].startswith("invalid") for t in ts_),
                         "detection_median_ms": dm, "detection_mean_ms": da, "ots_median_ms": om, "ots_mean_ms": oa})
    if summ:
        with open(os.path.join(d, "summary.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(summ[0].keys())); w.writeheader(); w.writerows(summ)
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2), sharey=True)
    for ax, key, title in ((axes[0], "detection_ms", "Detection time"), (axes[1], "ots_ms", "Out-of-service time (no leader)")):
        for m, (trials, _) in data.items():
            v = sorted(float(t[key]) for t in trials if t["validity"] == "ok")
            if not v: continue
            y = [(i + 1) / len(v) for i in range(len(v))]
            ax.step(v, y, where="post", color=COLOR[m], lw=2, label=f"{LABEL[m]} (n={len(v)})")
            ax.plot(v, y, "o", color=COLOR[m], ms=4)
        ax.set_title(title); ax.set_xlabel("Time (ms)"); ax.grid(True, color="#e1e0d9", lw=0.8); ax.set_axisbelow(True)
        ax.set_xlim(left=0); ax.legend(fontsize=8, loc="lower right", frameon=False)
    axes[0].set_ylabel("Cumulative probability"); axes[0].set_ylim(0, 1.02)
    title = "Fig 8 - emulated on one host, not AWS (Tokyo, London, Sao Paulo, N. California, Sydney RTTs)"
    if pilot: title = "PILOT, NOT A RESULT - " + title
    fig.suptitle(title, fontsize=10); fig.tight_layout()
    for ext in ("png", "pdf"): fig.savefig(os.path.join(d, f"fig8.{ext}"), dpi=130)
    for m, (trials, clock_info) in data.items():
        for b, n_all, n_kept, steps in clock_info:
            print(f"{b}: clock samples {n_all}, used (exec <= {MAX_EXEC} s) {n_kept}, backward steps > {MAX_BACK} s: {[(round(s[2], 3)) for s in steps]}")

if __name__ == "__main__":
    main()
