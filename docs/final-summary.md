# Final summary: reproducing Dynatune (arXiv 2507.15154v2)

We reproduced the evaluation of Dynatune (Shiozaki & Nakamura) with the authors' etcd fork (0caaad98, raft library fc084cf) in 5 Docker containers on one Windows laptop (Docker Desktop, WSL2), using `tc netem` for delay and loss. Every difference from the paper is listed in [deviations.md](deviations.md) (rows 1–21). Status files: [phase3-status.md](phase3-status.md), [phase4-status.md](phase4-status.md).

## Results at a glance

| Figure | What it tests | Our main result | Paper | Matches? |
|---|---|---|---|---|
| Fig 4 | Leader failover, RTT 100 ms, 1000 failures | Detection 1194 → 310 ms (−74 %), OTS 1654 → 1341 ms (−19 %) | 1171 → 258 ms (−78 %), 1420 → 777 ms (−45 %) | Detection yes; OTS gain much smaller |
| Fig 5 | Peak throughput, RTT 100 ms | Mean of per-rep peaks: Raft 2434 ± 158, Dynatune 2142 ± 168 req/s (−12 %) | 10541 / 10945 req/s | No (host-limited) |
| Fig 6 | Adapting to RTT changes | Dynatune's timeout tracks RTT (gradual: 104 ms at RTT 50, 351 ms at RTT 200; radical: re-converges in 87 s), 0 elections; Raft-Low loses its leader | Same pattern, re-convergence ~70 s | Yes, qualitatively |
| Fig 7 | Heartbeat interval and cost under 0–30 % loss (N = 5) | Dynatune's h falls 160 → 49 ms and back; Fix-K mostly 28–30 ms; Fix-K uses 3.4× the leader bandwidth at 0 % loss; leader CPU within 3.1 points, no consistent winner; 0 elections | Same h and bandwidth pattern; Dynatune < half Fix-K's CPU at low loss | h, bandwidth, elections yes; CPU no |
| Fig 8 | Geo-distributed failover (5 AWS regions) | Emulated: detection 1246 → 321 ms (−74.3 %), OTS 1964 → 1379 ms (−29.8 %), 200 crashes per method | −81 % / −33 % on real AWS | Yes, close |
| Figs 9–11 | JPaxos port; Fig 7 with N = 17 / 65 | Not run (out of scope) | — | — |

## Per figure

### Fig 4: leader failover (RTT 100 ms)
- **Result:** 1000 failures per method. Mean detection Raft 1194 ms, Dynatune 310 ms (−74 %). Mean OTS 1654 vs 1341 ms (−19 %).
- **Versus the paper:** detection matches (paper −78 %). OTS improves much less (paper −45 %), because elections take about twice as long as in the paper for both methods (461 / 1031 ms vs 249 / 519 ms).
- **Limits:**
  - 0.7 CPU per container instead of 4 cores, plus debug logging. This is the likely cause of the slow elections (deviation 3).
  - Fig 4 was run before the clock problem was found, and its raw logs were not kept, so clock steps can't be ruled out (deviation 13).
  - The Fig 4 runner and plot scripts are missing (deviation 6).

### Fig 5: peak throughput
- **Result:** both servers saturate at about 2.1–2.4k req/s. Over the 10 reps, Dynatune's mean peak is 12 % below Raft's (2142 ± 168 vs 2434 ± 158 req/s).
- **Reading the graph:** each point is the mean over the reps that reached that offered load. Nine of Dynatune's ten reps stopped at 6000–9000 req/s offered; the Dynatune points from 10000 to 16000 come from one rep and reach 2255–2339 req/s, level with Raft's best point (2349, 6 reps). The curves therefore look about equal at the top. The figure now labels each point with its rep count and marks points from fewer than 5 reps as hollow.
- **Versus the paper:** does not match. The paper reports 10.5k and 10.9k, with Dynatune 3.8 % above Raft.
- **Limits:** the CPU quota and debug logging cap throughput (deviation 3). The client is rate-limited, not truly open-loop (deviation 10).

### Fig 6: RTT fluctuation
- **Result:**
  - Dynatune's third-smallest randomized timeout follows the RTT in both patterns, with 0 elections and 0 OTS.
  - Raft (default timeout) also has 0 elections.
  - Raft-Low (1/10 timeouts) loses its leader: 691 s of OTS in the gradual pattern, and one 60.4 s outage in the radical pattern (paper: 60–120 s).
- **Versus the paper:** matches qualitatively. Dynatune re-converges in 87 s after the radical drop; the paper shows about 70 s.
- **Limits:**
  - The baseline binary does not expose its timeout, so the Raft panels show only the theoretical range (deviation 9).
  - The gradual Dynatune run was accepted only after disabling `systemd-timesyncd` in two WSL distros, which removed VM clock steps (deviation 13).

