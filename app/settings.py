import json
import logging
import threading
import time

from . import tmdb

log = logging.getLogger("settings")


class SettingsError(ValueError):
    def __init__(self, errors):
        self.errors = dict(errors)
        super().__init__("; ".join("%s: %s" % item for item in sorted(self.errors.items())))


class Setting:
    def __init__(self, key, group, label, help, type, default, minimum=None, maximum=None,
                 secret=False, check=None):
        self.key = key
        self.group = group
        self.label = label
        self.help = help
        self.type = type
        self.default = default
        self.minimum = minimum
        self.maximum = maximum
        self.secret = secret
        self.check = check

    def as_dict(self):
        return {
            "key": self.key,
            "group": self.group,
            "label": self.label,
            "help": self.help,
            "type": self.type,
            "default": "" if self.secret else self.default,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "secret": self.secret,
        }


SETTINGS = (
    Setting("tmdb_api_key", "tmdb", "TMDb API key",
            "The API Key or the API Read Access Token from a TMDb account;  the request page stays closed without it.",
            "str", "", secret=True, check=tmdb.check_key),
    Setting("auth_enabled", "access", "Require authentication",
            "Off opens /admin and its API to anyone who can reach the port.",
            "bool", True),
    Setting("session_hours", "access", "Session lifetime",
            "Hours a login stays valid;  signing out ends it sooner.",
            "int", 168, minimum=1, maximum=8760),
)
BY_KEY = {s.key: s for s in SETTINGS}
GROUPS = (
    ("tmdb", "TMDb", "settings"),
    ("access", "Access", "account"),
)
#----- keys only 'Auth' may write, through 'internal=True';  a page post naming one is refused.
SWITCH_KEYS = ("auth_enabled",)
SWITCH_MESSAGE = "switched from User settings, where it is confirmed with a factor"


def _coerce(setting, value):
    t = setting.type
    if t == "int":
        if isinstance(value, bool):
            raise ValueError("must be an integer")
        try:
            out = value if isinstance(value, int) else int(str(value).strip())
        except ValueError:
            raise ValueError("must be an integer")
        if setting.minimum is not None and out < setting.minimum:
            raise ValueError("must be at least %s" % setting.minimum)
        if setting.maximum is not None and out > setting.maximum:
            raise ValueError("must be at most %s" % setting.maximum)
        return out
    if t == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        text = str(value).strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off", ""):
            return False
        raise ValueError("must be true or false")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("must be text")
    return value.strip()


class Settings:
    def __init__(self, store):
        self.store = store
        self._lock = threading.RLock()
        self._values = {}
        self._load()

    def _load(self):
        loaded = {}
        for key, text in self.store.settings_all():
            setting = BY_KEY.get(key)
            if setting is None:
                log.warning("stored setting %s is not in the registry and is ignored", key)
                continue
            try:
                loaded[key] = _coerce(setting, json.loads(text))
            except (ValueError, TypeError) as exc:
                log.warning("stored setting %s is malformed (%s), default applies", key, exc)
        with self._lock:
            self._values = loaded
        log.info("settings loaded, %d stored value(s)", len(loaded))

    def get(self, key):
        with self._lock:
            if key in self._values:
                return self._values[key]
        return BY_KEY[key].default

    def tmdb_key_set(self):
        return bool(str(self.get("tmdb_api_key") or "").strip())

    def display(self, key, value):
        setting = BY_KEY.get(key)
        if setting is not None and setting.secret:
            return "set" if value else "unset"
        return value

    def update(self, changes, internal=False):
        errors = {}
        staged = {}
        for key, value in (changes or {}).items():
            setting = BY_KEY.get(key)
            if setting is None:
                errors[key] = "unknown setting"
                continue
            if key in SWITCH_KEYS and not internal:
                errors[key] = SWITCH_MESSAGE
                continue
            try:
                staged[key] = _coerce(setting, value)
            except ValueError as exc:
                errors[key] = str(exc)
        if errors:
            raise SettingsError(errors)
        #----- the check calls out to TMDb, so it runs only for a value that differs from the stored one.
        for key, value in staged.items():
            setting = BY_KEY[key]
            if setting.check and value and value != self._values.get(key):
                problem = setting.check(value)
                if problem:
                    errors[key] = problem
        if errors:
            raise SettingsError(errors)
        changed = []
        rows = []
        now = time.time()
        with self._lock:
            for key, value in staged.items():
                old = self._values.get(key, BY_KEY[key].default)
                #----- a value equal to the default is still stored, so the pages and the banner show it as chosen.
                if old == value and key in self._values:
                    continue
                rows.append((key, json.dumps(value), now))
                if old != value:
                    changed.append((key, old, value))
            if rows:
                self.store.settings_put(rows)
                for key, text, _at in rows:
                    self._values[key] = json.loads(text)
        return changed

    def reset(self, keys):
        for key in keys or ():
            if not isinstance(key, str) or key not in BY_KEY:
                raise SettingsError({str(key): "unknown setting"})
            if key in SWITCH_KEYS:
                raise SettingsError({key: SWITCH_MESSAGE})
        changed = []
        with self._lock:
            present = [k for k in keys or () if k in self._values]
            if present:
                self.store.settings_delete(present)
            for key in present:
                changed.append((key, self._values.pop(key), BY_KEY[key].default))
        return changed

    def describe(self):
        with self._lock:
            stored = dict(self._values)
        groups = []
        for name, label, page in GROUPS:
            rows = []
            for setting in SETTINGS:
                if setting.group != name:
                    continue
                row = setting.as_dict()
                row["source"] = "stored" if setting.key in stored else "default"
                if setting.secret:
                    row["value"] = ""
                    row["is_set"] = bool(stored.get(setting.key))
                else:
                    row["value"] = stored.get(setting.key, setting.default)
                rows.append(row)
            groups.append({"name": name, "label": label, "page": page, "settings": rows})
        return {"groups": groups}

    def banner(self):
        lines = []
        with self._lock:
            stored = set(self._values)
        width = max(len(s.key) for s in SETTINGS) + 2
        for setting in SETTINGS:
            held = setting.key in stored
            lines.append((held, "%-*s %s %s" % (
                width, setting.key, "*" if held else " ", self.display(setting.key, self.get(setting.key)))))
        return lines
