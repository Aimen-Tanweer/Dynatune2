# usage: python harness/plot_fig5_6.py [fig5|fig6|all]
# Fig 6: reads results/fig6/<config>-<pattern>{.csv,.events.csv,.schedule.csv,.meta.json} from delay_sweep.py
#        and writes fig6a_gradual / fig6b_radical (.png, .pdf) plus summary.csv.
# Fig 5: reads results/fig5/<method>.csv from peak_throughput.py
#        (columns rep, offered_rps, achieved_rps, avg_latency_ms, ...) and writes fig5 (.png, .pdf) plus summary.csv.
# Style follows the paper's figures: RTT red, randomizedTimeout blue, OTS pink shading; Fig 5 Raft blue triangles,
# Dynatune orange circles, shaded band = +/-1 SD of throughput.
import csv, json, os, sys, statistics
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch, Polygon
from matplotlib.lines import Line2D

RED, BLUE, ORANGE, PINK = "#d62728", "#1f77b4", "#ff7f0e", "#e377c2"
CONFIGS = [("dynatune", "Dynatune"), ("raft", "Raft"), ("raft-low", "Raft-Low")]
FIG6 = "results/fig6"; FIG5 = "results/fig5"
plt.rcParams.update({"font.size": 12, "axes.titlesize": 15, "axes.labelsize": 14})

def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f: return list(csv.DictReader(f))
def num(x):
    try: return float(x)
    except (TypeError, ValueError): return None

def ots_intervals(events, t_end):
    """Replay role events; the cluster has a leader iff some node's latest role is leader at the highest term
    seen. Pre-candidate does not raise the term, so a false detection without an election gives no OTS."""
    role, term = {}, {}
    out, start = [], None
    for e in sorted(events, key=lambda e: float(e["t_s"])):
        t = float(e["t_s"]); role[e["node"]] = e["event"]; term[e["node"]] = int(e["term"])
        mx = max(term.values())
        has = any(role[n] == "leader" and term[n] == mx for n in role)
        if not has and start is None: start = t
        if has and start is not None: out.append((start, t)); start = None
    if start is not None: out.append((start, t_end))
    return [(max(a, 0.0), min(b, t_end)) for a, b in out if b > 0 and a < t_end]

def load_run(config, pattern):
    base = f"{FIG6}/{config}-{pattern}"
    if not os.path.exists(base + ".csv"): return None
    meta = json.load(open(base + ".meta.json", encoding="utf-8")) if os.path.exists(base + ".meta.json") else {}
    rows = read_csv(base + ".csv"); ev = read_csv(base + ".events.csv"); sch = read_csv(base + ".schedule.csv")
    t_end = float(rows[-1]["t_s"]) if rows else 0.0
    return {"meta": meta, "rows": rows, "events": ev, "schedule": sch, "t_end": t_end,
            "ots": ots_intervals(ev, t_end)}

