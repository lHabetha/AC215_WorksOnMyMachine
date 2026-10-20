# Import tools for the Geo VM (docker compose run --rm osm-tools ...): osm2pgsql 2.x and osm2pgsql-replication,
# osmium, ogr2ogr, psql. Debian trixie ships osm2pgsql 2.1 (Ubuntu 24.04 only has 1.11).
FROM debian:trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends osm2pgsql osmium-tool postgresql-client gdal-bin \
      python3-pyosmium python3-psycopg2 ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /mnt/geo
