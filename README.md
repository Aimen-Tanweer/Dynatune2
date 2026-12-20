# Dynatune2

Reproduction of Dynatune (IEEE Access 2026, arXiv 2507.15154) for a Parallel & Distributed Computing course.

Layout: `harness/` (Dockerfile, cluster.sh, failover.py) · `bin/` (etcd, etcd-raft, etcdctl) · `results/phase1-smoke/` · `results/fig4/` · `docs/` (audit.md, deviations.md). Run all commands from the repo root.

## Build

- Build Dynatune with the authors' raft develop branch: cd server && go mod edit -replace go.etcd.io/raft/v3=github.com/distsys-lab/raft/v3@fc084cf && GOFLAGS=-mod=mod go mod tidy && rm -rf vendor && GOFLAGS=-mod=mod go build -o ../bin/etcd .
- Build plain etcd (parent commit 3eca40d) as etcd-raft for the default-Raft baseline. Build Linux binaries (GOOS=linux) and copy etcd, etcd-raft, etcdctl into bin/, then docker build -t dynatune:local -f harness/Dockerfile .
- Fix-K = dynatune binary with --heartbeat-k / --optimize-heartbeat-interval flags.

## Verify image

- docker run --rm dynatune:local sha256sum /usr/local/bin/etcd /usr/local/bin/etcd-raft /usr/local/bin/etcdctl
- Expected: etcd 79e3f7b70c98c9a5b8086e609cb3f2309e09bc556c1a01f9d7434459e77b6451, etcd-raft 402a48160c03824bed67f4ffcaff82e0ad30acb64b4d266ab5b11b37adeb8fc4, etcdctl b40056a1c4ee6046487cd4ce00074d129a78897c2046ec5c18c882d1268ebf04 (same as sha256sum bin/*).

## Phase 1 smoke

harness/cluster.sh up raft -> python3 harness/failover.py 10 results/phase1-smoke/raft.csv -> harness/cluster.sh down; harness/cluster.sh up dynatune -> python3 harness/failover.py 10 results/phase1-smoke/dynatune.csv -> harness/cluster.sh down; same for Fix-K (results/phase1-smoke/fixk.csv). Report method, mean detection, mean out-of-service time, failures, errors; compare Raft with paper ~1171 ms. Show me any script fix as a diff first.

## Phase 2 Fig 4

Results in results/fig4/ (1000 leader failures per method; raft.csv, dynatune.csv, *.err.log, progress.log, fig4.png). Recomputed means: Raft 1194 / 1654 ms, Dynatune 310 / 1341 ms (detection / OTS); paper 1171 / 1420 and 258 / 777. The runner, resume/merge and plot scripts are not in the repo (see docs/deviations.md). Do not modify results/fig4/.

## Phase 3 Figs 5-6

Not started.

## Known deviations

- Code uses h = timeout/(K+1) (raft.go:2265, :2279); paper says timeout/K: report which.
- Full list: docs/deviations.md. Audit of Phases 1-2: docs/audit.md.
