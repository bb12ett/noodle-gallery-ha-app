#!/usr/bin/env bash
set -euo pipefail

OPTIONS_FILE="/data/options.json"
SECRETS_FILE="/data/.secrets.env"
PGDATA="/data/postgres"
REDIS_DATA="/data/redis"
MODEL_CACHE="/data/model-cache"
SERVER_CACHE="/data/cache"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [noodle-ha] $*"
}

die() {
    log "ERROR: $*"
    exit 1
}

# Read options from Home Assistant Supervisor options.json (with defaults for standalone testing)
opt() {
    local key="$1"
    local default="${2:-}"
    if [[ -f "${OPTIONS_FILE}" ]]; then
        jq -r --arg k "${key}" --arg d "${default}" 'if .[$k] == null then $d else (.[$k] | tostring) end' "${OPTIONS_FILE}"
    else
        echo "${default}"
    fi
}

# Load or generate persistent DB password inside /data (local NVMe)
if [[ -f "${SECRETS_FILE}" ]]; then
    # shellcheck disable=SC1090
    source "${SECRETS_FILE}"
fi

if [[ -z "${DB_PASSWORD:-}" ]]; then
    DB_PASSWORD="$(openssl rand -hex 24)"
    cat > "${SECRETS_FILE}" <<EOF
DB_PASSWORD=${DB_PASSWORD}
EOF
    chmod 600 "${SECRETS_FILE}"
    log "Generated persistent PostgreSQL password in ${SECRETS_FILE}"
fi

export DB_PASSWORD
export DB_USERNAME="${DB_USERNAME:-postgres}"
export DB_DATABASE_NAME="${DB_DATABASE_NAME:-immich}"
export DB_HOSTNAME="127.0.0.1"
export DB_PORT="5432"
export REDIS_HOSTNAME="127.0.0.1"
export REDIS_PORT="6379"

# Apply HA App options
MEDIA_LOCATION="$(opt media_location /media/noodle-gallery)"
ENABLE_ML="$(opt enable_ml true)"
ML_WORKERS="$(opt ml_workers 1)"
ML_MODEL_TTL="$(opt ml_model_ttl 300)"
DB_STORAGE_TYPE="$(opt db_storage_type SSD)"
LOG_LEVEL="$(opt log_level log)"
TRUSTED_PROXIES="$(opt trusted_proxies 172.30.32.0/23)"
TZ_VALUE="$(opt tz UTC)"

export TZ="${TZ_VALUE}"
export IMMICH_MEDIA_LOCATION="${MEDIA_LOCATION}"
export IMMICH_LOG_LEVEL="${LOG_LEVEL}"
export IMMICH_TRUSTED_PROXIES="${TRUSTED_PROXIES}"
export DB_STORAGE_TYPE="${DB_STORAGE_TYPE}"
export MACHINE_LEARNING_WORKERS="${ML_WORKERS}"
export MACHINE_LEARNING_MODEL_TTL="${ML_MODEL_TTL}"
export MACHINE_LEARNING_CACHE_FOLDER="${MODEL_CACHE}"
export TRANSFORMERS_CACHE="${MODEL_CACHE}"
export HF_HOME="${MODEL_CACHE}"

# Export any user-supplied extra env_vars
if [[ -f "${OPTIONS_FILE}" ]]; then
    while IFS='=' read -r k v; do
        [[ -n "${k}" ]] && export "${k}=${v}"
    done < <(jq -r '.env_vars[]? | "\(.key)=\(.value)"' "${OPTIONS_FILE}")
fi

