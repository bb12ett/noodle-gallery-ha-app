# Companion Home Assistant App wrapping sam-dumont/immich-memories
# - App state, SQLite DB, settings & HF model cache live in /data (local NVMe/SSD)
# - Rendered films and custom music live in /media or /share (NAS-ready)
#
# Upstream version is pinned in build.yaml.

ARG BUILD_FROM="ghcr.io/sam-dumont/immich-memories:1.2.0"
FROM ${BUILD_FROM}

# Switch to root temporarily so entrypoint.py can read /data/options.json,
# prepare /data and /media directories, then drop privileges back to `immich` (UID 1000).
USER root

COPY rootfs/ /
RUN chmod a+x /usr/local/bin/entrypoint.py

# NiceGUI web interface listens on 8080 inside the container (mapped to 22830 on the host)
EXPOSE 8080

# Override upstream CMD/HEALTHCHECK context cleanly via our stdlib Python entrypoint
ENTRYPOINT ["/usr/local/bin/entrypoint.py"]
