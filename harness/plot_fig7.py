# usage: python harness/plot_fig7.py <dir> [--pilot]
# Reads <dir>/{dynatune,fixk}[-info]{.csv,.stats.csv,.events.csv,.schedule.csv,.meta.json} from loss_sweep.py:
# panel (a) h from the debug runs, panels (b)/(c) CPU and network from the -info runs when present. Writes
# <dir>/fig7.{png,pdf} plus <dir>/summary.csv (one row per method x loss step). Also summarises
# <dir>/{dynatune,fixk}-info0.* (0 % loss, info logging) if present, for the logging-overhead check.
# Panels share the time axis: loss setting, (a) h, (b) CPU, (c) network I/O (rx+tx, paper: "combined values of
# input and output"). CPU and network come from the exact in-container counters (cgroup cpu.stat, eth0 bytes),
# sampled every 5 s; docker stats CPUPerc is kept in .stats.csv for comparison.
# Leader = node in the leader role at each sample; follower = lowest-numbered node that was not leader at t0.
# Each step's summary skips its first 10 s so counters reflect the new setting.
import csv, json, os, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt

COLOR = {"dynatune": "#2a78d6", "fixk": "#eb6834"}; LABEL = {"dynatune": "Dynatune", "fixk": "Fix-K (K=10)"}
names = [f"n{i}" for i in range(1, 6)]; SETTLE_S = 10
def num(v):
    try: return float(v)
    except (TypeError, ValueError): return None

def load(d, run):
    base = os.path.join(d, run)
    if not os.path.exists(base + ".csv"): return None
    meta = json.load(open(base + ".meta.json"))
    rows = list(csv.DictReader(open(base + ".csv")))
    stats = list(csv.DictReader(open(base + ".stats.csv")))
    ev = list(csv.DictReader(open(base + ".events.csv")))
    by_t = {}
    for r in stats: by_t.setdefault(float(r["t_s"]), {})[r["node"]] = r
    samples = sorted(by_t.items())
    lead0 = meta.get("leader_at_t0", ""); follower = next(n for n in names if n != lead0)
    # per-interval rates between consecutive samples
    iv = []
    for (ta, a), (tb, b) in zip(samples, samples[1:]):
        dt = tb - ta; rec = {"t": tb, "t0": ta}
        for n in names:
            if n not in a or n not in b: continue
            cu = [num(a[n]["cpu_usage_usec"]), num(b[n]["cpu_usage_usec"])]
            byt = [num(a[n]["rx_bytes"]), num(a[n]["tx_bytes"]), num(b[n]["rx_bytes"]), num(b[n]["tx_bytes"])]
            per = [num(a[n]["nr_periods"]), num(b[n]["nr_periods"]), num(a[n]["nr_throttled"]), num(b[n]["nr_throttled"])]
            uo = [num(a[n]["udp_out"]), num(b[n]["udp_out"])]
            rec[n] = {"role": b[n]["role"],
                      "cpu": (cu[1] - cu[0]) / (dt * 1e6) * 100 if None not in cu else None,
                      "net": ((byt[2] + byt[3]) - (byt[0] + byt[1])) / dt if None not in byt else None,
                      "thr": (per[3] - per[2]) / (per[1] - per[0]) if None not in per and per[1] > per[0] else None,
                      "udp_out": (uo[1] - uo[0]) / dt if None not in uo else None}   # leader: = heartbeats sent (transport.go:251)
        iv.append(rec)
    return {"meta": meta, "rows": rows, "samples": samples, "iv": iv, "events": ev, "follower": follower}

def series(run, who):
    xs, cpu, net = [], [], []
    for rec in run["iv"]:
        node = next((n for n in names if n in rec and rec[n]["role"] == "leader"), None) if who == "leader" else run["follower"]
        if node is None or node not in rec: continue
        xs.append(rec["t"]); cpu.append(rec[node]["cpu"]); net.append(rec[node]["net"])
    return xs, cpu, net

def window_delta(run, a, b, col):
    """sum over nodes of (last - first) counter value for samples with a <= t <= b"""
    inwin = [(t, s) for t, s in run["samples"] if a <= t <= b]
    if len(inwin) < 2: return None
    tot = 0.0
    for n in names:
        v0, v1 = num(inwin[0][1].get(n, {}).get(col)), num(inwin[-1][1].get(n, {}).get(col))
        if v0 is None or v1 is None: return None
        tot += v1 - v0
    return tot

def steps(run):
    ls = run["meta"]["loss_schedule"]; total = run["meta"]["total_s"]
    return [(i, s, (ls[i + 1][0] if i + 1 < len(ls) else total), p) for i, (s, p) in enumerate(ls)]

