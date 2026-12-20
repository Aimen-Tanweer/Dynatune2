# Audit of Phases 1–2 (2026-12-20)

This is the audit report, kept verbatim except for this header. File paths refer to the layout **before** the restructure; see [README.md](../README.md) for the current layout.

The audit was read-only and changed nothing. Docker Desktop wasn't running, so the image and live network checks couldn't run. No cluster was started, so there is nothing to tear down.

To read the code I cloned the fork's source at the exact commits into a scratchpad folder, because `dynatune/` in the repo is an empty folder. I also read the build info embedded in the binaries. Paper quotes come from https://arxiv.org/html/2507.15154v2, read through a fetch helper.

## Verdicts

| Phase | Verdict |
|---|---|
| **Phase 1 (build/setup)** | **Correct, but one provenance decision needs your attention (issue #1).** The binary is what the README says. The image still needs checking once Docker is up. |
| **Phase 2 (Fig 4)** | **The data is valid and your claimed numbers reproduce exactly.** The OTS gap is real. There are measurement and reproducibility issues, but nothing that invalidates the data. |

## 1. Inventory

| Path | Purpose |
|---|---|
| `README.md` | Build steps and the Phase 1/2 run plan |
| `Dockerfile` | ubuntu:22.04 plus iproute2; copies `etcd`, `etcd-raft`, `etcdctl` |
| `cluster.sh` | 5-node etcd cluster: netem 50 ms, `--cpus 0.7 -m 1g`, two modes (`dynatune`, `raft`) |
| `failover.py` | Pauses the leader and writes `detection_ms` / `ots_ms` |
| `etcd` | Dynatune build: etcd fork 0caaad98 with `go.etcd.io/raft/v3 => github.com/distsys-lab/raft/v3 v3.0.0-20250813144600-fc084cf1335d`, linux/amd64 |
| `etcd-raft` | Baseline: etcd 3eca40d (the parent of 0caaad98) with upstream raft eaa6808 |
| `etcdctl` | etcdctl at 3eca40d |
| `dynatune` | Empty folder: a git submodule pointer to 0caaad98, with no `.gitmodules` and no source |
| `raft.csv`, `dynatune.csv`, `fixk.csv` (root) | Phase 1 smoke tests, 10 runs each |
| `results/fig4/raft.csv`, `dynatune.csv` | Fig 4 data, 1000 rows each |
| `results/fig4/*.err.log` | Error logs. Only the Dynatune one is non-empty (2 lines). |
| `results/fig4/progress.log` | Log written by a runner script that isn't in the repo |
| `results/fig4/quick-check.csv` | 3-run pre-check |
| `results/fig4/fig4.png` | CDF plot, made by a script that isn't in the repo |

## 2. Build

- **The `etcd` binary is the README's build.** It is the fork at 0caaad98 (dirty, as expected after the `go.mod` edit) with raft replaced by distsys-lab/raft fc084cf, which is on `origin/develop`.
- **The published fork pins a different raft.** At 0caaad98, `server/go.mod:82` is `=> github.com/distsys-lab/raft/v3 v3.0.0-20240816082917-4aa4999931bb`, and that version is vendored. Phase 1 replaced it with fc084cf, the newest of nine later commits, five of them titled "wip". The two differ only in `raft.go` (+67/−40 lines):
  - fc084cf adds `K` and `OptimizeHeartbeatInterval`. Without them, the fork's reflection-based setter would silently skip `--heartbeat-k`, so Fix-K only works on fc084cf.
  - The loss-driven heartbeat formula changes from `ceil(log(1−x)/log p + 1)` to `ceil(log(1−x)/log p)`. At p=0 (Fig 4) both give h = rT/2, so Fig 4 is unaffected. It does matter for any packet-loss figure.
  - Tuning starts only once both sample lists exceed the minimum, instead of just the sequence list.
- **Baseline:** `etcd-raft` is built from 3eca40d, the true parent of the Dynatune commit. That is the right baseline. Its raft library (eaa6808, 2022) is older than the fork's base (v3.6.0-alpha.0), so the two binaries differ by more than Dynatune alone. It is also marked dirty (`vcs.modified=true`), probably from the untracked placeholder files.
- **Image:** not verified, because Docker is down. Proposed read-only check:
  `docker run --rm dynatune:local sha256sum /usr/local/bin/etcd /usr/local/bin/etcd-raft /usr/local/bin/etcdctl`
  Expected hashes:
  - `etcd`: `79e3f7b7…6451`
  - `etcd-raft`: `402a4816…8fc4`
  - `etcdctl`: `b40056a1…bf04`

## 3. Config faithfulness

| Param | Paper | Ours | Code default | file:line |
|---|---|---|---|---|
| maxListSize | 100 (fn. 5) | 100 | 1000 | `cluster.sh:14` |
| minListSize | 10 | 10 (code starts tuning at **>10**, i.e. the 11th sample) | 100 | `cluster.sh:14` |
| s (Et = μ + s·σ) | 2 | 2 | **3** | `cluster.sh:14` |
| x | 0.999 | 0.999 | **0.99** | `cluster.sh:14` |
| K (Dynatune) | 1 if p=0, else ⌈log_p(1−x)⌉; h = Et/K, using randomizedTimeout | Computed in code: h = rT/(K+1) | — | raft.go:2279 |
| Optimize h | yes | **set by code default** (`true`) | true | fork `server/embed/config.go:513` |
| `--heartbeat-k` | 10 (Fix-K only) | **set by code default: 5**, ignored while optimizing | 5 | `config.go:512` |
| Default Et / h | 1000 / 100 ms | 1000 / 100 (explicit) | 1000 / 100 | `cluster.sh:15` |
| PreVote | on ("retains this phase") | **set by code default** (`true`, both binaries) | true | `config.go:536` |
| CheckQuorum | not stated | hard-coded `true` | — | fork `bootstrap.go` |
| UDP heartbeats | yes | `--listen-peer-udp-url 0.0.0.0:2381` | off | `cluster.sh:14` |
| Container size | 4 cores, 4 GB | **0.7 CPU, 1 GB** | — | `cluster.sh:15` |
| Log level | not stated | debug (as in the fork's README) | — | `cluster.sh:15` |

Every paper parameter is passed explicitly and overrides the code defaults, which differ from the paper. PreVote, optimize-h and K are left to code defaults. They happen to be correct for Fig 4, but passing them explicitly would be safer.

## 4. Network (from code; runtime not checked)

- **Delay:** `tc qdisc add dev eth0 root netem delay 50ms` on every node's egress gives 50 + 50 = 100 ms RTT for every pair. It is the same for UDP and TCP and has no jitter, which matches the paper. One weakness: `tc …; exec etcd` (`cluster.sh:15`) means a failed `tc` would go unnoticed. The data argues against that having happened: Dynatune's minimum detection was 208 ms, which fits a tuned base of about 100+ ms.
- **UDP:** the sender takes the host from the peer's TCP URL and **hard-codes port 2381** (fork `rafthttp/peer.go`, `sendViaUDP`). Each container listens on its own IP at `0.0.0.0:2381`, so it works per container.
- **Live check to run once Docker is up** (read-only, after `cluster.sh up dynatune`):
  - `tc qdisc show dev eth0` per node
  - ping between two nodes (expect ~100 ms)
  - `ss -uln | grep 2381`
  - grep the logs for `successfully sent message via UDP` and `Received RTT`

## 5. failover.py vs the paper

The paper (§II-B) says: *"We refer to the duration from the leader failure until a follower detects the failure as the detection time, and to the duration from that detection until a new leader is elected as the election time. The OTS time is the sum of these two durations."* Failure is injected by *"suspending the leader's container"*, and times are *"extracted from each server's log files"* on *"one hardware clock"*.

| Check | Ours | Match? |
|---|---|---|
| Failure injection | `docker pause` (`failover.py:93`) | ✅ |
| Detection end | Earliest "is starting a new election" across followers (`:59`) | ✅ |
| OTS end | Earliest "became leader at term" (`:60`) | ✅ (paper: "a new leader is elected") |
| Failure start time | `t0 = time.time()` on **Windows** *before* `docker pause` (`:93`) | ⚠️ The paper takes it from server logs. Ours adds the Docker CLI delay and a Windows-to-VM clock offset. |
| Leader lookup | `etcdctl endpoint status` run from n1 (`:41`) | ✅ |
| Observation window | 6 s paused, then unpause, then read logs (`:95`) | ⚠️ Runs slower than ~6 s are cut off. One such run (run 950) was dropped as "no election seen". |
| Warm-up | 8 s after + 3 s before each trial (paper: not stated) | ✅ Enough to refill 10+ samples after the metrics reset. |
| Same settings | Only the Dynatune flags differ between modes | ✅ |
| Client workload | none (paper: not stated for Fig 4) | ✅ |

## 6. Fig 4 results, recomputed

| | Rows | Valid | Detection mean / median | OTS mean / median | Paper (mean) |
|---|---|---|---|---|---|
| Raft | 1000 | 1000 | **1193.5** / 1150.5 | **1654.4** / 1523.0 | 1171 / 1420 |
| Dynatune | 1000 | 999 (run 950: no election seen) | **310.2** / 294.0 | **1341.4** / 1102.0 | 258 / 777 |

- **The claims hold.** Run IDs are 0–999 with no gaps or duplicates.
- **Dynatune ran in two sessions.** The first had 346 rows and stopped at 09:47 because AC power dropped. The resume had 654 rows. The halves agree: OTS means are 1353.8 and 1334.8 ms.
- **The resume and merge aren't reproducible from the repo.** The runner script, `dynatune-resume.csv`, the renumbering step and the plot script were never committed.
- **Outliers:**
  - Raft: 38 runs with OTS > 3 s; max 5051 ms.
  - Dynatune: 18 runs with OTS > 3 s; max 5376 ms.
  - One detection over 2 s in each.
- **Detection reduction:** ours is 74%, the paper's 78%.
- **Election time (OTS − detection):**

  | | Ours | Paper |
  |---|---|---|
  | Raft | 461 ms | 249 ms |
  | Dynatune | 1031 ms | 519 ms |

  Both are about twice the paper's, so the main cause is something shared by both configurations, not Dynatune itself.
- **Dynatune's election time is multimodal** (250 ms bins):
  - 29% are under 500 ms: one clean round.
  - Clusters sit at 750–1000 ms and 1500–2250 ms.

  That pattern fits the code. `becomePreCandidate`/`becomeCandidate` reset the timer to the default 1000 + rand(1000) ms and clear the metrics (raft.go, around lines 930–955). The paper describes this: *"Dynatune falls back to the default parameters when a leader election is triggered."* So **any failed or split first round costs 1–2 s**, and this happens more often on our setup.

**Likely causes of the OTS gap, most likely first:**

1. **0.7 CPU per container instead of 4 cores.** The Dynatune build ticks raft every 1 ms, and CPU-quota throttling adds jitter to vote handling. That makes split votes more likely in both configurations.
2. **Debug logging under that CPU limit.** It prints the full metrics list on every heartbeat.
3. **Docker Desktop's VM network and clock**, versus the paper's single bare-metal host.
4. **Starting the clock on Windows before `docker pause`.** This adds a small, constant bias to detection and OTS.

**Detection gap (+23 ms Raft, +52 ms Dynatune):** item 4 above, plus the (K+1) gap below.

## 7. Known gap: heartbeat = timeout/(K+1)

It's in **two** places, not just the one you cited:

- **Fix-K path:** `raft.go:2265`, h = ⌊rT/(K+1)⌋.
- **Dynatune path:** `raft.go:2279`, h = ⌊rT/(⌈log_p(1−x)⌉+1)⌋. At p=0 the code sets the log term to 1 (`:2270`), so h = rT/2.

The paper says *"K = 1 if p=0 … we set h=Et/K"*, so at p=0 it means h = rT. Ours sends heartbeats twice as often. That makes the last heartbeat before the failure more recent, which by my estimate adds roughly rT/4 (≈50 ms) to detection. That is close to our +52 ms. Reported only, not fixed.

## Issues by severity

1. **High (needs your decision):** `etcd` is built with raft fc084cf ("wip", Aug 2025), but the published fork pins and vendors **4aa4999** (fork `server/go.mod:82`). They behave the same at p=0 (Fig 4), but differ for packet loss and Fix-K. I'd keep fc084cf, since Fix-K needs it, and state this explicitly in the report.
2. **Medium:** containers get 0.7 CPU / 1 GB versus the paper's 4 cores / 4 GB (`cluster.sh:15`). This is the most likely cause of the doubled election time.
3. **Medium:** the failure start time is taken on the Windows host before `docker pause` (`failover.py:93`), while the paper uses server logs on one clock. This biases every measurement.
4. **Medium:** the Fig 4 pipeline isn't reproducible from the repo (runner script, Dynatune resume and merge, `fig4.png` plot script).
5. **Medium:** the 6 s window cuts off slow failovers (`failover.py:95`). Run 950 was dropped and should be reported as cut off, not left out silently.
6. **Low:** `cluster.sh` has no `fixk` mode, though the README describes one. Root `fixk.csv` can't be regenerated with the committed script. Fix-K isn't in Fig 4.
7. **Low:** PreVote, optimize-h and K come from code defaults, not explicit flags. They're correct today.
8. **Low:** `tc …; exec` ignores a `tc` failure (`cluster.sh:15`).
9. **Low:** the code starts tuning at more than minListSize samples (the 11th), while the paper says when the list reaches minListSize. One sample of difference.
10. **Low:** the baseline uses raft eaa6808 and its build is marked dirty. The Dynatune build is also dirty, as expected.
11. **Info:** in the Dynatune build, etcd-server timers that multiply ElectionTicks by TickMs become 100 s (for example the lease minimum, `server.go:345`). That's a property of the fork; it doesn't affect failover.
12. **Info:** the paper's text doesn't state medians for Fig 4, so medians can't be compared.

## 8. Proposed layout (moves only; not executed)

```
harness/   Dockerfile, cluster.sh, failover.py            (git mv)
bin/       etcd, etcd-raft, etcdctl                        (git mv; optionally untrack + .gitignore)
scripts/   run_fig4 runner, merge, plot_fig4.py            (recover from wherever they were run and commit as-is)
results/fig4/                                              (unchanged — not touched)
results/phase1-smoke/  raft.csv, dynatune.csv, fixk.csv    (git mv from root)
docs/      audit.md (this report), deviations.md (K+1, raft pin, CPU, clock)
README.md  sections: Build · Verify image · Phase 1 smoke · Phase 2 Fig 4 · Phase 3 Figs 5–6 · Known deviations
```

Moving the binaries into `bin/` needs one edit:

```diff
--- a/Dockerfile
+++ b/Dockerfile
-COPY etcd etcd-raft etcdctl /usr/local/bin/
+COPY bin/etcd bin/etcd-raft bin/etcdctl /usr/local/bin/
```

Build with `docker build -t dynatune:local -f harness/Dockerfile .` from the repo root. `cluster.sh` and `failover.py` need no edits, since neither uses a path.

**Decisions for you:**
- **Issue #1:** keep fc084cf and document it, or switch to the pinned 4aa4999 (a rebuild)?
- **Issues #2–#5:** may I propose diffs for them (a new-file fix or a `failover.py` diff), or document them as deviations only?
- **Layout:** approve the move plan?
- **Image check:** OK to run the read-only image and network checks once Docker Desktop is up?
