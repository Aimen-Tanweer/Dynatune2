# Live demo: Raft vs Dynatune leader failure

Two real 5-node etcd clusters in Docker. One runs plain Raft and one runs Dynatune. A web page on your laptop shows both. You pause a cluster's leader, and the page shows how long the followers take to notice (detection) and how long the cluster has no leader (out of service).

The demo uses the same setup as our experiments:
- image `dynatune:local` and the same binaries (the hashes are checked);
- the etcd flags of `harness/cluster.sh`, with debug logging;
- 0.7 CPU and 1 GB per node, and 100 ms RTT (`tc netem` 50 ms on each node);
- the timing of `harness/failover.py`;
- the clock check of `harness/plot_fig8.py` (deviation 20).

It works offline once the image is built. Nothing outside `demo/` is changed.

## Before class (once)

Run all commands in **Git Bash**, from the repo folder. Docker Desktop must be running, and the laptop must be on AC power.

```bash
bash demo/demo.sh check      # about 40 s: Docker, image, hashes, free names/subnets/port, AC power, 30 s clock probe
```
Every line must say `OK`. A `NOTE` about other containers is only information: the demo never touches them.

## In class

| Step | Command or button | Say this |
|---|---|---|
| 1 | `bash demo/demo.sh up` (about 25 s) | "I am starting two real five-server clusters, one with normal Raft and one with Dynatune." |
| 2 | `bash demo/demo.sh open` | "Each box is a real server; yellow is the leader, blue are followers." |
| 3 | Point at the two timeout lines | "Raft waits one to two seconds before it suspects a dead leader; Dynatune measured the network and waits only about 200 ms." |
| 4 | **Write course=PDC**, then **Read course** | "I store a value, and every server returns it, so all five copies agree." |
| 5 | **Fail Raft leader** | "I freeze the Raft leader now; the timer runs until a follower notices." |
| 6 | Wait for the result | "Raft needed over a second to notice, and here is the new leader and the total time without a leader." |
| 7 | **Read course** (old leader still paused) | "The leader is down, but the data is still there." |
| 8 | **Recover** | "I unfreeze the old leader, and it comes back as a follower, not as the leader." |
| 9 | Page switches to Dynatune on its own | "Now Raft stops and Dynatune starts, so the two never compete for the laptop's CPU." |
| 10 | **Write course=PDC**, then **Fail Dynatune leader** | "Same failure on Dynatune: it notices in about a third of a second." |
| 11 | **Recover**, then repeat steps 5–10 | "Each trial goes into the table; compare the averages with our earlier 1000-trial results on the right." |
| 12 | `bash demo/demo.sh down` | "That removes only the demo's containers and networks." |

**Fail** is enabled only when the cluster is healthy. That means all 5 nodes answer and agree on one leader, the leader has held for 3 s and the old leader has rejoined as a follower. For Dynatune, every follower must also have adapted its timeout again. After Recover there is also an 8 s settle time, as in the experiments. The grey line next to the buttons says what the page is waiting for.

If the page fails, use the terminal backup. It runs the same failover with the same measurement:

```bash
bash demo/demo.sh terminal          # press Enter to fail, Enter to recover; Ctrl+C to stop
```

## Why one cluster at a time

Before building the page, we checked whether the laptop can run all 10 nodes without changing the results (`bash demo/demo.sh compare --n 10`). Each mode got 10 failovers per method, with the same fail, measure and recover cycle as the page:

| | side by side (10 nodes) | one cluster at a time | earlier 1000 trials |
|---|---|---|---|
| Raft detection | 1454 ± 135 ms | 1169 ± 149 ms | 1193 ms |
| Raft out of service | 1689 ± 147 ms | 1397 ± 184 ms | 1654 ms |
| Dynatune detection | 530 ± 174 ms | 365 ± 72 ms | 310 ms |
| Dynatune out of service | 1723 ± 1203 ms | 1030 ± 481 ms | 1341 ms |