def plot_fig6(pattern, tag, summary):
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.6))
    any_data = False
    for ax, (cfg, title) in zip(axes, CONFIGS):
        ax.set_title(title); ax.set_xlabel("Elapsed Time (s)"); ax.set_ylabel("Time (ms)"); ax.grid(True, color="#cccccc", lw=0.8)
        run = load_run(cfg, pattern)
        if run is None:
            ax.text(0.5, 0.5, "no data", ha="center", va="center", transform=ax.transAxes, color="#666666"); continue
        any_data = True
        for a, b in run["ots"]: ax.axvspan(a, b, color=PINK, alpha=0.45, lw=0)
        # RTT as applied (step function, applied times from the schedule log)
        st = [(float(s["t_applied_s"]), float(s["rtt_ms"])) for s in run["schedule"]]
        xs = [t for t, _ in st] + [run["t_end"]]; ys = [r for _, r in st] + [st[-1][1]]
        ax.step(xs, ys, where="post", color=RED, lw=2.5, zorder=3)
        t = [float(r["t_s"]) for r in run["rows"]]; rt = [num(r["rt_third_ms"]) for r in run["rows"]]
        if any(v is not None for v in rt):
            ax.plot(t, [v if v is not None else float("nan") for v in rt], color=BLUE, lw=2.0, zorder=4)
        else:   # baseline etcd-raft does not expose randomizedElectionTimeout: show the theoretical range [Et, 2Et)
            et = run["meta"].get("ET_ms", 1000)
            for y in (et, 2 * et): ax.axhline(y, color=BLUE, lw=1.6, ls="--", zorder=2)
            ax.text(0.02, 0.97, "randomizedTimeout not exposed by binary;\ndashed = theoretical range [Et, 2Et)",
                    transform=ax.transAxes, va="top", fontsize=9, color="#444444")
            ax.set_ylim(0, max(2 * et, max(ys)) * 1.25)   # headroom above 2Et keeps the note clear of the lines
        ax.set_xlim(-0.03 * run["t_end"], run["t_end"] * 1.03); ax.set_ylim(bottom=0)
        summary.extend(summarize(cfg, pattern, run))
    handles = [Line2D([], [], color=RED, lw=2.5, label="RTT"), Line2D([], [], color=BLUE, lw=2.0, label="randomizedTimeout"),
               Line2D([], [], color=BLUE, lw=1.6, ls="--", label="[Et, 2Et) (baseline, not measured)"),
               Patch(color=PINK, alpha=0.45, label="OTS")]
    fig.legend(handles=handles, loc="upper center", ncol=4, frameon=True, fontsize=12)
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    if any_data:
        for ext in ("png", "pdf"): fig.savefig(f"{FIG6}/{tag}.{ext}", dpi=200)
        print(f"wrote {FIG6}/{tag}.png/.pdf")
    plt.close(fig)

def summarize(cfg, pattern, run):
    """Rows (config, pattern, metric, value) used for the paper-vs-ours table."""
    ev = [e for e in run["events"] if float(e["t_s"]) >= 0]
    out = [("false_detections_precandidate", sum(e["event"] == "pre-candidate" for e in ev)),
           ("elections_candidate_terms", len({e["term"] for e in ev if e["event"] == "candidate"})),
           ("leader_changes", sum(e["event"] == "leader" for e in ev)),
           ("ots_intervals", len(run["ots"])),
           ("ots_total_s", round(sum(b - a for a, b in run["ots"]), 3))]
    rows = [(float(r["t_s"]), float(r["rtt_ms"]), num(r["rt_third_ms"])) for r in run["rows"]]
    if any(v is not None for _, _, v in rows):
        for rtt in sorted({r for _, r, _ in rows}):
            v = [x for _, r, x in rows if r == rtt and x is not None]
            if v: out.append((f"rt_third_median_at_rtt{int(rtt)}_ms", round(statistics.median(v), 1)))
        if pattern == "radical":   # re-convergence after 500 -> 50 ms (paper: "roughly 70 s" for the Raft version)
            pre = [x for t, _, x in rows if 30 <= t < 60 and x is not None]
            if pre:
                thr = 1.2 * statistics.median(pre)
                after = [(t, x) for t, _, x in rows if t >= 120]
                conv = next((t for i, (t, _) in enumerate(after)
                             if all(x is not None and x <= thr for _, x in after[i:i + 10]) and len(after[i:i + 10]) == 10), None)
                out.append(("reconvergence_after_drop_s (<=1.2x median of t=30-60s, held 10 s)",
                            round(conv - 120, 1) if conv is not None else "not reached"))
    out.append(("aborted", run["meta"].get("aborted")))
    return [(cfg, pattern, m, v) for m, v in out]

