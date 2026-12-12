import logging
import os
import re
import threading
import time

log = logging.getLogger("library")

RESCAN_SECONDS = 60
TMDB_ID = re.compile(r"\[tmdbid-(\d+)\]")
TVDB_ID = re.compile(r"\[tvdbid-(\d+)\]")


class Library:
    def __init__(self, roots):
        self.roots = dict(roots)
        self._lock = threading.Lock()
        self._scanned = 0.0
        self._ids = {"movie": {"tmdb": set(), "tvdb": set()}, "tv": {"tmdb": set(), "tvdb": set()}}

    @property
    def mounted(self):
        return bool(self.roots)

    def _scan(self):
        ids = {"movie": {"tmdb": set(), "tvdb": set()}, "tv": {"tmdb": set(), "tvdb": set()}}
        for kind, root in self.roots.items():
            try:
                names = os.listdir(root)
            except OSError as exc:
                log.warning("library %s at %s could not be read: %s", kind, root, exc)
                continue
            for name in names:
                for m in TMDB_ID.finditer(name):
                    ids[kind]["tmdb"].add(int(m.group(1)))
                for m in TVDB_ID.finditer(name):
                    ids[kind]["tvdb"].add(int(m.group(1)))
        return ids

    def _current(self):
        with self._lock:
            if time.time() - self._scanned >= RESCAN_SECONDS:
                first = self._scanned == 0.0
                self._ids = self._scan()
                self._scanned = time.time()
                for kind in self.roots:
                    log.log(logging.INFO if first else logging.DEBUG,
                            "library %s holds %d tmdb and %d tvdb id(s)",
                            kind, len(self._ids[kind]["tmdb"]), len(self._ids[kind]["tvdb"]))
            return self._ids

    def refresh(self):
        with self._lock:
            self._scanned = 0.0
        return self._current()

    def holds(self, kind, tmdb_id, tvdb_id=None):
        if kind not in self.roots:
            return False
        ids = self._current()[kind]
        if tmdb_id and int(tmdb_id) in ids["tmdb"]:
            return True
        return bool(tvdb_id) and int(tvdb_id) in ids["tvdb"]
