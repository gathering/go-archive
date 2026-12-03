# One image for pywb (the default command) and for the sync
# (command: python3 /app/sync.py).
FROM webrecorder/pywb:2.11.1@sha256:a54389fc776f329660abe1b54d09caf16e7f4643344c0d2684f782b9dd0e5e19

# git and git-lfs for sync.py
RUN apt-get update \
  && apt-get install -y --no-install-recommends git git-lfs ca-certificates \
  && rm -rf /var/lib/apt/lists/*

COPY ./wayback/uwsgi.ini ./wayback/config.yaml ./wayback/sync.py ./wayback/wayback.py ./years.yaml ./years.py /app/
COPY ./wayback/static/ ./web/tglogo-color.png /app/static/

# Runs as any user, also with a read-only root filesystem. The image's
# /docker-entrypoint.sh is not used: it needs root for useradd and su.
ENV HOME=/tmp
# pywb from wayback/wayback.py, not the image's own
ENV UWSGI_MOUNT=/=/app/wayback.py
ENTRYPOINT []
CMD ["uwsgi", "/app/uwsgi.ini"]
