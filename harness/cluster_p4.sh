#!/bin/bash
# Phase 4 cluster (Figs 7-8). usage: cluster_p4.sh up <mode: dynatune|fixk|raft> | down
# Same layout as cluster.sh (n1-n5 on dtnet, 0.7 CPU / 1 GB), but every election flag is passed explicitly
# and a failed tc aborts the container instead of being ignored (audit issues 7 and 8).
# Env: ONEWAY (netem delay per node egress, ms, default 50), LOG (debug|info, default debug),
#      IMAGE (default dynatune:local), ET / HB (default 1000 / 100),
#      GEO_TC_n1..GEO_TC_n5 (Fig 8: full tc command chain per node from harness/geo_delays.py; replaces ONEWAY).
set -e
MODE=$2; N=5; NET=dtnet
if [ "$1" = down ]; then
  docker rm -f n1 n2 n3 n4 n5 >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  exit 0
fi
COMMON="--election-timeout ${ET:-1000} --heartbeat-interval ${HB:-100} --pre-vote=true --log-level ${LOG:-debug}"
DT="--listen-peer-udp-url 0.0.0.0:2381 --max-election-metrics-capacity 100 --min-election-metrics-capacity 10 --election-safety-factor 2 --heartbeat-reachability-goal 0.999"
case "$MODE" in
  dynatune) BIN=etcd;      EXTRA="$DT --optimize-heartbeat-interval=true --heartbeat-k 10" ;;   # K ignored while optimizing (fc084cf raft.go:2264)
  fixk)     BIN=etcd;      EXTRA="$DT --optimize-heartbeat-interval=false --heartbeat-k 10" ;;  # h = rT/(K+1) (fc084cf raft.go:2265)
  raft)     BIN=etcd-raft; EXTRA="" ;;
  *) echo "unknown mode $MODE" >&2; exit 2 ;;
esac
docker network inspect $NET >/dev/null 2>&1 || docker network create --subnet 172.30.0.0/24 $NET >/dev/null
IC=""; for i in $(seq 1 $N); do IC="$IC,n$i=http://172.30.0.1$i:2380"; done; IC=${IC#,}
for i in $(seq 1 $N); do
  IP=172.30.0.1$i
  TCCMD="tc qdisc add dev eth0 root netem delay ${ONEWAY:-50}ms"; GV="GEO_TC_n$i"; [ -n "${!GV}" ] && TCCMD="${!GV}"
  docker run -d --name n$i --net $NET --ip $IP --cap-add NET_ADMIN --cpus 0.7 -m 1g ${IMAGE:-dynatune:local} bash -c "$TCCMD || exit 99; exec $BIN --name n$i --data-dir /tmp/d --listen-peer-urls http://0.0.0.0:2380 --listen-client-urls http://0.0.0.0:2379 --advertise-client-urls http://$IP:2379 --initial-advertise-peer-urls http://$IP:2380 --initial-cluster $IC --initial-cluster-state new --initial-cluster-token t $COMMON $EXTRA" >/dev/null
done