Side by side made detection 285 ms slower for Raft (permutation p = 0.001) and 165 ms slower for Dynatune (p = 0.007). Each `docker pause` took a median of about 330 ms side by side, against 113 ms (Raft alone) and 220 ms (Dynatune alone). So the leaders froze later after the start time t0, and the clock offset between the Docker VM and Windows was larger under load. One-at-a-time agrees with the earlier 1000-trial means, so **one cluster at a time is the default**.

In this mode the two clusters take turns. While Raft is measured, Dynatune is stopped (its data stays on disk), and the other way round. After **Recover**, the page stops the cluster that just finished and starts the other one. A trial number pairs Raft's n-th failure with Dynatune's n-th failure.

To show both clusters live at the same time anyway: `bash demo/demo.sh up --side-by-side`. The page then has one **Fail both leaders** button. It pauses both leaders at the same instant, and each side is timed from its own pause. The page footer warns that the numbers are inflated.

## How the numbers are measured

- **Start time t0:** Windows host time just before `docker pause <leader>`, as in `failover.py`.
- **Detection:** the earliest "is starting a new election" in a follower's log.
- **Out of service:** the earliest "became leader at term" in a follower's log.
- **Final numbers:** after a 6 s window, both times are read back with `docker logs --since t0`. They come from log timestamps, never from the page's timer. The page timer is only a visual, and it stops when the first election line arrives from the log stream.
- **Failed trials:** if nothing happens within the 6 s window, the trial shows **FAILED** in red. This window is the experiments' cut-off.
- **Clock check:** a small `pdc-demo-clock` container logs the Docker VM clock against the Windows clock every 2.5 s. A trial is **invalid** if a backward clock step > 0.4 s overlaps it. Only samples whose `docker exec` took ≤ 0.6 s are used. Trials on battery are also invalid. Invalid trials stay in the table, marked red, and are left out of the averages.
- **Dynatune's timeout:** each follower's latest `randomizedElectionTimeout` from its own log. The page shows the lowest one. Raft's binary does not expose its timeout, so the page shows the configured range, 1000–2000 ms.
- **Saved data:** every trial is written to `demo/runs/<start time>/trials.csv`, with a log excerpt per node in `trial_logs/` and the clock log in `clock.csv`. `demo/runs/` is in `.gitignore`.

## Tested results (2026-12-23, this laptop, one cluster at a time)

Five failovers per method, all started with the page's own buttons (headless Edge clicking them):

| trial | Raft detection / out of service | Dynatune detection / out of service |
|---|---|---|
| 1 | 1388 / 1594 ms | 554 / 939 ms |
| 2 | 1395 / 1603 ms (**invalid**: no usable clock sample in time*) | 578 / 1066 ms |
| 3 | 1125 / 1331 ms | 418 / 1100 ms |
| 4 | 996 / 1204 ms | 366 / 691 ms |
| 5 | 1462 / 1724 ms | 535 / 908 ms |
| mean of valid trials | **1243 / 1463 ms** (4 valid) | **490 / 941 ms** (5 valid) |

\* During that trial, `docker exec` was slow for about 20 s, so the clock check had no usable sample before its time limit. That limit was 15 s and is now 60 s. The trial stays recorded as invalid.

Every trial elected a new leader. In every trial the old leader rejoined as a follower after Recover, and `course=PDC` could be read from all running nodes, including while the old leader was paused.

**After the fixes**, a fresh session ran 5 more presses through the page, plus one failover per cluster with `bash demo/demo.sh terminal --trials 1`. All 7 trials were valid:

| trial | Raft detection / out of service | Dynatune detection / out of service |
|---|---|---|
| 1 | 1256 / 1466 ms | 391 / 1021 ms |
| 2 | 1201 / 1415 ms | 501 / 806 ms |
| 3 | 1862 / 2067 ms | 436 / 826 ms (terminal) |
| 4 | 1437 / 1642 ms (terminal) | |
| mean | **1439 / 1648 ms** (4 valid) | **443 / 884 ms** (3 valid) |

Raft's write at 14:25:15 still read `PDC` on all 5 nodes at 14:27:36, after the Raft cluster had been stopped and started again. So the data survives a full restart.

Five or ten trials vary a lot from trial to trial. Raft's detection depends on its random 1000–2000 ms timeout. For a stable comparison, use the earlier 1000-trial results on the right of the page.

