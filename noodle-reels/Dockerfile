ARG BUILD_FROM="python:3.12-slim"
FROM ${BUILD_FROM}

ARG BUILD_ARCH="amd64"

ENV DEBIAN_FRONTEND="noninteractive" \
    PYTHONUNBUFFERED="1" \
    TZ="UTC"

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        ffmpeg \
        fonts-dejavu-core \
        libva2 \
        mesa-va-drivers \
        tzdata; \
    if [ "${BUILD_ARCH}" = "amd64" ]; then \
        apt-get install -y --no-install-recommends \
            i965-va-driver \
            intel-media-va-driver || true; \
    fi; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir requests

COPY rootfs/ /
RUN chmod a+x /usr/local/bin/entrypoint.py /usr/local/bin/noodle_reels.py

ENTRYPOINT ["/usr/local/bin/entrypoint.py"]
