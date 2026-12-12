FROM alpine:latest

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

#----- Base image and packages
RUN set -eux; \
    apk add --no-cache \
        python3 \
        py3-argon2-cffi \
        py3-qrcode \
        bash \
        coreutils \
        ca-certificates \
        openssl \
        tini \
        su-exec \
        shadow \
        libcap \
        libcap-utils \
    ; \
    ln -sf /sbin/nologin /usr/sbin/nologin

#----- Build gate:  the two modules the login imports
RUN set -eux; \
    if ! python3 -c "import argon2, qrcode.image.svg; from argon2.low_level import Type; Type.ID"; then \
        echo "BUILD GATE FAILED: python3 lacks argon2-cffi or qrcode, the two modules the login depends on." >&2; \
        exit 1; \
    fi

LABEL org.opencontainers.image.title="request" \
      org.opencontainers.image.description="Family media request site backed by TMDb" \
      org.opencontainers.image.source="https://github.com/Vhye76/request"

#----- Application
WORKDIR /opt/request
COPY app/ ./app/
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

#----- Build gate:  the image's openssl must generate and load the certificate the listener falls back to
RUN set -eux; \
    gate="$(mktemp -d)"; \
    if ! python3 -c "import sys; from app import tls; tls.load(*tls.generate(sys.argv[1], ['localhost', '127.0.0.1']))" "${gate}"; then \
        echo "BUILD GATE FAILED: openssl in this image cannot generate the self-signed certificate the listener falls back to." >&2; \
        exit 1; \
    fi; \
    rm -rf "${gate}"

#----- Binding 443 as a non-root process needs the capability on the resolved binary, not the symlink
RUN set -eux; \
    target="$(readlink -f /usr/bin/python3)"; \
    setcap cap_net_bind_service=+ep "${target}"; \
    getcap "${target}" | grep -q cap_net_bind_service

EXPOSE 443

#----- Liveness, not identity:  a loopback probe cannot verify a hostname certificate
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD python3 -c "import ssl,urllib.request,os; \
        ctx=ssl._create_unverified_context(); \
        urllib.request.urlopen('https://127.0.0.1:%s/api/health' % os.environ.get('WEB_PORT','443'), timeout=5, context=ctx)" \
        || exit 1

ENTRYPOINT ["/sbin/tini", "--", "/usr/local/bin/entrypoint.sh"]
CMD ["python3", "-m", "app.main"]
