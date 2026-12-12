import logging
import logging.handlers
import os
import signal
import sys
import threading

from . import VERSION
from . import auth as authmod, library as librarymod, settings as settingsmod, store as storemod, tls as tlsmod, tmdb, webui
from .config import Config, ConfigError

log = logging.getLogger("main")

LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}
LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_BACKUPS = 5


def setup_logging(level, log_path=None):
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_path:
        try:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            handlers.append(logging.handlers.RotatingFileHandler(
                log_path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS,
            ))
        except OSError:
            pass
    logging.basicConfig(
        level=LEVELS.get(level, logging.INFO),
        format="%(asctime)s  %(levelname)-7s %(name)-9s %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )


def main():
    try:
        cfg = Config()
    except ConfigError as exc:
        print("configuration error: %s" % exc, file=sys.stderr)
        return 2

    setup_logging(cfg.log_level, os.path.join(cfg.logs_dir, "request.log"))
    log.info("request starting, version %s", VERSION)
    for line in cfg.banner().splitlines():
        log.info("config  %s", line)
    for name in sorted(cfg.sources):
        log.debug("config  %s came from %s", name, cfg.sources[name])
    if cfg.libraries:
        for kind, path in cfg.libraries.items():
            log.info("library %s mounted at %s", kind, path)
    else:
        log.info("no library is mounted")

    try:
        cert, key, source = tlsmod.resolve(cfg, cfg.tls_dir)
        tlsmod.load(cert, key)
    except tlsmod.TLSError as exc:
        log.error("%s", exc)
        log.error("the web UI serves HTTPS only and never falls back to plain HTTP")
        return 2
    if source == tlsmod.SELF_SIGNED:
        log.warning("no certificate is mounted, serving the self-signed pair in %s", cfg.tls_dir)
        log.warning("self-signed certificate: %s", tlsmod.describe(cert))

    store = storemod.Store(cfg.db_path)
    settings = settingsmod.Settings(store)
    for stored, line in settings.banner():
        log.log(logging.INFO if stored else logging.DEBUG, "setting %s", line)
    auth = authmod.Auth(store, settings)
    if not auth.enabled:
        log.warning("authentication is off, /admin and its API are open to anyone who can reach the port")
    elif auth.first_run():
        log.warning("no account exists yet, the first visit to /admin creates one")
    if not settings.tmdb_key_set():
        log.warning("no TMDb API key is set, the request page stays closed until one is saved in /admin/settings")
    counts = store.request_counts()
    log.info("store holds %d open and %d done request(s)", counts[storemod.OPEN], counts[storemod.DONE])

    client = tmdb.Client(cfg.tmdb_cache, cfg.poster_cache, settings)
    library = librarymod.Library(cfg.libraries)
    library.refresh()
    ui = webui.WebUI(cfg, store, settings, auth, client, library, (cert, key))

    shutdown = threading.Event()

    def handle_signal(signum, frame):
        log.info("signal %d received, stopping", signum)
        shutdown.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    ui.start()
    library.start(store, client, shutdown)
    log.info("ready")
    shutdown.wait()
    ui.stop()
    store.close()
    log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