# Optionally mount external SMB/NFS shares defined in app options
mount_external_shares() {
    [[ -f "${OPTIONS_FILE}" ]] || return 0
    local count
    count="$(jq -r '.external_storage_mounts | length' "${OPTIONS_FILE}")"
    [[ "${count}" -gt 0 ]] || return 0

    for ((i = 0; i < count; i++)); do
        local source target fstype user pass opts mount_opts
        source="$(jq -r ".external_storage_mounts[${i}].source" "${OPTIONS_FILE}")"
        target="$(jq -r ".external_storage_mounts[${i}].target" "${OPTIONS_FILE}")"
        fstype="$(jq -r ".external_storage_mounts[${i}].type" "${OPTIONS_FILE}")"
        user="$(jq -r ".external_storage_mounts[${i}].username // empty" "${OPTIONS_FILE}")"
        pass="$(jq -r ".external_storage_mounts[${i}].password // empty" "${OPTIONS_FILE}")"
        opts="$(jq -r ".external_storage_mounts[${i}].options // empty" "${OPTIONS_FILE}")"

        mkdir -p "${target}"
        if mountpoint -q "${target}"; then
            log "Already mounted: ${target}"
            continue
        fi

        if [[ "${fstype}" == "cifs" ]]; then
            mount_opts="rw"
            [[ -n "${user}" ]] && mount_opts="${mount_opts},username=${user}"
            [[ -n "${pass}" ]] && mount_opts="${mount_opts},password=${pass}"
            [[ -n "${opts}" ]] && mount_opts="${mount_opts},${opts}"
            log "Mounting CIFS share ${source} -> ${target}"
            mount -t cifs "${source}" "${target}" -o "${mount_opts}" || die "Failed to mount ${source} at ${target}"
        elif [[ "${fstype}" == "nfs" ]]; then
            mount_opts="${opts:-defaults}"
            log "Mounting NFS share ${source} -> ${target}"
            mount -t nfs "${source}" "${target}" -o "${mount_opts}" || die "Failed to mount ${source} at ${target}"
        fi
    done
}

# Create persistent directories
# Safety: Postgres & Redis ALWAYS stay in /data (local HAOS storage, never SMB)
mkdir -p "${PGDATA}" "${REDIS_DATA}" "${MODEL_CACHE}" "${SERVER_CACHE}" "${MEDIA_LOCATION}" /data/logs /var/run/postgresql
chown -R postgres:postgres "${PGDATA}" /data/logs /var/run/postgresql
chmod 700 "${PGDATA}"

mount_external_shares

# Track child PIDs for graceful shutdown
PG_STARTED=0
REDIS_PID=""
ML_PID=""
SERVER_PID=""

cleanup() {
    log "Shutting down services gracefully..."
    [[ -n "${SERVER_PID}" ]] && kill -TERM "${SERVER_PID}" 2>/dev/null || true
    [[ -n "${ML_PID}" ]] && kill -TERM "${ML_PID}" 2>/dev/null || true
    [[ -n "${REDIS_PID}" ]] && kill -TERM "${REDIS_PID}" 2>/dev/null || true
    if [[ "${PG_STARTED}" -eq 1 ]]; then
        su -s /bin/bash postgres -c "'${PGBIN}/pg_ctl' -D '${PGDATA}' -m fast -w stop" || true
    fi
    wait 2>/dev/null || true
    log "Shutdown complete."
}
trap cleanup SIGTERM SIGINT

# 1. Initialize & start PostgreSQL (local NVMe: /data/postgres)
PGBIN="/usr/lib/postgresql/${PG_MAJOR:-17}/bin"
if [[ ! -x "${PGBIN}/initdb" ]]; then
    die "PostgreSQL binaries not found at ${PGBIN}"
fi

if [[ ! -f "${PGDATA}/PG_VERSION" ]]; then
    log "Initializing PostgreSQL cluster in ${PGDATA}..."
    PWFILE="$(mktemp /tmp/pgpw.XXXXXX)"
    printf '%s' "${DB_PASSWORD}" > "${PWFILE}"
    chown postgres:postgres "${PWFILE}"
    chmod 600 "${PWFILE}"
    su -s /bin/bash postgres -c "'${PGBIN}/initdb' -D '${PGDATA}' --username='${DB_USERNAME}' --pwfile='${PWFILE}' --data-checksums --encoding=UTF8 --locale=en_US.UTF-8"
    rm -f "${PWFILE}"

    cat >> "${PGDATA}/postgresql.conf" <<EOF

