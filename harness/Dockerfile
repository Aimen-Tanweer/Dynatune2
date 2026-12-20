FROM ubuntu:22.04
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 && rm -rf /var/lib/apt/lists/*
COPY bin/etcd bin/etcd-raft bin/etcdctl /usr/local/bin/
