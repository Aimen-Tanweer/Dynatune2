# Dynatune2

A reproduction of the Raft part of **Dynatune** for a Parallel and Distributed Computing course project.

Paper: K. Shiozaki and J. Nakamura, "Dynamic Tuning of Election Parameters for Timely Leader Failover in State Machine Replication", IEEE Access, 2026 ([arXiv 2507.15154](https://arxiv.org/abs/2507.15154)).

By Muhammad Abu Bakar Ahmed (231584) and Aimen Tanweer (232915), Air University Islamabad, BSCS semester 7, Section A.

Raft waits a fixed time before it decides that the leader has failed. Dynatune sets that time from the measured network delay and packet loss. We ran the authors' etcd with Dynatune against normal etcd, with five servers in Docker containers on one laptop and network delay and loss added with `tc netem`.

## Main results

| Test | Raft | Dynatune | Change |
|---|---|---|---|
| Failure detection, 100 ms round trip (mean) | 1193 ms | 310 ms | -74 % (paper: -78 %) |
| Time without a leader, 100 ms round trip (mean) | 1654 ms | 1341 ms | -19 % (paper: -45 %) |
| Failure detection, five emulated regions (mean) | 1246 ms | 321 ms | -74 % (paper: -81 %) |
| Time without a leader, five emulated regions (mean) | 1964 ms | 1379 ms | -30 % (paper: -33 %) |
| Peak throughput | 2434 req/s | 2142 req/s | -12 % (paper: +4 %) |

The first two rows use 1000 failures per method (999 valid for Dynatune), and the regions test uses 200 per method. All results are compared with the paper in [docs/final-summary.md](docs/final-summary.md).

## What is in this repository

| Folder | Contents |
|---|---|
| `harness/` | Our experiment code: Docker files, cluster start-up, tests and graphs |
| `demo/` | Live demo with a web page ([demo/README.md](demo/README.md)) |
| `bin/` | Compiled Linux programs: `etcd` (Dynatune), `etcd-raft` (normal Raft), `etcdctl`, `benchmark` |
| `results/` | All output files |
| `docs/` | Results summary, differences from the paper, and status notes written during the work |
| `dynatune` | Pointer to the authors' code, [distsys-lab/dynatune](https://github.com/distsys-lab/dynatune) at commit 0caaad98; it opens empty here |

## Run the live demo

You need Windows on AC power, Docker Desktop (running), Git for Windows and Python 3. Run these in Git Bash:

```bash
git clone -c core.autocrlf=false https://github.com/Aimen-Tanweer/Dynatune2.git   # about 600 MB
cd Dynatune2
docker build -t dynatune:local -f harness/Dockerfile .                            # once, needs internet
bash demo/demo.sh check      # every line should say OK
bash demo/demo.sh up
bash demo/demo.sh open       # or go to http://127.0.0.1:8765
bash demo/demo.sh down       # when finished
```

On the page, click **Fail Raft leader**, then **Recover**, then **Fail Dynatune leader**, and compare the detection times.

## Repeat the experiments

Quick test with 10 failures (about 4 minutes), from the repository folder in Git Bash:

```bash
mkdir -p my-results
bash harness/cluster.sh up dynatune          # or: up raft
python harness/failover.py 10 my-results/dynatune.csv
bash harness/cluster.sh down
```

| Paper figure | Script | Usage |
|---|---|---|
| Fig. 4 | `harness/failover.py` | as above, with 1000 failures |
| Fig. 5 | `harness/peak_throughput.py` | `<raft\|dynatune> <reps> <out.csv>` |
| Fig. 6 | `harness/delay_sweep.py` | `<dynatune\|raft\|raft-low> <gradual\|radical> <out.csv>` |
| Fig. 7 | `harness/loss_sweep.py` | `<dynatune\|fixk> <full\|full-info> <out.csv>` |
| Fig. 8 | `harness/geo_failover.py` | `<raft\|dynatune> <failures> <out.csv>` |

Fig. 8 also needs a second image: `docker build -t dynatune:phase4 -f harness/Dockerfile.phase4 harness`. The scripts for Figs. 5 to 8 start and stop the servers themselves. Save to a new folder such as `my-results/` so the saved results are not overwritten.

## Output files

Folders use the paper's figure numbers.

| Test | Paper | Our report | Folder | Graph |
|---|---|---|---|---|
| Leader failover | Fig. 4 | Fig. 2 | [results/fig4](results/fig4) | `fig4.png` |
| Peak throughput | Fig. 5 | Fig. 3 | [results/fig5](results/fig5) | `fig5.png` |
| Changing network delay | Fig. 6 | Fig. 4 | [results/fig6](results/fig6) | `fig6a_gradual.png`, `fig6b_radical.png` |
| Packet loss | Fig. 7 | Fig. 5 | [results/fig7](results/fig7) | `fig7.png` |
| Five regions (emulated) | Fig. 8 | Fig. 6 | [results/fig8-emulated](results/fig8-emulated) | `fig8.png` |

`results/phase1-smoke` holds the first 10-run tests. To redraw the graphs for Figs. 5 to 8 from the saved data:

```bash
python -m pip install matplotlib
python harness/plot_fig5_6.py all
python harness/plot_fig7.py results/fig7
python harness/plot_fig8.py results/fig8-emulated
```

## Build the etcd programs

This is not needed to run anything, because `bin/` already has them. It needs Go; run it in Git Bash, outside this folder:

```bash
git clone https://github.com/distsys-lab/dynatune.git
cd dynatune
export GOOS=linux GOARCH=amd64 CGO_ENABLED=0

# etcd with Dynatune, using the authors' newer Raft library
git checkout 0caaad98
cd server
export GOFLAGS=-mod=mod
go mod edit -replace go.etcd.io/raft/v3=github.com/distsys-lab/raft/v3@fc084cf
go mod tidy
rm -rf vendor
go build -o ../etcd-dynatune .
cd ..
unset GOFLAGS

# etcd with normal Raft, and the client
git checkout -f 3eca40d
(cd server && go build -o ../etcd-raft .)
(cd etcdctl && go build -o ../etcdctl-linux .)
```

SHA-256 of the programs used in our tests (the demo check compares against these; your own build will have different hashes):

```
79e3f7b70c98c9a5b8086e609cb3f2309e09bc556c1a01f9d7434459e77b6451  bin/etcd
402a48160c03824bed67f4ffcaff82e0ad30acb64b4d266ab5b11b37adeb8fc4  bin/etcd-raft
b40056a1c4ee6046487cd4ce00074d129a78897c2046ec5c18c882d1268ebf04  bin/etcdctl
```

## Differences from the paper

The full list is in [docs/deviations.md](docs/deviations.md). The main ones:

- One laptop with 0.7 CPU per server, instead of dedicated servers.
- The authors' code divides the timeout by K+1 to get the heartbeat interval, where the paper says K. We did not change the code.
- The five-region test is emulated on one laptop, not run on AWS.
- Not run: Fig. 7 with 17 and 65 servers, and Figs. 9 to 11 (JPaxos).
- Not saved for Fig. 4: the script that launched the runs, the step that merged an interrupted Dynatune run, the graph script and the servers' raw logs.
