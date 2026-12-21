#!/bin/bash
# usage: cluster.sh up <mode: dynatune|raft> | down
set -e
MODE=$2; N=5; NET=dtnet
if [ "$1" = down ]; then
  docker rm -f n1 n2 n3 n4 n5 >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  exit 0
fi
docker network inspect $NET >/dev/null 2>&1 || docker network create --subnet 172.30.0.0/24 $NET >/dev/null
IC=""; for i in $(seq 1 $N); do IC="$IC,n$i=http://172.30.0.1$i:2380"; done; IC=${IC#,}
for i in $(seq 1 $N); do
  IP=172.30.0.1$i
  if [ "$MODE" = dynatune ]; then BIN=${DTBIN:-etcd}; EXTRA="--listen-peer-udp-url 0.0.0.0:2381 --max-election-metrics-capacity 100 --min-election-metrics-capacity 10 --election-safety-factor 2 --heartbeat-reachability-goal 0.999"; else BIN=etcd-raft; EXTRA=""; fi
  docker run -d --name n$i --net $NET --ip $IP --cap-add NET_ADMIN --cpus 0.7 -m 1g dynatune:local bash -c "tc qdisc add dev eth0 root netem delay 50ms; exec $BIN --name n$i --data-dir /tmp/d --listen-peer-urls http://0.0.0.0:2380 --listen-client-urls http://0.0.0.0:2379 --advertise-client-urls http://$IP:2379 --initial-advertise-peer-urls http://$IP:2380 --initial-cluster $IC --initial-cluster-state new --initial-cluster-token t --election-timeout ${ET:-1000} --heartbeat-interval ${HB:-100} $EXTRA --log-level debug" >/dev/null
done
