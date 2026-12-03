# One image for pywb (the default command) and for the sync
# (command: python3 /app/sync.py).
ARG PYWB_VERSION=2.11.1
FROM webrecorder/pywb:${PYWB_VERSION}

# git and git-lfs for sync.py
RUN apt-get update \
  && apt-get install -y --no-install-recommends git git-lfs ca-certificates \
  && rm -rf /var/lib/apt/lists/*

COPY ./wayback/uwsgi.ini ./wayback/config.yaml ./wayback/sync.py ./years.tsv /app/
COPY ./wayback/legacy-config.yaml /webarchive/config.yaml

# Runs as any user, also with a read-only root filesystem. The image's
# /docker-entrypoint.sh is not used: it needs root for useradd and su.
ENV HOME=/tmp
ENTRYPOINT []
CMD ["uwsgi", "/app/uwsgi.ini"]