### Fig 7: packet loss (N = 5, RTT 200 ms, 0 → 30 → 0 %)
- **Result:** one run per method and logging level. Panel (a) comes from the debug-logging runs, panels (b) and (c) from the info-logging runs.
  - **h:** Dynatune's logged h goes 160 → 104 → 83 → 67 → 58 → 54 → 49 ms as loss rises, and back to 154 ms. Fix-K stays at 28–30 ms, except 41 and 46 ms in the 10 % and 5 % steps on the way down, when some followers' timeouts rose for a while.
  - **h in real time:** with info logging, the measured heartbeat interval is within 18 % of the logged h (harmonic mean) at every step: Dynatune +0.7 to +18.1 %, Fix-K −8.5 to +11.7 %.
  - **Bandwidth (leader, info runs):** 9.4 vs 32.0 kB/s at 0 % loss. Fix-K shows the paper's "valley" (down to 20.8 kB/s at 30 %).
  - **CPU (leader, info runs):** Dynatune 16.7 %, Fix-K 18.3 % at the start (0 % loss). On the way up to 30 % loss, Dynatune was up to 1.1 points higher; on the way back down, Fix-K was 0.5–3.1 points higher. All values are 16.7–20.0 %.
  - **Elections:** 0 candidate elections and 0 leader changes. PreVote false detections: Dynatune 92–101, Fix-K 1–2.
- **Versus the paper:** h adaptation, the bandwidth gap and its valley, and "no unnecessary elections" all match. The CPU saving does not: the paper has Dynatune below half of Fix-K's CPU at low loss.
- **Limits:**
  - N = 5 only.
  - 0.7 CPU instead of 2 cores, so the CPU scale tops out at 70 %.
  - Fix-K's h = rT/11, not the paper's Et/10 (deviation 14).
  - Debug logging slows heartbeats to 0.48–0.71× of what h predicts in the full runs (0.61–0.74× in the pilot; deviation 17).
  - **The two debug runs were accepted only under a clock gate revised after the runs** (deviation 20). The original gate was fooled by slow `docker exec` calls. The revision was applied to every run, and the rejected Fig 6 run still fails under it.

### Fig 8: geo-distributed failover, emulated
- **Result:**
  - **Scale:** 200 crashes per method, in 4 alternating batches. 0 failed and 0 clock-invalid trials.
  - **Detection:** median 1219 → 303 ms, mean 1246 → 321 ms, −74.3 % (95 % CI −75.4 to −73.0 %).
  - **OTS:** median 1673 → 1024 ms (−38.8 %), mean 1964 → 1379 ms (−29.8 %, CI −37.1 to −22.0 %).
  - **Batches agree:** detection medians are 1200 / 1226 ms (Raft) and 297 / 304 ms (Dynatune).
  - **Per leader region:** detection improves 66–78 % and mean OTS 13–40 % for every leader region. Region-weighted: −74.5 % and −28.5 %.
- **Versus the paper:** close (paper −81 % detection, −33 % OTS).
- **Where Dynatune loses:**
  - 52 of 200 Dynatune trials had a longer OTS than Raft's median (1673 ms). In 49 of those 52, the logs show a split vote: two or more candidates in a term that elected no leader, followed by another election round.
  - Split votes overall: 70 of 200 Dynatune trials vs 34 of 200 Raft trials. They are most common when the N. California leader fails (27 of 39 trials). That's consistent with the paper's note that Dynatune falls back to default timeouts once an election starts.
- **Limits:**
  - One host, not AWS: no WAN jitter, loss or asymmetry; one clock; 0.7 CPU.
  - RTTs are cloudping p50 TCP-connect times from one day.
  - 200 crashes instead of 1000.
  - Info logging, where Fig 4 used debug.
  - 19 trials ran with a slow Docker command (pause of 7–26 s). They are kept, and excluding them changes the result by less than 1 point.

## Main limitations across the whole reproduction
1. **One laptop, not dedicated servers.** 0.7 CPU per container and Docker Desktop's VM. This most likely explains the slow elections (Figs 4, 8 OTS), the low throughput (Fig 5) and the missing CPU saving (Fig 7).
2. **VM clock.** WSL2's clock was stepped back about every 30 s. We found two `systemd-timesyncd` instances fighting the Hyper-V time sync, disabled them, and gated the Fig 6 Dynatune runs and every Phase 4 run (Figs 7, 8) on clock checks (deviations 13, 20). Fig 4, Fig 5 and the Fig 6 Raft runs predate this.
3. **Code vs paper.** The code sends heartbeats at rT/(K+1), where the paper says Et/K (deviations 2, 14). We used the authors' newer raft commit, fc084cf, which Fix-K needs (deviation 1).
4. **Gates changed during the work.** The clock gate (deviation 20) was revised after the Fig 7 runs. The Fig 8 TCP check (deviation 21) was revised before any full-run trial. Both changes are documented with their reasons. The clock-gate change was checked against a control (the rejected Fig 6 run still fails under it); the TCP change is backed by direct TCP and UDP echo measurements for every batch.
5. **Out of scope:** Fig 7 with N = 17 / 65, real AWS, JPaxos (Figs 9–11) (deviation 18).
