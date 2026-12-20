# Known deviations from the paper

Reproduction of Dynatune (IEEE Access 2026, arXiv 2507.15154v2). Each entry below is **documented only, not fixed**, unless it says otherwise. The evidence is in [audit.md](audit.md).

| # | Deviation | Paper | Ours | Where | Expected effect |
|---|---|---|---|---|---|
| 1 | Raft library version | The published fork (0caaad98) pins and vendors `distsys-lab/raft` **4aa4999** (`server/go.mod:82`) | Built against `distsys-lab/raft` **develop @ fc084cf** (2025-08-13, "wip") | Phase 1 build (README "Build") | **Kept on purpose:** Fix-K needs fc084cf, because 4aa4999 has no `K` / `OptimizeHeartbeatInterval` fields and `--heartbeat-k` would be silently ignored. The loss-driven heartbeat formula differs between the two (4aa4999: `ceil(log(1−x)/log p + 1)`; fc084cf: `ceil(log(1−x)/log p)`). At p=0 both give h = rT/2, so Fig 4 is unaffected; packet-loss experiments are affected. |
| 2 | Heartbeat interval divisor | "K = 1 if p=0 … we set h = Et/K", where Et is the follower's randomizedTimeout | h = ⌊rT/(K+1)⌋ | fc084cf `raft.go:2265` (Fix-K path), `raft.go:2279` (Dynatune path; at p=0, `:2270` sets the term to 1, so h = rT/2) | Heartbeats are twice as frequent at p=0. The last heartbeat before a failure is more recent, which we estimate adds about rT/4 (≈50 ms) to detection; we saw +52 ms. |
| 3 | Container resources | 4 cores, 4 GB per container (Xeon Silver 4310) | `--cpus 0.7 -m 1g`, Docker Desktop on a Windows laptop | `harness/cluster.sh:15` | The most likely cause of the roughly doubled election time (OTS − detection) for both Raft and Dynatune: CPU-quota throttling with a 1 ms raft ticker and debug logging. |
| 4 | Failure start time (t0) | Taken from server log files, all on one hardware clock | `t0 = time.time()` on the **Windows host**, taken *before* `docker pause`; end events come from container logs (Docker Desktop VM clock) | `harness/failover.py:93` | Adds the Docker CLI delay plus any Windows-to-VM clock offset to every detection and OTS value. |
| 5 | Observation window | Not stated | 6 s paused, then unpause, then read logs; slower failovers are cut off | `harness/failover.py:95` | Dynatune run **950** ("no election seen", leader n1) is a cut-off run and **not a valid measurement**. It is excluded from the 999 valid Dynatune rows; the true tail is slightly heavier than reported. |
| 6 | Missing Fig 4 pipeline scripts | — | The scripts that produced `results/fig4/` are **not in the repo** (see the list below) | `results/fig4/progress.log` | Fig 4 cannot be regenerated from the repo as is. The data itself is valid. |
| 7 | Parameters left to code defaults | PreVote on; h optimized; K computed (Fix-K: K=10) | `--pre-vote` (default `true`), `--optimize-heartbeat-interval` (default `true`), `--heartbeat-k` (default `5`, ignored while optimizing) are **not passed explicitly** | `harness/cluster.sh:14`; fork `server/embed/config.go:512-513, 536` | No effect on Fig 4 today, since the defaults match the paper. They would silently change if the code defaults changed. |
| 8 | Baseline raft library | Baseline is etcd without Dynatune | `etcd-raft` = etcd 3eca40d (the parent of 0caaad98) with **upstream raft eaa6808** (2022), older than the fork's base (v3.6.0-alpha.0); its build is marked dirty | `bin/etcd-raft` (embedded build info) | The baseline differs from Dynatune by more than the Dynatune changes alone. We think it is the correct baseline commit. |

## Missing Fig 4 scripts (item 6)

These were used to produce `results/fig4/` but were never committed. We list them here and have not recreated them:

- **Fig 4 runner:** the PowerShell wrapper that started and stopped the cluster, ran `failover.py 1000 …` per method, checked AC power and wrote `progress.log`.
- **Dynatune resume and merge:** the step that ran `failover.py 654 dynatune-resume.csv` after the AC-power abort at 346 rows, and merged and renumbered it into `results/fig4/dynatune.csv`. `dynatune-resume.csv` is not in the repo either.
- **Fig 4 plot script:** the script that produced `results/fig4/fig4.png` (CDF of detection and OTS).
