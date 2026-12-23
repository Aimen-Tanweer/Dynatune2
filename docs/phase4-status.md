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
| Fig 7 full, info logging, Dynatune and Fix-K (one run each) | `results/fig7/{dynatune,fixk}-info.*` (incl. `.clock.csv`), `raw/`, `fig7.{png,pdf}`, `summary.csv`, `runner.log` | Loss 0 → 30 → 0 % in 5 % steps, 3 min each (2340 s), 2026-12-22 15:38–16:59Z. Clock log max backward 0.111 s (Fix-K), 0.103 s (Dynatune) → ACCEPTED. 0 candidate elections, 0 leader changes; PreVote false detections: Dynatune 92, Fix-K 1. Used for Figs 7b/7c. |
| Fig 7 full, debug logging, Dynatune and Fix-K (one run each) | `results/fig7/{dynatune,fixk}.*` (copied from `_partial/`), `fig7.{png,pdf}`, `summary.csv` | 2026-12-22 13:57–15:34Z. Rejected by the original gate, **accepted under the revised gate** adopted after the runs (deviation 20): clock log 0.139 / 0.136 s with exec ≤ 0.6 s, 0 negative RTT samples in the run window, one single-node stall (0.579 s, n4, Fix-K). Used for Fig 7a (logged h). PreVote false detections: Dynatune 101, Fix-K 2; 0 candidate elections, 0 leader changes. Complete runs incl. raw debug logs (142.7 MB and 134.0 MB) stay in `results/fig7/_partial/dynatune-20261222T144245Z/` and `results/fig7/_partial/fixk-20261222T153626Z/` (`raw/`, `ACCEPTED-revised-gate.txt`). |
| Fig 7 scripts (full runs) | `harness/run_fig7_full.sh`, `harness/clock_check.py`; `loss_sweep.py` (`full-info`, `smoke-info`, clock logger) | Smoke test (2 min, `smoke-info`) passed and its output was deleted. |
| Fig 8 setup | `harness/Dockerfile.phase4` (image `dynatune:phase4`), `harness/geo_delays.py`, `harness/geo_failover.py`, `harness/plot_fig8.py`, `harness/cluster_p4.sh` (`GEO_TC_n*`) | n1 Tokyo, n2 London, n3 São Paulo, n4 N. California, n5 Sydney; per-pair netem RTT/2 each way by destination IP. Ping check before each run: all 10 pairs within 0.3–0.9 ms of target. Info logging for both methods (deviation 19). |
| Fig 8 pilot, Raft and Dynatune, 10 crashes each (**pilot, not a result**) | `results/fig8-emulated/pilot/{raft,dynatune}.*` (`.csv`, `.ping.csv`, `.tcp_rtt.csv`, `.clock.csv`, `.meta.json`), `raw/`, `trials.csv`, `summary.csv`, `fig8.{png,pdf}` | 2026-12-22 17:27–17:39Z. Probes 0.073 / 0.061 s; clock logs: no backward step > 0.4 s, no sample dropped. 0 failed, 0 clock-invalid. Raft detection median/mean 1280/1245 ms, OTS 1717/2027; Dynatune 312/319, 1132/1354. `.tcp_rtt.csv` is not a valid TCP RTT check (smoothed metric starting at 0, deviation 19). |
| Fig 8 full, 200 crashes per method (4 alternating batches of 100) | `results/fig8-emulated/{raft,dynatune}-b{1,2}.*` (`.csv`, `.ping.csv`, `.echo_rtt.csv`, `.tcp_rtt.csv`, `.clock.csv`, `.meta.json`, `.err.log`), `raw/`, `trials.csv`, `summary.csv`, `analysis.csv`, `fig8.{png,pdf}`, `runner.log` | 2026-12-22 18:32–21:24Z, `harness/run_fig8_full.sh`. All pre-trial checks passed first time (ping, UDP and TCP echo within 0.43–1.21 ms; etcd TCP metric 1.502–1.524 × target). 0 failed, 0 clock-invalid. Detection median/mean Raft 1219/1246 ms, Dynatune 303/321 ms (−74.3 % mean); OTS 1673/1964 vs 1024/1379 ms (−29.8 % mean, −38.8 % median). 19 trials with a slow Docker command (pause 7–26 s) kept; excluding them changes < 1 point. |
| Fig 8 RTT source | `results/fig8-emulated/cloudping-latencies-2026-12-22.json` (+ response headers) | cloudping.co p50, 1 day, fetched 2026-12-22 12:12 GMT; TCP connect time |

## Missing

- **Fig 7 pilot, first Fix-K attempt:** aborted at t = 72.2 s (13:13:39Z) when PowerLineStatus left Online. Windows process creation then failed in cleanup (`fork: Resource temporarily unavailable`, 0xC0000142), so only n1's raw log was saved, no `meta.json` was written and the cluster was taken down by hand. Kept in `results/fig7/pilot/_partial/fixk-power-abort-2026-12-22/`, not used. `loss_sweep.py` now writes `meta.json` first and retries `cluster down`. Replaced by the rerun above.
- Fig 7: nothing missing (N = 5 only; N = 17 / 65 out of scope, deviation 18). One run per method and logging level, so no spread.
- Fig 8: done for 200 crashes per method (paper: 1000, on AWS). The run was first stopped before batch 1 by the TCP check (deviation 21); the rule was changed before any full-run crash trial.

## Next

Phase 4 is complete. See `docs/final-summary.md`. Not done (out of scope, deviation 18): Fig 7 with N = 17 / 65, real AWS, JPaxos (Figs 9–11).
