import os

from . import tls


class ConfigError(RuntimeError):
    pass


#----- Config is built before logging exists, so sources are recorded for 'main' to log.
_SOURCES = {}


def _source(name, from_env):
    _SOURCES[name] = "environment" if from_env else "default"


def _str(name, default=None):
    v = os.environ.get(name)
    _source(name, bool(v))
    if v is None or v == "":
        return default
    return v


def _int(name, default):
    v = os.environ.get(name)
    _source(name, bool(v))
    if v is None or v == "":
        return default
    try:
        return int(v)
    except ValueError:
        raise ConfigError("%s must be an integer, got %r" % (name, v))


class Config:
    def __init__(self):
        _SOURCES.clear()
        self.config_dir = _str("CONFIG_DIR", "/config")
        self.library_movies = _str("LIBRARY_MOVIES")
        self.library_tv = _str("LIBRARY_TV")
        self.cert_dir = _str("CERT_DIR", "/certs")
        self.tls_cert_file = _str("TLS_CERT_FILE", "fullchain.pem")
        self.tls_key_file = _str("TLS_KEY_FILE", "privkey.pem")
        try:
            self.tls_hostnames = tls.parse_hostnames(_str("TLS_HOSTNAMES", "localhost,127.0.0.1"))
        except ValueError as exc:
            raise ConfigError("TLS_HOSTNAMES: %s" % exc)
        self.puid = _int("PUID", -1)
        self.pgid = _int("PGID", -1)
        self.web_port = _int("WEB_PORT", 443)
        self.log_level = _str("LOG_LEVEL", "info").lower()

        #----- a library is checked only when its variable is set;  an unset one is simply absent.
        required = [("CONFIG_DIR", self.config_dir)]
        if self.library_movies:
            required.append(("LIBRARY_MOVIES", self.library_movies))
        if self.library_tv:
            required.append(("LIBRARY_TV", self.library_tv))
        for name, path in required:
            if not os.path.isdir(path):
                raise ConfigError("%s points at %s which is not a mounted directory" % (name, path))
        if not 1 <= self.web_port <= 65535:
            raise ConfigError("WEB_PORT must be a valid port, got %d" % self.web_port)
        self.sources = dict(_SOURCES)

    @property
    def libraries(self):
        return {kind: path for kind, path in (("movie", self.library_movies), ("tv", self.library_tv)) if path}

    @property
    def tls_cert(self):
        return os.path.join(self.cert_dir, self.tls_cert_file)

    @property
    def tls_key(self):
        return os.path.join(self.cert_dir, self.tls_key_file)

    @property
    def tls_dir(self):
        return os.path.join(self.config_dir, "tls")

    @property
    def logs_dir(self):
        return os.path.join(self.config_dir, "logs")

    @property
    def tmdb_cache(self):
        return os.path.join(self.config_dir, "cache", "tmdb")

    @property
    def poster_cache(self):
        return os.path.join(self.config_dir, "cache", "posters")

    @property
    def db_path(self):
        return os.path.join(self.config_dir, "request.db")

    def as_dict(self):
        return {
            "CONFIG_DIR": self.config_dir,
            "LIBRARY_MOVIES": self.library_movies,
            "LIBRARY_TV": self.library_tv,
            "CERT_DIR": self.cert_dir,
            "TLS_CERT_FILE": self.tls_cert_file,
            "TLS_KEY_FILE": self.tls_key_file,
            "TLS_HOSTNAMES": ",".join(self.tls_hostnames),
            "PUID": self.puid,
            "PGID": self.pgid,
            "WEB_PORT": self.web_port,
            "LOG_LEVEL": self.log_level,
        }

    def banner(self):
        rows = self.as_dict()
        width = max(len(k) for k in rows)
        return "\n".join(
            "%-*s  %s" % (width, k, "(unset)" if v is None else v) for k, v in rows.items()
        )
