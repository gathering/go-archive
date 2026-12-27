# One image for pywb (the default command) and for the sync
# (command: python3 /app/sync.py).
FROM webrecorder/pywb:2.12.0@sha256:1e810e67546eb775fed497d708c689eb7cef49e80c7fb43730a66bde3d046999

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
