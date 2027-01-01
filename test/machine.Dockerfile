# A machine that syncs: what srcsync needs, plus tc (iproute2) and ps for the tests.
FROM docker.io/library/ubuntu:26.10
RUN apt-get update \
 && apt-get install -y --no-install-recommends unison git python3 openssh-client iproute2 procps \
 && rm -rf /var/lib/apt/lists/*
RUN useradd -m -s /bin/bash -u 1100 dev
USER dev
WORKDIR /home/dev
CMD ["sleep", "infinity"]
