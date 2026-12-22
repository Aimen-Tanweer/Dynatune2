# Phase 4 status (Figs 7 and 8)

Reproduction of Dynatune (arXiv 2507.15154v2), Phase 4. Part A = Fig 7 (heartbeat interval and resource use under packet loss, Dynatune vs Fix-K). Part B = Fig 8 emulated (Fig 4 failover with AWS-like per-pair delays). Deviation numbers refer to [deviations.md](deviations.md). Status as of 2026-12-22.

## Host change: systemd-timesyncd disabled (clock fix)

Applied 2026-12-22 12:21:33Z. Before the change, both Ubuntu WSL distros ran `systemd-timesyncd` on the WSL2 kernel clock that Docker Desktop shares, next to the Hyper-V TimeSync IC. The Windows Time service (w32time) was not running.

Applied (Ubuntu and Ubuntu-24.04 only; docker-desktop not touched):
```
wsl -d Ubuntu -u root systemctl disable --now systemd-timesyncd
wsl -d Ubuntu-24.04 -u root systemctl disable --now systemd-timesyncd
```
**Undo:**
```
wsl -d Ubuntu -u root systemctl enable --now systemd-timesyncd
wsl -d Ubuntu-24.04 -u root systemctl enable --now systemd-timesyncd
```
Probes after the change (`harness/clock_probe.py 0.4`, 100 s each): max backward step 0.097, 0.181 and 0.061 s, all PASS. Probe 2 still showed steps about every 29 s (inferred: timesyncd was not the only cause). Later probes before each run: 0.026 s (Dynatune pilot), 0.095 s (aborted Fix-K attempt), 0.088 s (Fix-K pilot rerun), 0.016 s (dynatune-info0), 0.038 s (fixk-info0).

## Done

| Item | Files | Notes |
|---|---|---|
| Fig 6 Dynatune gradual (rerun) | `results/fig6/dynatune-gradual.*`, `raw/dynatune-gradual-n1..5.log.gz`, re-plotted `fig6a_gradual.*`, `summary.csv` | `rtt_check`: 0 negative of 70,992 RTT samples, no clock step → ACCEPT. 2 PreVote false detections, 0 elections, 0 OTS. Third-smallest timeout median 104 ms at RTT 50, 351 ms at RTT 200. The earlier rejected run is still in `results/fig6/_partial/`. |
| Fig 7 scripts | `harness/cluster_p4.sh`, `harness/loss_sweep.py`, `harness/plot_fig7.py` | Every flag explicit; Fix-K = `--optimize-heartbeat-interval=false --heartbeat-k 10` |
| Fig 7 pilot, Dynatune and Fix-K (**pilot, not a result**) | `results/fig7/pilot/{dynatune,fixk}.*`, `raw/`, `fig7.{png,pdf}`, `summary.csv` | 0/15/30 % loss, 1 min each. `rtt_check`: ACCEPT for both (0 negative of 6,190 and of 16,684). Fix-K rerun 2026-12-22 13:32Z on stable AC, no data from the aborted run used. |
| Info-logging check (0 % loss, 1 min) | `results/fig7/pilot/{dynatune,fixk}-info0.*` | `rtt_check` ACCEPT, but info logging has no RTT lines, so only probes guard these runs. Leader CPU debug → info: 18.9 → 13.5 % (Dynatune), 25.6 → 17.1 % (Fix-K). Leader heartbeat rate: 18.2 → 22.9 /s and 94.8 → 134.4 /s (deviation 17). |
| Fig 8 RTT source | `results/fig8-emulated/cloudping-latencies-2026-12-22.json` (+ response headers) | cloudping.co p50, 1 day, fetched 2026-12-22 12:12 GMT; TCP connect time |

## Missing

- **Fig 7 pilot, first Fix-K attempt:** aborted at t = 72.2 s (13:13:39Z) when PowerLineStatus left Online. Windows process creation then failed in cleanup (`fork: Resource temporarily unavailable`, 0xC0000142), so only n1's raw log was saved, no `meta.json` was written and the cluster was taken down by hand. Kept in `results/fig7/pilot/_partial/fixk-power-abort-2026-12-22/`, not used. `loss_sweep.py` now writes `meta.json` first and retries `cluster down`. Replaced by the rerun above.
- Fig 7 full runs (Step 3) and all of Part B (Step 4): not started.

## Next

1. Step 3 full runs after approval, recommended as a debug + info pair per method (four runs, about 2 h 50 min), each with a probe before and `rtt_check` after:
   `python harness/loss_sweep.py <method> full results/fig7/<method>.csv` (debug: Fig 7a h, RTT clock gate), and an info-logging full run for Figs 7b/7c (needs a `full-info` schedule in `loss_sweep.py`).
2. Part B after approval: `dynatune:phase4` image (adds iputils-ping), per-pair delays, 20-crash pilot, then 200 per method in batches of 100.