# Noodle Gallery HA App tuning
listen_addresses = '127.0.0.1'
port = 5432
EOF
    if [[ -f "/usr/lib/postgresql/${PG_MAJOR:-17}/lib/vchord.so" ]]; then
        echo "shared_preload_libraries = 'vchord.so'" >> "${PGDATA}/postgresql.conf"
    fi

    cat >> "${PGDATA}/pg_hba.conf" <<EOF
host    all             all             127.0.0.1/32            scram-sha-256
EOF
fi

log "Starting PostgreSQL..."
su -s /bin/bash postgres -c "'${PGBIN}/pg_ctl' -D '${PGDATA}' -l /data/logs/postgres.log -w start"
PG_STARTED=1

# Ensure database and vector extensions exist
if ! su -s /bin/bash postgres -c "'${PGBIN}/psql' -tAc \"SELECT 1 FROM pg_database WHERE datname='${DB_DATABASE_NAME}'\"" | grep -q 1; then
    log "Creating database '${DB_DATABASE_NAME}'..."
    su -s /bin/bash postgres -c "'${PGBIN}/createdb' '${DB_DATABASE_NAME}'"
fi
su -s /bin/bash postgres -c "'${PGBIN}/psql' -d '${DB_DATABASE_NAME}' -c 'CREATE EXTENSION IF NOT EXISTS vector;'" || true
if [[ -f "/usr/lib/postgresql/${PG_MAJOR:-17}/lib/vchord.so" ]]; then
    su -s /bin/bash postgres -c "'${PGBIN}/psql' -d '${DB_DATABASE_NAME}' -c 'CREATE EXTENSION IF NOT EXISTS vchord CASCADE;'" || true
fi

# 2. Start Redis / Valkey (local NVMe: /data/redis)
log "Starting Redis..."
redis-server \
    --bind 127.0.0.1 \
    --port 6379 \
    --dir "${REDIS_DATA}" \
    --appendonly yes \
    --loglevel notice &
REDIS_PID=$!

for _ in $(seq 1 30); do
    if redis-cli -h 127.0.0.1 -p 6379 ping 2>/dev/null | grep -q PONG; then
        break
    fi
    sleep 0.5
done

# 3. Start Noodle Gallery Machine Learning service (optional)
if [[ "${ENABLE_ML}" == "true" ]]; then
    if [[ -x "/opt/venv/bin/python" && -d "${NOODLE_ML_DIR}/immich_ml" ]]; then
        log "Starting Noodle Gallery ML service on 127.0.0.1:3003..."
        (
            export VIRTUAL_ENV="/opt/venv"
            export PYTHONPATH="${NOODLE_ML_DIR}"
            export PATH="/opt/venv/bin:${PATH}"
            export MACHINE_LEARNING_HOST="127.0.0.1"
            export MACHINE_LEARNING_PORT="3003"
            cd "${NOODLE_ML_DIR}"
            exec /opt/venv/bin/python -m immich_ml
        ) &
        ML_PID=$!
    else
        log "WARNING: ML runtime not found at /opt/venv or ${NOODLE_ML_DIR}/immich_ml; continuing without local ML."
    fi
else
    log "Machine Learning disabled via config option."
    export IMMICH_MACHINE_LEARNING_URL=""
fi

# 4. Start Noodle Gallery Server
log "Starting Noodle Gallery Server on port 2283 (media: ${MEDIA_LOCATION})..."
cd /usr/src/app || die "/usr/src/app not found in gallery-server image"
export UPLOAD_LOCATION="${MEDIA_LOCATION}"
export PORT="2283"

if command -v start.sh >/dev/null 2>&1; then
    start.sh &
elif [[ -f "/usr/src/app/server/dist/main.js" ]]; then
    node /usr/src/app/server/dist/main.js &
else
    die "Neither start.sh nor /usr/src/app/server/dist/main.js found"
fi
SERVER_PID=$!

# Monitor main server process
wait "${SERVER_PID}"
