# Phase 3 status (Fig 5 and Fig 6)

Reproduction of Dynatune (arXiv 2507.15154v2), Phase 3: Fig 6 (delay sweep, no client load) and Fig 5 (peak throughput at RTT 100 ms). Deviation numbers refer to [deviations.md](deviations.md). Status as of 2026-12-22. **Fig 6 is complete: 6/6 runs valid.**

## Done and valid

| Item | Files | Notes |
|---|---|---|
| Fig 6 Dynatune radical | `results/fig6/dynatune-radical.*`, `raw/dynatune-radical-n1..5.log.gz` | Pilot run on AC. Passes the clock acceptance rule (11 negative RTT samples, largest clock step 0.379 s). 5 pre-candidate false detections, 0 elections, 0 OTS, re-convergence 87 s (paper: about 70 s). Small bumps at t = 16, 46, 224 s from clock steps (deviation 13). |
| Fig 6 Dynatune gradual | `results/fig6/dynatune-gradual.*`, `raw/dynatune-gradual-n1..5.log.gz` | Rerun 2026-12-22 (t0 12:27:22Z), after systemd-timesyncd was disabled in both Ubuntu WSL distros (deviation 13, `docs/phase4-status.md`). Three probes passed beforehand (max backward 0.097 / 0.181 / 0.061 s). `rtt_check`: 0 negative of 70,992 RTT samples, no clock step → ACCEPT. 2 pre-candidate false detections, 0 elections, 0 OTS. Third-smallest timeout median 104 ms at RTT 50, 351 ms at RTT 200. |
| Fig 6 Raft gradual and radical | `results/fig6/raft-{gradual,radical}.*` + raw logs | 0 elections, 0 OTS in both. The timeout curve is not observable for etcd-raft (deviation 9); the plot shows the dashed [Et, 2Et) range. |
| Fig 6 Raft-Low gradual and radical | `results/fig6/raft-low-{gradual,radical}.*` + raw logs | Gradual: 362 OTS intervals totalling 691 s, at about t = 570–1290 s. Radical: one 60.4 s OTS during the 500 ms phase (paper: 60–120 s). |
| Fig 6 plots and summary | `results/fig6/fig6a_gradual.{png,pdf}`, `fig6b_radical.{png,pdf}`, `summary.csv` | Re-plotted 2026-12-22 with the accepted Dynatune gradual run; Fig 6a's Dynatune panel tracks RTT. |
| Fig 5, Raft and Dynatune ×10 | `results/fig5/{raft,dynatune}.csv`, `fig5.{png,pdf}`, `summary.csv` | Mean of per-rep peaks: Raft 2434 ± 158, Dynatune 2142 ± 168 req/s (paper: 10541 / 10945). Latency at 1000 req/s: 213 / 249 ms (paper floor: about 185 ms). Causes in deviations 3 and 10. |

## Missing

- Nothing for Fig 6. The first Dynatune gradual run (rejected: 207 negative RTT samples from Docker VM clock steps, deviation 13) is kept for reference in `results/fig6/_partial/` (data files and `raw/`); it was replaced by the accepted rerun above.

## Retry procedure for Dynatune gradual

Used for the accepted 2026-12-22 rerun; kept for reproducibility.

Run from the repo root in Git Bash, on AC power (`delay_sweep.py` aborts if PowerLineStatus leaves Online). Make sure no other run is using n1–n5 or dtnet.

1. **Probe the clock (gate).**
   `python harness/clock_probe.py 0.4`
   It runs 100 s in a throwaway `dt-clockprobe` container. Continue only on `PROBE PASS` (no backward step > 0.4 s). On `PROBE FAIL`, retry at most twice, then stop and record the probe numbers in row 13.
2. **Run.**
   `python harness/delay_sweep.py dynatune gradual results/fig6/dynatune-gradual.csv`
   This takes about 32 min, on a fresh cluster, and writes the `.csv`, `.events.csv`, `.schedule.csv`, `.meta.json`, `.csv.err.log` files and `results/fig6/raw/dynatune-gradual-n1..5.log.gz`. Check that `meta.json` has `"aborted": null`.
3. **Accept or reject.**
   `python harness/rtt_check.py results/fig6 dynatune-gradual`
   Accept only on `ACCEPT` (≤ 11 negative RTT samples and no clock step > 0.4 s). On `REJECT`, move all of the run's files, including its raw logs, to a new folder such as `results/fig6/_partial/retry-<date>/` so the earlier rejected run is not overwritten, and stop.
4. **Re-plot.**
   `python harness/plot_fig5_6.py fig6`
   This regenerates `fig6a_gradual`, `fig6b_radical` and `summary.csv`. Check that the Dynatune panel tracks RTT.
5. **Update deviation 13** with the probe result, the `rtt_check` numbers and whether the run was accepted. Then run `harness/cluster.sh` with `down` and confirm that n1–n5 and dtnet are gone.

## Scripts

| Script | Purpose |
|---|---|
| `harness/delay_sweep.py` | One Fig 6 run (config × pattern) |
| `harness/peak_throughput.py` | Fig 5 load steps, ×N reps |
| `harness/plot_fig5_6.py` | Plots and `summary.csv` for both figures |
| `harness/run_phase3.sh` | The full sequence that produced the current results |
| `harness/clock_probe.py` | VM clock gate |
| `harness/rtt_check.py` | Clock and negative-RTT acceptance check on raw logs |
| `bin/benchmark` | etcd `tools/benchmark` from 3eca40d, for Fig 5 |
