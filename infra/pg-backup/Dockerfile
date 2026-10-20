# Nightly pg_dump of the Earthgrep database to GCS (infra/README.md). Same major version as the server (postgres:16),
# so pg_dump never refuses the server; curl uploads with the VM service account's token from the metadata server.
FROM postgres:16
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && rm -rf /var/lib/apt/lists/*
COPY backup.sh /usr/local/bin/backup.sh
ENTRYPOINT ["/usr/local/bin/backup.sh"]
CMD ["loop"]
