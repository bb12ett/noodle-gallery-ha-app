# All-in-one Noodle Gallery Home Assistant App
# - Database (PostgreSQL + pgvector/VectorChord) & Redis/Valkey live in /data (local NVMe/SSD)
# - Photos / External Libraries live in /media or /share (or optional SMB/NFS mounts under /mnt/*)
#
# Upstream images are pinned in build.yaml:
#   server: ghcr.io/open-noodle/gallery-server:${NOODLE_VERSION}
#   ml:     ghcr.io/open-noodle/gallery-ml:${NOODLE_VERSION}
#   db:     PostgreSQL + pgvector (+ VectorChord when release .deb matches PG_MAJOR/arch)
#   redis:  Debian redis-server package

ARG NOODLE_VERSION="v6.0.1"
ARG BUILD_FROM="ghcr.io/open-noodle/gallery-server:${NOODLE_VERSION}"

# Stage 1: Pull official Noodle Gallery ML service
FROM ghcr.io/open-noodle/gallery-ml:${NOODLE_VERSION} AS ml_stage

# Stage 2: Base on official Noodle Gallery server image
FROM ${BUILD_FROM}

ARG BUILD_ARCH="amd64"
ARG PG_MAJOR="17"
ARG VECTORCHORD_VERSION="1.1.1"

ENV \
    DEBIAN_FRONTEND="noninteractive" \
    LANG="C.UTF-8" \
    PG_MAJOR="${PG_MAJOR}" \
    PGDATA="/data/postgres" \
    REDIS_DATA="/data/redis" \
    MACHINE_LEARNING_CACHE_FOLDER="/data/model-cache" \
    TRANSFORMERS_CACHE="/data/model-cache" \
    HF_HOME="/data/model-cache" \
    MPLCONFIGDIR="/tmp/matplotlib" \
    IMMICH_MACHINE_LEARNING_URL="http://127.0.0.1:3003" \
    REDIS_HOSTNAME="127.0.0.1" \
    REDIS_PORT="6379" \
    DB_HOSTNAME="127.0.0.1" \
    DB_PORT="5432" \
    DB_USERNAME="postgres" \
    DB_DATABASE_NAME="immich" \
    NOODLE_ML_DIR="/opt/noodle-ml"

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Install runtime dependencies, Redis/Valkey, and PostgreSQL + pgvector
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        cifs-utils \
        curl \
        jq \
        locales \
        lsb-release \
        nfs-common \
        openssl \
        redis-server \
        tzdata \
        xz-utils; \
    sed -i 's/# en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen; \
    locale-gen; \
    mkdir -p /usr/share/postgresql-common/pgdg; \
    curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc; \
    codename="$(lsb_release -cs)"; \
    case "${BUILD_ARCH}" in \
        aarch64|arm64) deb_arch="arm64" ;; \
        amd64|x86_64)  deb_arch="amd64" ;; \
        *) echo "Unsupported BUILD_ARCH: ${BUILD_ARCH}" >&2; exit 1 ;; \
    esac; \
    printf '%s\n' \
        "Types: deb" \
        "URIs: https://apt.postgresql.org/pub/repos/apt" \
        "Suites: ${codename}-pgdg" \
        "Architectures: ${deb_arch}" \
        "Components: main" \
        "Signed-By: /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc" \
        > /etc/apt/sources.list.d/pgdg.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        "postgresql-${PG_MAJOR}" \
        "postgresql-${PG_MAJOR}-pgvector" \
        "postgresql-client-${PG_MAJOR}"; \
    # Install VectorChord if a matching release .deb exists for this PG_MAJOR/arch
    vchord_url="https://github.com/tensorchord/VectorChord/releases/download/${VECTORCHORD_VERSION}/postgresql-${PG_MAJOR}-vchord_${VECTORCHORD_VERSION}-1_${deb_arch}.deb"; \
    if curl -fsSL -o /tmp/vchord.deb "${vchord_url}"; then \
        apt-get install -y --no-install-recommends /tmp/vchord.deb; \
        rm -f /tmp/vchord.deb; \
    else \
        echo "WARNING: VectorChord ${VECTORCHORD_VERSION} .deb not found for PG ${PG_MAJOR}/${deb_arch}; continuing with pgvector only."; \
    fi; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/* /tmp/*

# Copy Noodle Gallery ML Python 3.13 runtime, venv, and app from ml_stage
# Upstream gallery-ml uses python:3.13-slim-trixie with WORKDIR /usr/src and VIRTUAL_ENV=/opt/venv
COPY --from=ml_stage /usr/local/bin/python3.13 /usr/local/bin/python3.13
COPY --from=ml_stage /usr/local/lib/python3.13 /usr/local/lib/python3.13
COPY --from=ml_stage /usr/local/lib/libpython3.13* /usr/local/lib/
COPY --from=ml_stage /opt/venv /opt/venv
COPY --from=ml_stage /usr/src/immich_ml "${NOODLE_ML_DIR}/immich_ml"
RUN ln -sf /usr/local/bin/python3.13 /usr/local/bin/python3 && ldconfig

# Ensure PostgreSQL binaries are on PATH
ENV PATH="/usr/lib/postgresql/${PG_MAJOR}/bin:${PATH}"

# Copy entrypoint script
COPY rootfs/ /
RUN chmod a+x /usr/local/bin/entrypoint.sh

EXPOSE 2283

# Override upstream ENTRYPOINT so our orchestrator starts Postgres, Redis, ML, and Server together
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
