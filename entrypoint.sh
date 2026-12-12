#!/usr/bin/env bash
set -euo pipefail

#----- Identity to drop to
PUID="${PUID:?PUID must be set}"
PGID="${PGID:?PGID must be set}"
CONFIG_DIR="${CONFIG_DIR:-/config}"
APP_USER=request
APP_GROUP=request

if ! getent group "${PGID}" >/dev/null 2>&1; then
    groupadd -g "${PGID}" "${APP_GROUP}"
fi
PRIMARY_GROUP="$(getent group "${PGID}" | cut -d: -f1)"

if ! getent passwd "${PUID}" >/dev/null 2>&1; then
    useradd -u "${PUID}" -g "${PGID}" -M -s /usr/sbin/nologin "${APP_USER}"
fi
RUN_USER="$(getent passwd "${PUID}" | cut -d: -f1)"

#----- The writable mount;  the libraries are read only and never chowned
if [ ! -d "${CONFIG_DIR}" ]; then
    echo "entrypoint: CONFIG_DIR ${CONFIG_DIR} is not mounted" >&2
    exit 2
fi

if [ "$(stat -c %u:%g "${CONFIG_DIR}")" != "${PUID}:${PGID}" ]; then
    chown "${PUID}:${PGID}" "${CONFIG_DIR}"
    echo "entrypoint: ${CONFIG_DIR} owner set to ${PUID}:${PGID}"
fi

echo "entrypoint: running as ${RUN_USER}:${PRIMARY_GROUP} (${PUID}:${PGID})"
#----- Drop privileges and hand over
exec su-exec "${PUID}:${PGID}" "$@"