def summarize(method, run, tag):
    out = []
    for i, s, e, p in steps(run):
        a = s + SETTLE_S
        udp_out, udp_in = window_delta(run, a, e + 3, "udp_out"), window_delta(run, a, e + 3, "udp_in")
        tcp_out, tcp_in = window_delta(run, a, e + 3, "tcp_out_segs"), window_delta(run, a, e + 3, "tcp_in_segs")
        nsent, ndrop = window_delta(run, a, e + 3, "netem_sent_pkt"), window_delta(run, a, e + 3, "netem_dropped")
        retr = window_delta(run, a, e + 3, "tcp_retrans_segs")
        hs, pe, pred, sent = [], [], [], []
        for r in run["rows"]:
            t = float(r["t_s"])
            if not (a <= t <= e): continue
            if num(r["hb_sent_total"]) is not None: sent.append((t, r["leader"], num(r["hb_sent_total"])))
            if not t < e: continue
            hrow = [v for v in (num(r[f"h_to_{n}"]) for n in names) if v is not None]
            hs += hrow
            if hrow: pred.append(sum(1000 / v for v in hrow if v > 0))   # heartbeats/s if 1 tick = 1 ms
            pe += [v for n in names if n != r["leader"] for v in [num(r[f"p_est_{n}"])] if v is not None]
        ivw = [rec for rec in run["iv"] if a <= rec["t0"] and rec["t"] <= e + 3]
        def avg(xs): xs = [x for x in xs if x is not None]; return round(sum(xs) / len(xs), 2) if xs else ""
        lead = [next((rec[n] for n in names if n in rec and rec[n]["role"] == "leader"), {}) for rec in ivw]
        fol = [rec.get(run["follower"], {}) for rec in ivw]
        allcpu = [rec[n]["cpu"] for rec in ivw for n in names if n in rec and rec[n]["cpu"] is not None]
        allthr = [rec[n]["thr"] for rec in ivw for n in names if n in rec and rec[n]["thr"] is not None]
        pre = sum(1 for x in run["events"] if x["event"] == "pre-candidate" and s <= float(x["t_s"]) < e)
        cand = sum(1 for x in run["events"] if x["event"] == "candidate" and s <= float(x["t_s"]) < e)
        newlead = sum(1 for x in run["events"] if x["event"] == "leader" and s <= float(x["t_s"]) < e)
        out.append({"run": tag, "method": method, "step": i, "loss_set_pct": p, "window_s": f"{a:g}-{e:g}",
                    "netem_loss_meas_pct": round(100 * ndrop / (nsent + ndrop), 2) if nsent and ndrop is not None else "",
                    "udp_loss_meas_pct": round(100 * (1 - udp_in / udp_out), 2) if udp_out else "",
                    "tcp_loss_meas_pct": round(100 * (1 - tcp_in / (tcp_out + retr)), 2) if tcp_out and retr is not None else "",   # OutSegs excludes retransmits
                    "udp_out_dgrams": int(udp_out) if udp_out is not None else "", "tcp_out_segs": int(tcp_out) if tcp_out is not None else "",
                    "tcp_retrans_segs": int(retr) if retr is not None else "",
                    "p_est_followers_mean_pct": round(100 * sum(pe) / len(pe), 2) if pe else "",
                    "hb_per_s_logged": round((sent[-1][2] - sent[0][2]) / (sent[-1][0] - sent[0][0]), 2)
                        if len(sent) > 1 and sent[0][1] == sent[-1][1] and sent[-1][0] > sent[0][0] else "",
                    "hb_per_s_from_h": avg(pred),
                    "leader_udp_out_per_s": avg(x.get("udp_out") for x in lead),
                    # per-follower interval: harmonic mean of logged h (ticks) vs measured from the leader's UDP send rate
                    "h_harmonic_ms": round(4000 / avg(pred), 1) if pred else "",
                    "hb_interval_measured_ms": round(4000 / avg(x.get("udp_out") for x in lead), 1)
                        if avg(x.get("udp_out") for x in lead) not in ("", 0) else "",
                    "h_mean_ms": avg(hs), "h_min_ms": min(hs) if hs else "", "h_max_ms": max(hs) if hs else "",
                    "cpu_leader_pct": avg(x.get("cpu") for x in lead), "cpu_follower_pct": avg(x.get("cpu") for x in fol),
                    "cpu_max_any_node_pct": round(max(allcpu), 1) if allcpu else "",
                    "throttled_frac_max": round(max(allthr), 3) if allthr else "",
                    "net_leader_Bps": avg(x.get("net") for x in lead), "net_follower_Bps": avg(x.get("net") for x in fol),
                    "precandidate_false_detections": pre, "candidate_elections": cand, "new_leaders": newlead})
    return out