def plot_fig5():
    fig, ax = plt.subplots(figsize=(7.5, 6))
    rows_out = []; any_data = False; peaks = {}
    for method, label, color, marker in [("raft", "Raft", BLUE, "^"), ("dynatune", "Dynatune", ORANGE, "o")]:
        p = f"{FIG5}/{method}.csv"
        if not os.path.exists(p): continue
        by = {}
        for r in read_csv(p):
            if num(r.get("achieved_rps")) is None or num(r.get("avg_latency_ms")) is None: continue
            by.setdefault(int(float(r["offered_rps"])), []).append((float(r["achieved_rps"]), float(r["avg_latency_ms"])))
        loads = sorted(by)
        if not loads: continue
        any_data = True
        m = [statistics.mean(x for x, _ in by[l]) for l in loads]
        s = [statistics.stdev(x for x, _ in by[l]) if len(by[l]) > 1 else 0.0 for l in loads]
        lat = [statistics.mean(y for _, y in by[l]) for l in loads]
        poly = list(zip([a - b for a, b in zip(m, s)], lat)) + list(zip([a + b for a, b in zip(m, s)], lat))[::-1]
        ax.add_patch(Polygon(poly, closed=True, color=color, alpha=0.3, lw=1))
        ax.plot(m, lat, color=color, lw=2.5)
        # each point is the mean over the reps that reached that load (a rep stops after 3 steps without a > 2 % gain),
        # so high-load points can rest on very few reps: label n < 10, hollow marker for n < 5
        n = [len(by[l]) for l in loads]
        for a, c, k in zip(m, lat, n):
            ax.plot(a, c, marker=marker, ms=9, color=color, mfc=color if k >= 5 else "white", mew=2, ls="none")
            if k < 10: ax.annotate(f"n={k}", (a, c), textcoords="offset points", xytext=(6, 6), fontsize=8, color=color)
        ax.plot([], [], color=color, marker=marker, ms=9, lw=2.5, label=label)
        reps = {}
        for r in read_csv(p):
            if num(r.get("achieved_rps")) is not None: reps.setdefault(r["rep"], []).append(float(r["achieved_rps"]))
        peaks[label] = [max(v) for v in reps.values()]
        for l, a, b, c in zip(loads, m, s, lat):
            rows_out.append((method, l, len(by[l]), round(a, 1), round(b, 1), round(c, 1)))
        pk = max(range(len(m)), key=lambda i: m[i])
        print(f"{label}: peak mean throughput {m[pk]:.0f} req/s at offered {loads[pk]} req/s (latency {lat[pk]:.0f} ms)")
    ax.set_xlabel("Average Throughput (req/s)"); ax.set_ylabel("Average Latency (ms)")
    ax.plot([], [], marker="o", ms=9, color="#666666", mfc="white", mew=2, ls="none", label="point from < 5 reps")
    ax.grid(True, color="#dddddd", lw=0.8); ax.legend(loc="upper right", fontsize=11); ax.autoscale_view()
    if peaks:
        txt = "Mean of per-rep peaks (10 reps):\n" + "\n".join(f"{k}: {statistics.mean(v):.0f} ± {statistics.stdev(v):.0f} req/s" for k, v in peaks.items())
        ax.text(0.02, 0.98, txt, transform=ax.transAxes, va="top", fontsize=9,
                bbox=dict(boxstyle="round", facecolor="white", edgecolor="#cccccc"))
    fig.tight_layout()
    if any_data:
        for ext in ("png", "pdf"): fig.savefig(f"{FIG5}/fig5.{ext}", dpi=200)
        with open(f"{FIG5}/summary.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(["method", "offered_rps", "reps", "throughput_mean", "throughput_sd", "latency_mean_ms"]); w.writerows(rows_out)
        print(f"wrote {FIG5}/fig5.png/.pdf and summary.csv")
    plt.close(fig)

if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("fig6", "all"):
        summary = []
        plot_fig6("gradual", "fig6a_gradual", summary); plot_fig6("radical", "fig6b_radical", summary)
        if summary:
            with open(f"{FIG6}/summary.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f); w.writerow(["config", "pattern", "metric", "value"]); w.writerows(summary)
            for r in summary: print(*r, sep=" | ")
    if what in ("fig5", "all"): plot_fig5()