- **Startup:**
  - `up`: ready after about 21–22 s (containers about 9 s, leaders about 12 s).
  - `down`: about 8 s.
  - Each switch between clusters: about 15–19 s from Recover until Fail is enabled again.
- **CPU and memory** (`bash demo/demo.sh stats`; % of one CPU core):
  - Raft's turn: about 16 %, 78 MiB.
  - Dynatune's turn: about 107 % (debug logging), about 140 MiB.
  - Both at once: about 127–139 %, 201 MiB.
  - The web server: 1–13 % and 29 MiB.

## All commands

| Command | What it does |
|---|---|
| `bash demo/demo.sh check` | Pre-flight check (add `--probe 0` to skip the 30 s clock probe) |
| `bash demo/demo.sh up` | Create both clusters (Raft runs first), start the web server on http://127.0.0.1:8765 |
| `bash demo/demo.sh up --side-by-side` | Both clusters run at once (inflated numbers, see above) |
| `bash demo/demo.sh open` | Open the page (starts the web server again if needed) |
| `bash demo/demo.sh terminal` | Backup: the same failover in the terminal (stops the web server first) |
| `bash demo/demo.sh status` | List the demo's containers and whether the web server runs |
| `bash demo/demo.sh stats` | CPU and memory of the demo containers and the web server |
| `bash demo/demo.sh compare --n 10` | The side-by-side vs one-at-a-time check (about 15 min) |
| `bash demo/demo.sh down` | Stop the web server, remove `raft-n1..5`, `dyna-n1..5`, `pdc-demo-clock` and the two networks |

Only containers and networks labelled `pdc-demo=1` are created or removed:
- containers `raft-n1..5`, `dyna-n1..5`, `pdc-demo-clock` (and `pdc-demo-probe` during `check`);
- networks `pdc-demo-raft` (172.31.10.0/24) and `pdc-demo-dyna` (172.31.20.0/24).

## Problems and fixes

| Problem | Fix |
|---|---|
| `failed to connect to the docker API` | Start Docker Desktop and wait until it says "Engine running", then run the command again. |
| `check`: image `dynatune:local` missing | Build it once, with internet, as in the main README: `docker build -t dynatune:local -f harness/Dockerfile .` |
| `check`: a name or subnet is in use | Another container or network uses `raft-n*`, `dyna-n*` or 172.31.10/20.0/24. The demo refuses to touch it. Remove or rename it yourself, or change `subnet` in `CLUSTERS` in `demo/demo.py`. |
| `check`: port 8765 in use | Run `DEMO_PORT=8780 bash demo/demo.sh up` (use the same `DEMO_PORT` for `open` and `down`). |
| `check` says not on AC power | Plug in the charger. Trials on battery are marked invalid. |
| Clock probe fails, or trials show "invalid: clock step" | The Docker VM clock jumped (deviation 13). Close heavy programs, and if it keeps happening, restart Docker Desktop. The fix from the experiments: `wsl -d Ubuntu -u root systemctl disable --now systemd-timesyncd` (and the same for Ubuntu-24.04). |
| Fail stays disabled | Read the grey line and the "Not ready" line of the cluster. "Timeout adapting" normally clears within a few seconds. If a node shows "stopped" or "missing" during its turn, run `down` and `up` again. |
| The page says "lost connection" | The web server stopped. Run `bash demo/demo.sh open`, or use `bash demo/demo.sh terminal`. The clusters keep running. |
| A trial shows FAILED or INVALID | That is the honest result; it is not hidden. Press Recover and run another trial. |
| A leader stays paused after a crash | `bash demo/demo.sh open` and press Recover, or `bash demo/demo.sh down`. |
| Everything is slow or the numbers look high | Check `bash demo/demo.sh stats` for other busy containers or programs. Make sure you did not start with `--side-by-side`. |
| The browser does not open | Open http://127.0.0.1:8765 by hand. The page uses no internet. |
| `status` shows a node "Exited (137)" | Docker had to kill it after the 5 s stop grace period when its turn ended. This is harmless: it restarts from its data on its next turn. |