def main():
    d = sys.argv[1]; pilot = "--pilot" in sys.argv
    runs = {m: load(d, m) for m in ("dynatune", "fixk")}          # debug logging: h (and the RTT clock gate)
    runs = {m: r for m, r in runs.items() if r}
    info = {m: load(d, f"{m}-info") for m in ("dynatune", "fixk")}  # info logging: CPU and network, if present
    info = {m: r for m, r in info.items() if r}
    summary = []
    for m, r in runs.items(): summary += summarize(m, r, m)
    for m, r in info.items(): summary += summarize(m, r, f"{m}-info")
    for m in ("dynatune", "fixk"):
        r = load(d, f"{m}-info0")
        if r: summary += summarize(m, r, f"{m}-info0")
    if summary:
        with open(os.path.join(d, "summary.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(summary[0].keys())); w.writeheader(); w.writerows(summary)
    if not runs and not info: return
    res = info if info else runs; res_level = "info" if info else "debug"
    fig, axes = plt.subplots(4, 1, figsize=(9, 10.5), sharex=True, gridspec_kw={"height_ratios": [0.6, 1.4, 1.4, 1.4]})
    ax0, ax_h, ax_c, ax_n = axes
    any_run = next(iter((runs or info).values()))
    ls = any_run["meta"]["loss_schedule"]; total = any_run["meta"]["total_s"]
    ax0.step([s for s, _ in ls] + [total], [p for _, p in ls] + [ls[-1][1]], where="post", color="#52514e", lw=2)
    ax0.set_ylabel("Loss set (%)"); ax0.set_ylim(-2, 34)
    def events(ax_list, r, c):
        for x in r["events"]:
            if x["event"] in ("pre-candidate", "candidate") and float(x["t_s"]) >= 0:   # dotted = PreVote false detection / election
                for a in ax_list: a.axvline(float(x["t_s"]), color=c, lw=0.8, alpha=0.6, ls=":")
    for m, r in runs.items():
        c = COLOR[m]
        t = [float(x["t_s"]) for x in r["rows"]]
        hv = [[num(x[f"h_to_{n}"]) for n in names if num(x[f"h_to_{n}"]) is not None] for x in r["rows"]]
        mean = [sum(v) / len(v) if v else float("nan") for v in hv]
        ax_h.fill_between(t, [min(v) if v else float("nan") for v in hv], [max(v) if v else float("nan") for v in hv], color=c, alpha=0.18, lw=0)
        ax_h.plot(t, mean, color=c, lw=2, label=f"{LABEL[m]} (mean over followers; band = min-max)")
        events([ax_h], r, c)
    if not runs:
        ax_h.text(0.5, 0.5, "no accepted debug-logging run (h is logged only at debug level)",
                  ha="center", va="center", transform=ax_h.transAxes, color="#52514e", fontsize=9)
    for m, r in res.items():
        c = COLOR[m]
        for who, ls_ in (("leader", "-"), ("follower", "--")):
            xs, cpu, net = series(r, who)
            lab = f"{LABEL[m]} {who}" + (f" ({r['follower']})" if who == "follower" else "")
            ax_c.plot(xs, [v if v is not None else float("nan") for v in cpu], color=c, ls=ls_, lw=2, label=lab)
            ax_n.plot(xs, [v / 1e3 if v is not None else float("nan") for v in net], color=c, ls=ls_, lw=2, label=lab)
        events([ax_c, ax_n], r, c)
    ax_c.axhline(70, color="#898781", lw=1, ls="-."); ax_c.text(total, 70, " 0.7 CPU limit", va="center", fontsize=8, color="#52514e")
    ax_h.set_ylabel("(a) heartbeat interval h (ms)\n[debug-logging runs]")
    ax_c.set_ylabel(f"(b) CPU (% of one core)\n[{res_level}-logging runs]")
    ax_n.set_ylabel(f"(c) net I/O rx+tx (kB/s)\n[{res_level}-logging runs]")
    ax_c.set_ylim(0, 80); ax_n.set_xlabel("Elapsed Time (s)")
    for a in axes: a.grid(True, color="#e1e0d9", lw=0.8); a.set_axisbelow(True)
    ax_n.set_ylim(0, ax_n.get_ylim()[1] * 1.35)   # headroom so the legend sits above the data
    if runs: ax_h.legend(fontsize=7.5, loc="upper right", frameon=False)
    ax_n.legend(fontsize=7.5, loc="upper left", ncol=2, frameon=False)
    ax_c.legend(fontsize=7.5, loc="upper left", bbox_to_anchor=(0, 0.85), ncol=2, frameon=False)   # band between data and the limit line
    title = "Fig 7 (N=5, RTT 200 ms) - emulated on one host, 0.7 CPU/container"
    if pilot: title = "PILOT, NOT A RESULT - " + title
    title += "\none run per method and logging level; dotted vertical lines = PreVote false detections (pre-candidate) or elections"
    fig.suptitle(title, fontsize=10); fig.tight_layout()
    for ext in ("png", "pdf"): fig.savefig(os.path.join(d, f"fig7.{ext}"), dpi=130)

if __name__ == "__main__":
    main()
