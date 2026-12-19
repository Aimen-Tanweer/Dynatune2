FROM ubuntu:22.04
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 && rm -rf /var/lib/apt/lists/*
COPY etcd etcd-raft etcdctl /usr/local/bin/
