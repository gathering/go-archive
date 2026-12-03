ARG PYWB_VERSION=2.11.1
FROM webrecorder/pywb:${PYWB_VERSION}

# git and git-lfs fetch the archives in startup.sh. Installed from the
# distribution, with git's https helper; pywb 2.11 and later ship without git.
RUN apt-get update \
  && apt-get install -y --no-install-recommends git git-lfs ca-certificates \
  && rm -rf /var/lib/apt/lists/*

COPY ./wayback/startup.sh /
COPY ./wayback/config.yaml /webarchive/config.yaml

ENTRYPOINT ["/startup.sh"]
CMD ["wayback"]
