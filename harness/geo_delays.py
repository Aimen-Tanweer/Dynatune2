# Fig 8 emulated: per-pair one-way delays from the saved cloudping.co p50 matrix (1 day, fetched 2026-12-22 12:12 GMT;
# TCP connect time, see deviation 19). RTT_ij = mean of both directions, rounded to 0.1 ms; netem delay = RTT_ij / 2
# on each node's egress towards the peer (u32 filter on destination IP, so TCP, UDP and ICMP alike). No loss, no jitter.
# usage: python harness/geo_delays.py            prints the RTT matrix and each node's tc commands
# import: REGION, rtt_matrix(), tc_script(node)
import json, os, itertools
JSON = os.path.join(os.path.dirname(__file__), "..", "results", "fig8-emulated", "cloudping-latencies-2026-12-22.json")
REGION = {"n1": ("Tokyo", "ap-northeast-1"), "n2": ("London", "eu-west-2"), "n3": ("Sao Paulo", "sa-east-1"),
          "n4": ("N. California", "us-west-1"), "n5": ("Sydney", "ap-southeast-2")}
names = list(REGION)
def ip(n): return f"172.30.0.1{n[1:]}"
def rtt_matrix():
    d = json.load(open(JSON))["data"]
    return {(a, b): round((d[REGION[a][1]][REGION[b][1]] + d[REGION[b][1]][REGION[a][1]]) / 2, 1)
            for a, b in itertools.permutations(names, 2)}
def tc_script(node, m=None):
    """prio qdisc with 5 bands: band k (class 1:k) = netem towards peer k, band 5 = everything else (no delay)."""
    m = m or rtt_matrix(); peers = [p for p in names if p != node]
    cmds = ["tc qdisc add dev eth0 root handle 1: prio bands 5 priomap 4 4 4 4 4 4 4 4 4 4 4 4 4 4 4 4"]
    for k, p in enumerate(peers, 1):
        cmds.append(f"tc qdisc add dev eth0 parent 1:{k} handle {k}0: netem delay {m[(node, p)] / 2:g}ms")
        cmds.append(f"tc filter add dev eth0 parent 1: protocol ip prio 1 u32 match ip dst {ip(p)}/32 flowid 1:{k}")
    return " && ".join(cmds)
if __name__ == "__main__":
    m = rtt_matrix()
    for a, b in itertools.combinations(names, 2):
        print(f"{a} {REGION[a][0]:>13} - {b} {REGION[b][0]:<13} RTT {m[(a, b)]:6.1f} ms  one-way {m[(a, b)] / 2:g} ms")
    for n in names: print(f"{n}: {tc_script(n, m)}")
