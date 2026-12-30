ARG BUILD_FROM="ghcr.io/home-assistant/base:latest"
FROM ${BUILD_FROM}

ARG BUILD_ARCH="amd64"

ENV PYTHONUNBUFFERED="1" \
    TZ="UTC"

RUN set -eux; \
    if ! wget -q --spider -T 5 https://dl-cdn.alpinelinux.org/alpine/latest-stable/main/x86_64/APKINDEX.tar.gz 2>/dev/null; then \
        sed -i 's|dl-cdn.alpinelinux.org|dl-4.alpinelinux.org|g' /etc/apk/repositories; \
    fi; \
    apk add --no-cache \
        ca-certificates \
        ffmpeg \
        font-dejavu \
        libva \
        python3 \
        py3-pillow \
        py3-requests \
        tzdata; \
    if [ "${BUILD_ARCH}" = "amd64" ]; then \
        apk add --no-cache intel-media-driver || true; \
    fi

COPY rootfs/ /
RUN chmod a+x /usr/local/bin/entrypoint.py /usr/local/bin/noodle_reels.py /usr/local/bin/title_cards.py

ENTRYPOINT ["/usr/local/bin/entrypoint.py"]
