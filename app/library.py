import logging
import os
import re
import threading

from . import store as storemod, tmdb

log = logging.getLogger("library")

RESCAN_SECONDS = 3600
TMDB_ID = re.compile(r"\[tmdbid-(\d+)\]")
TVDB_ID = re.compile(r"\[tvdbid-(\d+)\]")


def _empty():
    return {"movie": {"tmdb": set(), "tvdb": set()}, "tv": {"tmdb": set(), "tvdb": set()}}


class Library:
    def __init__(self, roots):
        self.roots = dict(roots)
        self._lock = threading.Lock()
        self._ids = _empty()
        self.thread = None

    def refresh(self):
        ids = _empty()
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
            log.info("library %s holds %d tmdb and %d tvdb id(s)", kind, len(ids[kind]["tmdb"]), len(ids[kind]["tvdb"]))
        with self._lock:
            self._ids = ids

    def holds(self, kind, tmdb_id, tvdb_id=None):
        if kind not in self.roots:
            return False
        with self._lock:
            ids = self._ids[kind]
        if tmdb_id and int(tmdb_id) in ids["tmdb"]:
            return True
        return bool(tvdb_id) and int(tvdb_id) in ids["tvdb"]

    #----- Completing requests
    def complete(self, store, client):
        for row in store.requests(storemod.OPEN):
            kind = row["kind"]
            if kind not in self.roots:
                continue
            tvdb_id = None
            #----- a show folder may carry only a tvdb tag, which the stored request does not have.
            if kind == "tv" and not self.holds(kind, row["tmdb_id"]):
                try:
                    tvdb_id = client.details(kind, row["tmdb_id"]).get("tvdb_id")
                except tmdb.ProviderError as exc:
                    log.warning("request %d left open, TMDb could not be asked for its tvdb id: %s", row["id"], exc)
                    continue
            if self.holds(kind, row["tmdb_id"], tvdb_id) and store.request_done(row["id"]):
                log.info("request %d done, %s %s (%s) found in the library",
                         row["id"], kind, row["title"], row["year"] or "no year")

    #----- the first pass uses the listing 'main' took at startup.
    def _sweep(self, store, client, stop):
        while True:
            try:
                self.complete(store, client)
            except Exception:
                log.exception("the library sweep failed")
            if stop.wait(RESCAN_SECONDS):
                return
            try:
                self.refresh()
            except Exception:
                log.exception("the library listing failed")

    def start(self, store, client, stop):
        self.thread = threading.Thread(target=self._sweep, args=(store, client, stop), name="library", daemon=True)
        self.thread.start()
