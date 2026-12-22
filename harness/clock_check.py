# Read-only: check <dir>/<run>.clock.csv (VM clock - Windows clock, logged every 2.5 s by loss_sweep.py from the
# dt-clocklog container) for backward steps. ACCEPT only if, inside the gated window (warm-up start t0 - warmup_s to
# the end of the last step), there is no backward step > MAX_BACK (0.4 s, = clock_probe.py / rtt_check.py rule), the
# log covers that window, and the run was not aborted. Steps outside the window (cluster boot, log saving) are printed
# but not gated.
# --max-exec S (revised gate, adopted 2026-12-22 after the Fig 7 debug runs): use only samples whose `docker exec`
# took <= S seconds, and compare each with the previous kept sample. A slow exec runs `date` late inside the call, so
# the offset estimate of that sample is too high and the next normal sample looks like a backward step. Reports how
# many samples were dropped and the longest gap between kept samples. Without --max-exec: original gate (all samples,
# and also fail on any gap > 10 s).
# usage: python harness/clock_check.py [--max-exec S] <dir> <run> [<run> ...]      exit 0 if all ACCEPT, else 1
import csv, json, sys
MAX_BACK, MAX_GAP = 0.4, 10.0
args = sys.argv[1:]; max_exec = None
if args and args[0] == "--max-exec": max_exec = float(args[1]); args = args[2:]
root, ok_all = args[0], True
for run in args[1:]:
    meta = json.load(open(f"{root}/{run}.meta.json"))
    rows = [(float(r["t_host_rel_s"]), float(r["offset_vm_minus_host_s"]), float(r["exec_rtt_s"]))
            for r in csv.DictReader(open(f"{root}/{run}.clock.csv"))]
    t0 = meta.get("t0_minus_clock_t_ref_s"); total = meta["total_s"]; warm = meta.get("warmup_s", 0)
    a, b = (t0 - warm, t0 + total) if t0 is not None else (None, None)
    win_all = [r for r in rows if a is not None and a <= r[0] <= b]
    kept = [r for r in rows if max_exec is None or r[2] <= max_exec]
    steps = [(round(tb, 1), round(ob - oa, 3), round(max(ra, rb), 2)) for (ta, oa, ra), (tb, ob, rb) in zip(kept, kept[1:])]
    inwin = [s for s in steps if a is not None and a <= s[0] <= b]
    back_in = [s for s in inwin if s[1] < -0.05]; back_out = [s for s in steps if s not in inwin and s[1] < -0.05]
    win_kept = [r for r in kept if a is not None and a <= r[0] <= b]
    gap_list = [tb - ta for (ta, _, _), (tb, _, _) in zip(win_kept, win_kept[1:])]
    longest = max(gap_list) if gap_list else float("inf")
    maxback = max([0.0] + [-s[1] for s in inwin])
    covered = bool(win_kept) and a is not None and rows[0][0] <= a + 2.5 and rows[-1][0] >= b
    print(f"=== {run}: samples={len(rows)}, gated window {a:.1f}..{b:.1f}s (warm-up + run) covered={covered}"
          + (f"; --max-exec {max_exec}s: dropped {len(win_all) - len(win_kept)} of {len(win_all)} in window" if max_exec is not None else "")
          + f"; longest gap between used samples {longest:.1f}s")
    print(f"    in window, backward steps >0.05 s (t_s, step_s, exec_rtt_s): {back_in[:15]}{' ...' if len(back_in) > 15 else ''}  max backward={maxback:.3f}s")
    print(f"    outside window (not gated): {back_out[:10]}{' ...' if len(back_out) > 10 else ''}")
    ok = covered and maxback <= MAX_BACK and meta.get("aborted") is None and (max_exec is not None or longest <= MAX_GAP)
    ok_all &= ok
    print(f"    CLOCK ACCEPT {run}" if ok else f"    CLOCK REJECT {run} (need coverage, max backward <= {MAX_BACK} s in window, not aborted)")
sys.exit(0 if ok_all else 1)
